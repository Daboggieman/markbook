/**
 * ExcelSheet — x-data-spreadsheet (MIT) wrapper for the score sheet grid
 * (owner brief E4, 2026-12-28).
 *
 * Renders the sheet as a real spreadsheet widget: A/B/C column letters, row
 * numbers, click-to-select + type-to-replace, drag-fill, copy/paste to/from
 * Excel, a frozen header + student column, undo/redo. Fully client-side, so it
 * works in the desktop offline branch unchanged.
 *
 * Integration contract (the API stays the referee — this widget never saves):
 *   - `cells` is exactly a ScoreSheetResponse (components + rows).
 *   - The widget's text model keeps the gradebook letters: digits = "entered",
 *     m/a/e = missing/absent/exempt (matches the page's LETTER_STATUS map).
 *   - `onCellEdit(cellKey, text)` fires on change for every cell whose text
 *     differs from the last committed value, with the FULL new text. The
 *     caller keys edits by `${seId}|${componentKey}` and builds the versioned
 *     batch PUT against its own base_versions.
 *   - When a NEW `cells` object arrives (post-save reload), the widget
 *     re-seeds so committed values and versions stay aligned.
 *   - `editable === false` mounts in the library's read mode (the library
 *     gates the editor, keyboard input, autofill and context menu on
 *     settings.mode === 'read' — verified in src/component/sheet.js).
 *     The widget is remounted when `editable` flips because mode is a
 *     construction-time option.
 *
 * Status + over-max cells are tinted through the library's styles table at
 * seed time; "dirty" is deliberately left to the caller's Save counter (a
 * per-keystroke repaint fights the library's render loop).
 */
import { useEffect, useRef } from "react";
import "x-data-spreadsheet/dist/xspreadsheet.css";

// The UMD build is ~200 kB minified and only the score sheet uses it, so it is
// lazy-imported: vite splits it into its own async chunk fetched only when a
// sheet mounts. The UMD exports the constructor as its default export
// (dist/xspreadsheet.js sets e.default = the class) and also sets
// window.x_spreadsheet — grab either, guarding the module-format interop.

type Cells = import("@markbook/api-client").components["schemas"]["ScoreSheetResponse"];
type CellKey = string; // `${seId}|${componentKey}`

interface CellPos {
  ri: number;
  ci: number;
}

export interface XLWidget {
  loadData(data: Record<string, unknown>): XLWidget;
  getData(): Record<string, unknown>[];
  cell(ri: number, ci: number, sheetIndex?: number): { text?: string } | null;
  cellText(ri: number, ci: number, text: string, sheetIndex?: number): XLWidget;
  change(cb: (json: Record<string, unknown>) => void): XLWidget;
  reRender(): XLWidget;
  deleteSheet(): void;
}

type CreateWidget = (el: HTMLElement, opts?: Record<string, unknown>) => XLWidget;

function resolveCreateWidget(mod: unknown): CreateWidget | null {
  const m = mod as { default?: CreateWidget } | null;
  if (typeof m?.default === "function") return m.default;
  const g = globalThis as { x_spreadsheet?: CreateWidget };
  return typeof g.x_spreadsheet === "function" ? g.x_spreadsheet : null;
}

const STYLE_HEADER = 0;
const STYLE_MISSING = 1;
const STYLE_ABSENT = 2;
const STYLE_EXEMPT = 3;
const STYLE_OVER = 4;

const STATUS_LETTER: Record<string, string> = {
  missing: "m",
  absent: "a",
  exempt: "e",
};

function statusStyle(status: string, over: boolean): number | null {
  if (over) return STYLE_OVER;
  if (status === "missing") return STYLE_MISSING;
  if (status === "absent") return STYLE_ABSENT;
  if (status === "exempt") return STYLE_EXEMPT;
  return null;
}

interface BuiltModel {
  data: Record<string, unknown>;
  pos: Map<CellKey, CellPos>;
  loaded: Map<CellKey, string>;
}

