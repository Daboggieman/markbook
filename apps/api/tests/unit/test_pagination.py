"""Pagination helper tests — cursor round-trip, page-size bounds, the
cursor/before pair rule, and the keyset comparators for every
(direction, order) combination (compiled to SQL, no DB needed)."""

import uuid

import pytest
import sqlalchemy as sa

from app.platform.errors import ProblemError
from app.platform.pagination import (
    Cursor,
    decode_cursor,
    encode_cursor,
    keyset_where,
    parse_cursor_pair,
    validate_page_size,
)


def test_cursor_round_trip() -> None:
    cursor = encode_cursor("2026-10-24T00:00:00+00:00", str(uuid.uuid4()))
    decoded = decode_cursor(cursor)
    assert decoded.sort_value == "2026-10-24T00:00:00+00:00"
    assert isinstance(decoded.id, str) and len(decoded.id) == 36


def test_decode_cursor_rejects_garbage() -> None:
    with pytest.raises(ProblemError) as exc:
        decode_cursor("not-a-cursor")
    assert exc.value.code == "VALIDATION_ERROR"


def test_decode_cursor_rejects_non_uuid_id() -> None:
    token = encode_cursor("abc", "not-a-uuid")
    with pytest.raises(ProblemError) as exc:
        keyset_where(None, None, decode_cursor(token), backward=False)  # type: ignore[arg-type]
    assert exc.value.code == "VALIDATION_ERROR"


def test_page_size_hard_max() -> None:
    assert validate_page_size(10_000) == 200  # hard max from settings


def test_page_size_defaults() -> None:
    assert validate_page_size(None) == 50  # default page size


def test_page_size_rejects_zero() -> None:
    with pytest.raises(ProblemError):
        validate_page_size(0)


def test_parse_cursor_pair_rules() -> None:
    cursor = encode_cursor("x", str(uuid.uuid4()))
    with pytest.raises(ProblemError):
        parse_cursor_pair(cursor, cursor)  # both is a caller error
    dec, backward = parse_cursor_pair(None, cursor)
    assert backward is True and dec is not None
    dec, backward = parse_cursor_pair(cursor, None)
    assert backward is False and dec is not None
    dec, backward = parse_cursor_pair(None, None)
    assert dec is None and backward is False


T = sa.Table(
    "x",
    sa.MetaData(),
    sa.Column("sortv", sa.Integer),
    sa.Column("id", sa.Integer),
)

_CID = str(uuid.uuid4())


def _sql(*where: sa.ColumnElement) -> str:
    return str(sa.select(T).where(*where).compile(compile_kwargs={"literal_binds": True}))


def test_keyset_where_asc_forward() -> None:
    sql = _sql(*keyset_where(T.c.sortv, T.c.id, Cursor("5", _CID), backward=False))
    assert "sortv >" in sql and "id >" in sql


def test_keyset_where_asc_backward() -> None:
    sql = _sql(*keyset_where(T.c.sortv, T.c.id, Cursor("5", _CID), backward=True))
    assert "sortv <" in sql and "id <" in sql


def test_keyset_where_desc_forward() -> None:
    sql = _sql(*keyset_where(T.c.sortv, T.c.id, Cursor("5", _CID), backward=False, descending=True))
    assert "sortv <" in sql and "id <" in sql


def test_keyset_where_desc_backward() -> None:
    sql = _sql(*keyset_where(T.c.sortv, T.c.id, Cursor("5", _CID), backward=True, descending=True))
    assert "sortv >" in sql and "id >" in sql


def test_keyset_where_no_cursor_is_empty() -> None:
    assert keyset_where(T.c.sortv, T.c.id, None, backward=False) == []
