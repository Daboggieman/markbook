/**
 * The score sheet — the keyboard-first grid teachers live in (spec §6.4,
 * Phase 6's flagship screen; Phase 7 adds the offline branch).
 *
 * Keyboard model (gradebook conventions):
 *   - typing digits  → status "entered" with that value
 *   - typing m/a/e   → missing / absent / exempt (value stays empty)
 *   - Enter or ↓     → same column, next student; ↑ → previous student;
 *     Tab moves right natively — column-per-component walk, no mouse.
 *
 * Concurrency: every cell carries `base_version` from the sheet as loaded;
 * the PUT is one atomic batch. A 409 VERSION_CONFLICT opens the conflict
 * dialog — the sheet is reloaded rather than force-overwritten (Phase 3
 * contract; the API is the referee, the UI never guesses).
 *
 * Offline (desktop only, §11): the sheet reads the local store's cache and
 * saves become §11.2 ops in the queue — workflow transitions are online-only
 * and disabled. syncNow() on reconnect settles the queue.
 *
 * Client-side validation (over-max highlight) is a HINT only — the API
 * re-validates authoritatively (rules-package rule: UI never gates).
 */
import type { components } from "@markbook/api-client";
import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { useParams } from "react-router";

import { api } from "../api/client";
import { problemMessage } from "../api/problem";
import { hasPermission, useAuth } from "../auth/AuthContext";
import { ErrorBanner, Loading, Panel } from "../components/ui";
import { WorkflowBar } from "../components/WorkflowBar";
import { unwrap, useApiQuery } from "../hooks/useApiQuery";
import { useSync } from "../sync/SyncContext";
import type { ScoreStatus as EditStatus } from "../sync/types";

type Sheet = components["schemas"]["ScoreSheetResponse"];
type Row = components["schemas"]["SheetRow"];
type Cell = components["schemas"]["ScoreCell"];
type Component = components["schemas"]["ComponentDef-Output"];
type ScoreStatus = components["schemas"]["ScoreRowInput"]["status"];

const EDITABLE_STATES = new Set(["draft", "returned"]);
const LETTER_STATUS: Record<string, ScoreStatus> = {
  m: "missing",
  a: "absent",
  e: "exempt",
};
const STATUS_LETTER: Record<string, string> = {
  missing: "m",
  absent: "a",
  exempt: "e",
};

interface CellEdit {
  status: ScoreStatus;
  /** The input's raw text: digits while entered, the letter otherwise. */
  raw: string;
  baseVersion: number | null;
}

const cellKey = (seId: string, component: string): string => `${seId}|${component}`;

/** The cached bootstrap assessment → the sheet's shape (Phase 7's offline
 * read path). The cache's score cells carry no id — the edit path never
 * uses it, so a placeholder keeps the shape identical. */
interface CachedAssessmentShape {
  assessment_id: string;
  workflow_state: string;
  template_definition: { components: { key: string; label: string; max_score: string }[] };
  rows: {
    subject_enrolment_id: string;
    student_id: string;
    student_name: string;
    admission_no: string;
    scores: Record<string, { status: string; value: string | null; version: number }>;
  }[];
}

function cachedToSheet(cached: CachedAssessmentShape): Sheet {
  return {
    assessment_id: cached.assessment_id,
    workflow_state: cached.workflow_state,
    components: cached.template_definition.components.map((c) => ({
      key: c.key,
      label: c.label,
      max_score: c.max_score,
    })) as Sheet["components"],
    rows: cached.rows.map((r) => ({
      subject_enrolment_id: r.subject_enrolment_id,
      student_id: r.student_id,
      student_name: r.student_name,
      admission_no: r.admission_no,
      scores: Object.fromEntries(
        Object.entries(r.scores).map(([key, cell]) => [
          key,
          {
            id: "",
            status: cell.status,
            value: cell.value === null ? null : Number(cell.value),
            version: cell.version,
          },
        ]),
      ),
    })) as Sheet["rows"],
  };
}

function fromCell(cell: Cell | undefined): CellEdit {
  if (!cell) return { status: "entered", raw: "", baseVersion: null };
  if (cell.status === "entered") {
    return { status: "entered", raw: cell.value === null ? "" : String(cell.value), baseVersion: cell.version };
  }
  return { status: cell.status, raw: STATUS_LETTER[cell.status] ?? "", baseVersion: cell.version };
}

function parsed(edit: CellEdit): { status: ScoreStatus; value: number | null } | null {
  if (edit.raw === "") return null; // nothing typed — not an edit
  if (LETTER_STATUS[edit.raw.toLowerCase()]) {
    return { status: LETTER_STATUS[edit.raw.toLowerCase()]!, value: null };
  }
  const n = Number(edit.raw);
  return { status: "entered", value: n };
}

