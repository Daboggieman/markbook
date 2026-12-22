/**
 * Shared state for a paginated list page: the `Page[T]` envelope from the
 * API, the rows-per-page choice, and bidirectional keyset navigation.
 *
 * Filters live at the call site; when any value in `filterDeps` changes
 * identity, the walk resets to the first page (so a new search always starts
 * at the top, never mid-list).
 */
import { useEffect, useRef, useState } from "react";

import { useApiQuery } from "./useApiQuery";

export interface PageData<T> {
  items: T[];
  total: number;
  page_size: number;
  /** Cursors are nullable at runtime; the generated client types them as
   * optional, so match that shape. `!= null` handles both forms. */
  next_cursor?: string | null;
  prev_cursor?: string | null;
}

export interface PagedState<T> {
  /** The current page; `items` is empty while the first fetch is in flight
   * (the call site drives the Loading state via `loading`). */
  page: PageData<T>;
  loading: boolean;
  error: string | null;
  reload: () => void;
  pageSize: number;
  setPageSize: (n: number) => void;
  next: () => void;
  prev: () => void;
  canNext: boolean;
  canPrev: boolean;
  /** "1–25 of 312" style range; empty while total is 0. */
  rangeText: string;
}

export function usePagedQuery<T>(
  fetcher: (
    pageSize: number,
    cursor: string | null,
    before: string | null,
  ) => Promise<PageData<T>>,
  filterDeps: unknown[],
  initialPageSize = 50,
): PagedState<T> {
  const [pageSize, setPageSizeState] = useState(initialPageSize);
  const [cursor, setCursor] = useState<string | null>(null); // next-cursor: walk forward
  const [before, setBefore] = useState<string | null>(null); // prev-cursor: walk backward
  const [index, setIndex] = useState(0); // page number, for the range text
  const prevDeps = useRef<unknown[]>(filterDeps);

  useEffect(() => {
    const changed =
      filterDeps.length !== prevDeps.current.length ||
      filterDeps.some((d, i) => d !== prevDeps.current[i]);
    if (changed) {
      setCursor(null);
      setBefore(null);
      setIndex(0);
      prevDeps.current = filterDeps;
    }
  }, filterDeps);

  const { data, loading, error, reload } = useApiQuery(
    () => fetcher(pageSize, cursor, before),
    [pageSize, cursor, before, ...filterDeps],
  );

  const page: PageData<T> = data ?? {
    items: [],
    total: 0,
    page_size: pageSize,
    next_cursor: null,
    prev_cursor: null,
  };

  const canNext = page.next_cursor != null;
  const canPrev = page.prev_cursor != null;

  return {
    page,
    loading,
    error,
    reload,
    pageSize,
    setPageSize: (n: number) => {
      setPageSizeState(n);
      setCursor(null);
      setBefore(null);
      setIndex(0);
    },
    next: () => {
      if (page.next_cursor) {
        setBefore(null);
        setCursor(page.next_cursor);
        setIndex((i) => i + 1);
      }
    },
    prev: () => {
      if (page.prev_cursor) {
        setCursor(null);
        setBefore(page.prev_cursor);
        setIndex((i) => Math.max(0, i - 1));
      }
    },
    canNext,
    canPrev,
    rangeText:
      page.total === 0
        ? ""
        : `${index * pageSize + 1}–${index * pageSize + page.items.length} of ${page.total}`,
  };
}
