/**
 * G1 (owner brief 2026-12-27): per-row multi-select + a bulk action bar on the
 * admin lists. Selection is page-local state held by the caller via
 * useRowSelection (cleared after a successful bulk run); BulkBar sequential-
 * runs one action over the selected ids and surfaces the first guard refusal
 * verbatim ("Session in use — …"), so a batch over rows that cannot be
 * completed tells the user why instead of failing silently.
 */
import { useState } from "react";

import { problemMessage } from "../api/problem";
import { ErrorBanner } from "./ui";

export function useRowSelection<T extends { id: string }>(items: T[]) {
  const [selected, setSelected] = useState<ReadonlySet<string>>(
    () => new Set(),
  );
  const toggle = (id: string) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  const clear = () => setSelected(new Set());
  const toggleAll = () =>
    setSelected((prev) => {
      const all = items.length > 0 && items.every((it) => prev.has(it.id));
      return all ? new Set() : new Set(items.map((it) => it.id));
    });
  const allSelected =
    items.length > 0 && items.every((it) => selected.has(it.id));
  return {
    selected,
    toggle,
    clear,
    toggleAll,
    allSelected,
    count: selected.size,
  };
}

export function SelectAllCheckbox({
  allSelected,
  onToggle,
  label = "Select all (this page)",
}: {
  allSelected: boolean;
  onToggle: () => void;
  label?: string;
}) {
  return (
    <input
      type="checkbox"
      aria-label={label}
      checked={allSelected}
      onChange={onToggle}
    />
  );
}

export function SelectRowCheckbox({
  id,
  checked,
  onToggle,
  label,
}: {
  id: string;
  checked: boolean;
  onToggle: () => void;
  label: string;
}) {
  return (
    <input
      type="checkbox"
      aria-label={label}
      checked={checked}
      onChange={onToggle}
    />
  );
}

export interface BulkAction {
  label: string;
  danger?: boolean;
  /** Shown as the window.confirm prompt if set. */
  confirm?: string;
  run: (ids: string[]) => Promise<void>;
}

/** Run `step` over ids in order; if any fail, rethrow the FIRST failure's
 * message (so the guard's own reason is what the user reads) after the rest
 * have had their chance. */
export async function runEach(
  step: (id: string) => Promise<unknown>,
  ids: string[],
): Promise<void> {
  let firstErr: unknown = null;
  let done = 0;
  for (const id of ids) {
    try {
      await step(id);
      done++;
    } catch (err) {
      if (firstErr === null) firstErr = err;
    }
  }
  if (firstErr !== null) {
    throw new Error(
      `${ids.length - done} of ${ids.length} could not be completed: ${problemMessage(firstErr)}`,
    );
  }
}

export function BulkBar({
  ids,
  onClear,
  actions,
}: {
  ids: string[];
  onClear: () => void;
  actions: BulkAction[];
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (ids.length === 0) return null;

  const run = async (a: BulkAction) => {
    if (a.confirm && !window.confirm(a.confirm)) return;
    setBusy(true);
    setError(null);
    try {
      await a.run(ids);
      onClear();
    } catch (err) {
      setError(problemMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="bulk-bar" role="status">
      <strong>{ids.length} selected</strong>
      {actions.map((a) => (
        <button
          key={a.label}
          type="button"
          className={a.danger ? "btn-danger" : ""}
          disabled={busy}
          onClick={() => run(a)}
        >
          {a.label}
        </button>
      ))}
      <button type="button" disabled={busy} onClick={onClear}>
        Deselect
      </button>
      {error && <ErrorBanner message={error} />}
    </div>
  );
}
