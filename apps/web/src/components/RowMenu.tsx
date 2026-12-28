/**
 * RowMenu — the "…" 3-dot overflow menu for table rows (G2, owner brief
 * 2026-12-27). Hosts the row's actions (delete / edit / archive…), each
 * permission-gated by the caller (the API re-checks everything).
 *
 * Opens on click, closes on outside click, Escape, or after an item is chosen.
 * Menu items are real <button role="menuitem"> so keyboard/screen-reader
 * activation still works.
 */
import { useEffect, useRef, useState } from "react";

export interface RowMenuItem {
  label: string;
  danger?: boolean;
  disabled?: boolean;
  onSelect: () => void;
}

export function RowMenu({
  items,
  label = "Actions",
}: {
  items: RowMenuItem[];
  label?: string;
}) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  if (items.length === 0) return null;

  return (
    <div className="row-menu" ref={rootRef}>
      <button
        type="button"
        className="row-menu-toggle"
        aria-label={label}
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
      >
        …
      </button>
      {open && (
        <div className="row-menu-pop" role="menu">
          {items.map((it) => (
            <button
              key={it.label}
              type="button"
              className={`row-menu-item${it.danger ? " btn-danger" : ""}`}
              disabled={it.disabled}
              onClick={() => {
                setOpen(false);
                it.onSelect();
              }}
            >
              {it.label}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
