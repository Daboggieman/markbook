/**
 * The four UI atoms every admin screen composes: Panel, Field, ErrorBanner,
 * DataTable. Styling lives in index.css; no component library by design —
 * this app is form/table CRUD over a typed client, and the dependency budget
 * stays near zero.
 */
import type { ReactNode } from "react";

export function Panel({
  title,
  children,
  actions,
}: {
  title: string;
  children: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <section className="panel">
      <div className="panel-head">
        <h3>{title}</h3>
        {actions}
      </div>
      {children}
    </section>
  );
}

export function Field({
  label,
  children,
}: {
  label: string;
  children: ReactNode;
}) {
  return (
    <label className="field">
      <span>{label}</span>
      {children}
    </label>
  );
}

export function ErrorBanner({ message }: { message: string }) {
  return (
    <p role="alert" className="error-banner">
      {message}
    </p>
  );
}

export function Loading({ label = "Loading…" }: { label?: string }) {
  return (
    <p role="status" className="loading">
      {label}
    </p>
  );
}

/** Plain table with fixed column alignment; rows come from the caller.
 * Headers may be nodes (e.g. the G1 select-all checkbox); keys are
 * positional so repeated headers (like the trailing action column "") never
 * collide. */
export function DataTable({
  headers,
  children,
}: {
  headers: ReactNode[];
  children: ReactNode;
}) {
  return (
    <table className="data-table">
      <thead>
        <tr>
          {headers.map((h, i) => (
            <th key={i}>{h}</th>
          ))}
        </tr>
      </thead>
      <tbody>{children}</tbody>
    </table>
  );
}

/** Renders nothing when there are none — used under every list. */
export function Empty({ label = "Nothing yet." }: { label?: string }) {
  return <p className="empty">{label}</p>;
}

/** Standard pager under a paginated list: rows-per-page, a range, Previous/Next. */
export function Pager({
  canPrev,
  canNext,
  onPrev,
  onNext,
  range,
  pageSize,
  onPageSize,
}: {
  canPrev: boolean;
  canNext: boolean;
  onPrev: () => void;
  onNext: () => void;
  range: string;
  pageSize: number;
  onPageSize: (n: number) => void;
}) {
  const sizes = [10, 25, 50, 100];
  return (
    <div className="pager" aria-label="Pagination">
      <label className="pager-size">
        <span>Rows</span>
        <select
          aria-label="Rows per page"
          value={pageSize}
          onChange={(e) => onPageSize(Number(e.target.value))}
        >
          {sizes.map((s) => (
            <option key={s} value={s}>
              {s}
            </option>
          ))}
        </select>
      </label>
      <span className="pager-range" role="status">
        {range}
      </span>
      <button type="button" disabled={!canPrev} onClick={onPrev}>
        ← Previous
      </button>
      <button type="button" disabled={!canNext} onClick={onNext}>
        Next →
      </button>
    </div>
  );
}
