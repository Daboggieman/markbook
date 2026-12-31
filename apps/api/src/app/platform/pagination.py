"""Cursor-based pagination (spec §2.3, §8).

Every list endpoint is paginated with a hard max page size. The cursor is an
opaque base64url token over `(sort_value, id)` so paging is stable under
concurrent writes (the school-app case: teachers editing scores while an
admin pages rosters).

A page is returned as `Page[T]` — items plus a truthful `total` (the count
for the current FILTER, not the current page) and both `next_cursor` and
`prev_cursor`, so the UI can render standard Previous/Next controls with a
results-range ("51–75 of 312") and a page-size selector without ever
serialising window-query races.
"""

import base64
import binascii
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypeVar

from pydantic import BaseModel
from sqlalchemy import Select, and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.platform.errors import VALIDATION_ERROR, ProblemError

T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class Cursor:
    """Decoded cursor: the sort key value of the item plus its id (tie-breaker)."""

    sort_value: str
    id: str


class Page[T](BaseModel):
    """Standard page envelope for list endpoints.

    `total` is the filtered (pre-cursor) row count — the UI's "of N" and its
    page-size choices come from here. `next_cursor`/`prev_cursor` are opaque;
    pass either back as `cursor` to walk forward/backward.
    """

    items: list[T]
    total: int
    page_size: int
    next_cursor: str | None = None
    prev_cursor: str | None = None


def encode_cursor(sort_value: Any, last_id: str) -> str:
    raw = f"{sort_value}|{last_id}".encode()
    return base64.urlsafe_b64encode(raw).decode("ascii")


def decode_cursor(token: str) -> Cursor:
    try:
        raw = base64.urlsafe_b64decode(token.encode("ascii"))
        sort_value, last_id = raw.decode("utf-8").rsplit("|", 1)
        return Cursor(sort_value=sort_value, id=last_id)
    except (binascii.Error, ValueError, UnicodeDecodeError) as exc:
        raise ProblemError(VALIDATION_ERROR, "Invalid pagination cursor") from exc


def validate_page_size(value: int | None, *, default: int | None = None) -> int:
    """Return a page size in [1, max_page_size], defaulting as configured."""
    from app.platform.config import get_settings

    settings = get_settings()
    if value is None:
        value = default if default is not None else settings.default_page_size
    if value < 1:
        raise ProblemError(VALIDATION_ERROR, "page_size must be at least 1")
    return min(value, settings.max_page_size)


def parse_cursor_pair(cursor: str | None, before: str | None) -> tuple[Cursor | None, bool]:
    """Resolve the forwarded `cursor` / `before` query pair to a walk key.

    `cursor` walks forward, `before` walks backward (the page's own
    `prev_cursor`). Passing both is a caller error.
    """
    if cursor is not None and before is not None:
        raise ProblemError(VALIDATION_ERROR, "Pass either cursor or before, not both")
    if before is not None:
        return decode_cursor(before), True
    if cursor is not None:
        return decode_cursor(cursor), False
    return None, False


def keyset_where(
    sort_col: Any,
    pk_col: Any,
    cursor: Cursor | None,
    *,
    backward: bool,
    sort_value_cast: Callable[[str], Any] = str,
    descending: bool = False,
) -> list:
    """Keyset conditions selecting the page after (`backward=False`) or
    before (`backward=True`) the cursor. `sort_col` may be any SQL expression;
    the PK column breaks all ties. Empty list when no cursor is given, so
    callers can simply extend their existing WHERE filters. `sort_value_cast`
    rebuilds the encoded sort value for non-string columns (e.g. datetimes);
    `descending` mirrors the query's DESC ordering.
    """
    if cursor is None:
        return []
    try:
        pk_value = uuid.UUID(cursor.id)
    except ValueError as exc:
        raise ProblemError(VALIDATION_ERROR, "Invalid pagination cursor") from exc
    sort_value = sort_value_cast(cursor.sort_value)
    if descending:
        # walking a DESC list: "next" is strictly smaller; "previous" larger,
        # and the PK tie-break runs the same direction as the sort.
        after_or_before = (sort_col < sort_value, sort_col > sort_value)[backward]
        pk_after = (pk_col < pk_value, pk_col > pk_value)[backward]
    else:
        after_or_before = (sort_col > sort_value, sort_col < sort_value)[backward]
        pk_after = (pk_col > pk_value, pk_col < pk_value)[backward]
    return [or_(after_or_before, and_(sort_col == sort_value, pk_after))]


def keyset_order(sort_col: Any, pk_col: Any, *, backward: bool, descending: bool = False) -> list:
    """ORDER BY clauses for the page fetch.

    Rows are always fetched in the traversal direction; `page_window`
    reverses a backward fetch so the returned page reads in its natural order
    (the list's own sort, which is DESC when `descending`).
    """
    if backward:
        # Reverse traversal: fetch in the opposite direction so reversing the
        # page in page_window lands it in the list's natural order.
        if descending:
            return [sort_col.asc(), pk_col.asc()]
        return [sort_col.desc(), pk_col.desc()]
    if descending:
        return [sort_col.desc(), pk_col.desc()]
    return [sort_col.asc(), pk_col.asc()]


async def page_window(
    session: AsyncSession,
    stmt: Select,
    *,
    sort_col: Any,
    pk_col: Any,
    sort_value_of: Callable[[Any], str],
    page_size: int,
    cursor: Cursor | None = None,
    backward: bool = False,
    sort_value_cast: Callable[[str], Any] = str,
    descending: bool = False,
) -> tuple[list[Any], int, int, str | None, str | None]:
    """Fetch one page: (rows, total, page_size, next_cursor, prev_cursor).

    `stmt` is the ALREADY-filtered select (filters, tenant, search) with no
    paging clauses. `sort_col` is the ordering expression, `pk_col` the
    tie-break PK, and `sort_value_of(row)` re-derives the encoded sort value
    for a returned row (must match `sort_col` on the data). `descending`
    marks a DESC-sorted list (sort by newest first, for example).
    """
    total_stmt = select(func.count()).select_from(stmt.order_by(None).subquery())
    total = (await session.execute(total_stmt)).scalar_one()

    page_stmt = stmt
    page_stmt = page_stmt.where(
        *keyset_where(
            sort_col,
            pk_col,
            cursor,
            backward=backward,
            sort_value_cast=sort_value_cast,
            descending=descending,
        )
    )
    page_stmt = page_stmt.order_by(
        *keyset_order(sort_col, pk_col, backward=backward, descending=descending)
    ).limit(page_size + 1)
    rows = list((await session.execute(page_stmt)).scalars().all())

    has_more = len(rows) > page_size
    page_rows = rows[:page_size]
    if backward:
        page_rows = list(reversed(page_rows))

    forward = not backward
    next_cursor = prev_cursor = None
    if page_rows:
        ic = encode_cursor(sort_value_of(page_rows[-1]), str(page_rows[-1].id))
        fc = encode_cursor(sort_value_of(page_rows[0]), str(page_rows[0].id))
        next_cursor = ic if ((forward and has_more) or backward) else None
        prev_cursor = fc if ((forward and cursor is not None) or (backward and has_more)) else None
    return page_rows, total, len(page_rows), next_cursor, prev_cursor