function buildModel(cells: Cells): BuiltModel {
  const rows: Record<number, { cells: Record<string, unknown> }> = {};
  const pos = new Map<CellKey, CellPos>();
  const loaded = new Map<CellKey, string>();

  // Row 0 = frozen header: [Student, component A, component B, ...].
  const headerCells: Record<string, unknown> = {
    0: { text: "Student", style: STYLE_HEADER },
  };
  cells.components.forEach((c, ci) => {
    headerCells[String(ci + 1)] = {
      text: `${c.label} /${c.max_score}`,
      style: STYLE_HEADER,
    };
  });
  rows[0] = { cells: headerCells };

  cells.rows.forEach((row, r) => {
    const ri = r + 1;
    const raw: Record<string, unknown> = { 0: { text: row.student_name } };
    cells.components.forEach((c, ci) => {
      const scol = ci + 1;
      const key = `${row.subject_enrolment_id}|${c.key}`;
      const cell = row.scores[c.key];
      let text = "";
      let style: number | null = null;
      if (cell) {
        if (cell.status === "entered") {
          text = cell.value === null ? "" : String(cell.value);
        } else {
          text = STATUS_LETTER[cell.status] ?? "";
        }
        const over =
          cell.status === "entered" && cell.value !== null && Number(cell.value) > Number(c.max_score);
        style = statusStyle(cell.status, over);
      }
      raw[String(scol)] = style !== null ? { text, style } : { text };
      pos.set(key, { ri, ci: scol });
      loaded.set(key, text);
    });
    rows[ri] = { cells: raw };
  });

  const data = {
    name: "Scores",
    freeze: "B2",
    styles: [
      { align: "center", valign: "middle", font: { bold: true } },
      { bgcolor: "#eef0f3", color: "#4b5563" },
      { bgcolor: "#fef3c7", color: "#92400e" },
      { bgcolor: "#d1fae5", color: "#065f46" },
      { bgcolor: "#fee2e2", color: "#991b1b" },
    ],
    rows,
  };
  return { data, pos, loaded };
}

function SpreadsheetMount({
  cells,
  editable,
  onCellEdit,
}: {
  cells: Cells;
  editable: boolean;
  onCellEdit: (cellKey: CellKey, text: string) => void;
}) {
  const elRef = useRef<HTMLDivElement | null>(null);
  const onEditRef = useRef(onCellEdit);
  onEditRef.current = onCellEdit;
  const widgetRef = useRef<XLWidget | null>(null);
  const mapsRef = useRef<{ pos: Map<CellKey, CellPos>; loaded: Map<CellKey, string> } | null>(null);

  // Fetch the widget chunk, create it once, seed it and subscribe to changes.
  useEffect(() => {
    const el = elRef.current;
    if (!el) return;
    let cancelled = false;
    import("x-data-spreadsheet/dist/xspreadsheet.js")
      .then((mod) => {
        if (cancelled) return;
        const create = resolveCreateWidget(mod);
        if (!create) {
          console.error("[ExcelSheet] x-data-spreadsheet failed to initialise (no constructor found).");
          return;
        }
        const widget = create(el, {
          mode: editable ? "edit" : "read",
          showBottomBar: false,
          showToolbar: true,
          showContextmenu: true,
        });
        widgetRef.current = widget;

        // Seed synchronously with construction so `cell()` never reads a null
        // model on first paint (the save regexp in change() is a no-op until
        // an edit, but callers may read positions straight after mount).
        const { data, pos, loaded } = buildModel(cells);
        mapsRef.current = { pos, loaded };
        widget.loadData(data);

        widget.change(() => {
          const maps = mapsRef.current;
          if (!maps) return;
          for (const [key, p] of maps.pos) {
            const cell = widget.cell(p.ri, p.ci, 0);
            const text = cell?.text ?? "";
            if (text !== maps.loaded.get(key)) {
              onEditRef.current(key, text);
            }
          }
        });
      })
      .catch((err: unknown) => {
        console.error("[ExcelSheet] failed to load x-data-spreadsheet", err);
      });

    return () => {
      cancelled = true;
      const widget = widgetRef.current;
      widgetRef.current = null;
      if (widget) {
        try {
          widget.deleteSheet();
        } catch {
          /* teardown best-effort */
        }
      }
      el.innerHTML = "";
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // A new committed `cells` object (post-save reload) re-seeds the widget.
  useEffect(() => {
    const widget = widgetRef.current;
    if (!widget) return;
    const { data, pos, loaded } = buildModel(cells);
    mapsRef.current = { pos, loaded };
    widget.loadData(data);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cells]);

  return <div className="excel-sheet-shell" ref={elRef} />;
}

export function ExcelSheet(props: {
  cells: Cells;
  editable: boolean;
  onCellEdit: (cellKey: CellKey, text: string) => void;
}) {
  // Mode is a construction-time option — remount when editability flips.
  return <SpreadsheetMount key={props.editable ? "edit" : "read"} {...props} />;
}