export function ScoreSheetPage() {
  const { profile } = useAuth();
  const canEnter = hasPermission(profile, "scores.enter");
  const { assessmentId = "" } = useParams();
  const sync = useSync();
  // Offline desktop: the sheet reads the LOCAL cache and saves to the OP
  // QUEUE — the API is unreachable (§11: offline is score entry only).
  const offline = sync.engine !== null && !sync.online;
  const sheetQ = useApiQuery(async () => {
    if (offline) {
      const cached = (await sync.engine!.cachedAssessments()).find(
        (a) => a.assessment_id === assessmentId,
      );
      if (!cached) return null; // outside the cached scope
      return cachedToSheet(cached);
    }
    return unwrap(api.GET("/api/v1/assessments/{assessment_id}/sheet", { params: { path: { assessment_id: assessmentId } } }));
  }, [assessmentId, offline, sync.version]);

  const sheet: Sheet | null = sheetQ.data;
  const [edits, setEdits] = useState<Record<string, CellEdit>>({});
  const [saving, setSaving] = useState(false);
  const [queued, setQueued] = useState(0); // offline: ops awaiting syncNow
  const [saveError, setSaveError] = useState<string | null>(null);
  const [conflict, setConflict] = useState(false);
  const cellRefs = useRef(new Map<string, HTMLInputElement>());

  // The edit buffer re-seeds on EVERY sheet load — a new `sheet` object
  // arrives after each save's reload, and the fresh versions (bumped by the
  // commit) must become the buffer's base_versions. Keying off data that
  // survives reloads (ids) would keep saved cells reading as dirty.
  useEffect(() => {
    if (!sheet) return;
    const seeded: Record<string, CellEdit> = {};
    for (const row of sheet.rows) {
      for (const c of sheet.components) {
        seeded[cellKey(row.subject_enrolment_id, c.key)] = fromCell(row.scores[c.key]);
      }
    }
    setEdits(seeded);
  }, [sheet]);

  const editable = sheet !== null && EDITABLE_STATES.has(sheet.workflow_state) && canEnter;

  const changedRows = useMemo(() => {
    if (!sheet) return [];
    const rows: components["schemas"]["ScoreRowInput"][] = [];
    for (const [key, edit] of Object.entries(edits)) {
      const [seId, component] = key.split("|");
      const original = fromCell(
        sheet.rows.find((r) => r.subject_enrolment_id === seId)?.scores[component ?? ""],
      );
      if (original.raw === edit.raw && original.status === edit.status) continue;
      const p = parsed(edit);
      if (!p) continue;
      rows.push({
        subject_enrolment_id: seId ?? "",
        component_key: component ?? "",
        status: p.status,
        value: p.value,
        base_version: edit.baseVersion,
      });
    }
    return rows;
  }, [edits, sheet]);

  const overMax = useMemo(() => {
    if (!sheet) return false;
    const maxes = new Map(sheet.components.map((c: Component) => [c.key, Number(c.max_score)]));
    return Object.entries(edits).some(([key, edit]) => {
      const [, component] = key.split("|");
      const p = parsed(edit);
      return p !== null && p.value !== null && p.value > (maxes.get(component ?? "") ?? Infinity);
    });
  }, [edits, sheet]);

  function focusCell(r: number, c: number) {
    cellRefs.current.get(`${r}:${c}`)?.focus();
  }

  function onKeyDown(r: number, c: number, e: KeyboardEvent<HTMLInputElement>) {
    if (e.key === "ArrowDown" || e.key === "Enter") {
      e.preventDefault();
      focusCell(r + 1, c);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      focusCell(r - 1, c);
    }
  }

  async function save() {
    if (!sheet || changedRows.length === 0) return;
    if (offline) {
      // §11.2: each edit becomes an op in the local queue; same-cell edits
      // collapse on insert. syncNow() (on reconnect) settles the queue.
      for (const row of changedRows) {
        await sync.engine!.queueEdit({
          assessmentId: sheet.assessment_id,
          subjectEnrolmentId: row.subject_enrolment_id,
          componentKey: row.component_key,
          status: row.status as EditStatus,
          value: row.value === null ? null : String(row.value),
          baseVersion: row.base_version ?? null,
        });
      }
      setQueued((n) => n + changedRows.length);
      return;
    }
    setSaving(true);
    setSaveError(null);
    setConflict(false);
    try {
      await unwrap(
        api.PUT("/api/v1/assessments/{assessment_id}/scores", {
          params: { path: { assessment_id: sheet.assessment_id } },
          body: { rows: changedRows },
        }),
      );
      sheetQ.reload(); // fresh versions re-seed the buffer
    } catch (err) {
      const problem = err as { code?: string };
      if (problem?.code === "VERSION_CONFLICT") setConflict(true);
      else setSaveError(problemMessage(err));
    } finally {
      setSaving(false);
    }
  }

  if (!hasPermission(profile, "assessments.view") && !canEnter) {
    return (
      <section>
        <h2>Score sheet</h2>
        <ErrorBanner message="You do not have permission to view score sheets." />
      </section>
    );
  }
  if (sheetQ.loading) return <Loading label="Loading sheet…" />;
  if (sheetQ.error) return <ErrorBanner message={sheetQ.error} />;
  if (!sheet) return null;

  return (
    <section>
      <h2>
        Score sheet{" "}
        <span className={`state-badge state-${sheet.workflow_state}`}>{sheet.workflow_state}</span>
      </h2>
      <p className="hint">
        Type scores; m = missing, a = absent, e = exempt. Enter/↓ next student, ↑ back, Tab next
        column.
      </p>
      {conflict && (
        <div role="alertdialog" aria-label="Sheet changed" className="conflict-dialog">
          <p>This sheet changed after you loaded it — someone else saved first.</p>
          <button
            type="button"
            onClick={() => {
              setConflict(false);
              sheetQ.reload();
            }}
          >
            Reload sheet
          </button>
        </div>
      )}
      {sheet.components.length === 0 ? (
        <Panel title="No template attached">
          <p className="hint">
            This assessment was created without a scoring template, so there is
            nothing to enter scores against yet. Attach an active template to
            build the score grid.
          </p>
        </Panel>
      ) : (
      <Panel title={`${sheet.rows.length} students`}>
        <table className="data-table score-grid">
          <thead>
            <tr>
              <th>Student</th>
              {sheet.components.map((c: Component) => (
                <th key={c.key}>
                  {c.label} <span className="max">/{Number(c.max_score)}</span>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {sheet.rows.map((row: Row, r: number) => (
              <tr key={row.subject_enrolment_id}>
                <td>{row.student_name}</td>
                {sheet.components.map((c: Component, ci: number) => {
                  const key = cellKey(row.subject_enrolment_id, c.key);
                  const edit = edits[key] ?? fromCell(row.scores[c.key]);
                  const status = parsed(edit)?.status ?? edit.status;
                  const p = parsed(edit);
                  const over =
                    p !== null &&
                    p.value !== null &&
                    p.value > Number(sheet.components[ci]?.max_score ?? Infinity);
                  return (
                    <td key={c.key}>
                      <input
                        ref={(el) => {
                          if (el) cellRefs.current.set(`${r}:${ci}`, el);
                          else cellRefs.current.delete(`${r}:${ci}`);
                        }}
                        data-r={r}
                        data-c={ci}
                        className={[
                          "cell",
                          `cell-${status}`,
                          over ? "cell-over" : "",
                          edit.raw !== "" && edit.raw !== (row.scores[c.key]?.value ?? "") ? "cell-dirty" : "",
                        ]
                          .filter(Boolean)
                          .join(" ")}
                        value={edit.raw}
                        disabled={!editable}
                        inputMode="decimal"
                        aria-label={`${row.student_name} ${c.label}`}
                        onChange={(e) => {
                          const raw = e.target.value.trim();
                          setEdits((prev) => ({ ...prev, [key]: { ...edit, raw } }));
                        }}
                        onKeyDown={(e) => onKeyDown(r, ci, e)}
                      />
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
        {editable && (
          <div className="inline-form">
            <button type="button" onClick={save} disabled={saving || overMax || changedRows.length === 0}>
              {offline
                ? `Queue ${changedRows.length} change${changedRows.length === 1 ? "" : "s"}`
                : saving
                  ? "Saving…"
                  : `Save ${changedRows.length} change${changedRows.length === 1 ? "" : "s"}`}
            </button>
            {offline && queued > 0 && (
              <p role="status">
                Offline — {queued} change{queued === 1 ? "" : "s"} queued; they sync when you reconnect.
              </p>
            )}
            {overMax && <ErrorBanner message="A value exceeds its component maximum — fix the highlighted cells." />}
            {saveError && <ErrorBanner message={saveError} />}
          </div>
        )}
        {!editable && sheet.workflow_state !== "draft" && sheet.workflow_state !== "returned" && (
          <p className="hint">Scores are frozen in the {sheet.workflow_state} state.</p>
        )}
      </Panel>
      )}
      <WorkflowBar sheet={sheet} onChanged={sheetQ.reload} disabled={offline} />
    </section>
  );
}
