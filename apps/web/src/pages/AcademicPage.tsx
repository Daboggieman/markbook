/**
 * Academic setup: sessions → terms, levels → classes → sections, subjects,
 * class-subjects. Everything downstream (students, assessments, scores) keys
 * off rows created here, so this screen is create-only — the API exposes no
 * PATCH for these resources.
 *
 * Visibility: the page needs `academic.view`; mutating forms additionally
 * need `academic.manage` (UI filter only — the API re-checks everything).
 */
import type { components } from "@markbook/api-client";
import { useState, type FormEvent, type ReactNode } from "react";

import { api, newIdempotencyKey } from "../api/client";
import { problemMessage } from "../api/problem";
import { hasPermission, useAuth } from "../auth/AuthContext";
import {
  DataTable,
  Empty,
  ErrorBanner,
  Field,
  Loading,
  Panel,
} from "../components/ui";
import { RowMenu } from "../components/RowMenu";
import {
  BulkBar,
  runEach,
  SelectAllCheckbox,
  SelectRowCheckbox,
  useRowSelection,
} from "../components/selection";
import { unwrap, useApiQuery, type QueryState } from "../hooks/useApiQuery";
import { fmtDate } from "../lib/date";

type Session = components["schemas"]["AcademicSessionResponse"];
type Term = components["schemas"]["TermResponse"];
type Level = components["schemas"]["EducationalLevelResponse"];
type Class = components["schemas"]["ClassResponse"];
type Section = components["schemas"]["SectionResponse"];
type Subject = components["schemas"]["SubjectResponse"];
type ClassSubject = components["schemas"]["ClassSubjectResponse"];

const dateOrNull = (v: string): string | null => (v === "" ? null : v);

/** Shared G2 delete flow: confirm, then call the guarded DELETE (a 409 comes
 * back as the API's own "X in use — …" message, shown verbatim), then reload. */
async function runDelete(
  call: () => Promise<unknown>,
  what: string,
  reload: () => void,
): Promise<void> {
  if (!window.confirm(`Delete ${what}?`)) return;
  try {
    // 204: no body — unwrap() would throw EMPTY on success.
    await call();
    reload();
  } catch (err) {
    window.alert(problemMessage(err));
  }
}

/**
 * One inline create form. `children` are the Field inputs (uncontrolled —
 * read via FormData); submit runs, then the parent query reloads.
 */
function CreateForm({
  can,
  submitLabel,
  onSubmit,
  children,
}: {
  can: boolean;
  submitLabel: string;
  onSubmit: (form: FormData) => Promise<void>;
  children: ReactNode;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (!can) return null;
  return (
    <form
      className="inline-form"
      onSubmit={async (e: FormEvent<HTMLFormElement>) => {
        e.preventDefault();
        setBusy(true);
        setError(null);
        // Capture the element now: React nulls e.currentTarget once this
        // handler yields at the await, so reset() must use the local ref.
        const form = e.currentTarget;
        try {
          await onSubmit(new FormData(form));
          form.reset();
        } catch (err) {
          setError(problemMessage(err));
        } finally {
          setBusy(false);
        }
      }}
    >
      {children}
      <button type="submit" disabled={busy}>
        {submitLabel}
      </button>
      {error && <ErrorBanner message={error} />}
    </form>
  );
}

function SessionsPanel({ canManage }: { canManage: boolean }) {
  const q = useApiQuery(
    () => unwrap(api.GET("/api/v1/academic-sessions", {})),
    [],
  );
  const [selected, setSelected] = useState<string | null>(null);
  const sel = useRowSelection(q.data ?? []);
  return (
    <>
      <Panel title="Academic sessions">
        <CreateForm
          can={canManage}
          submitLabel="Add session"
          onSubmit={async (f) => {
            await unwrap(
              api.POST("/api/v1/academic-sessions", {
                params: { header: { "Idempotency-Key": newIdempotencyKey() } },
                body: {
                  name: String(f.get("name") || ""),
                  start_date: dateOrNull(String(f.get("start_date") || "")),
                  end_date: dateOrNull(String(f.get("end_date") || "")),
                  is_current: f.get("is_current") === "on",
                },
              }),
            );
            q.reload();
          }}
        >
          <Field label="Name">
            <input name="name" required placeholder="2026/2027" />
          </Field>
          <Field label="Start">
            <input name="start_date" type="date" />
          </Field>
          <Field label="End">
            <input name="end_date" type="date" />
          </Field>
          <Field label="Current">
            <input name="is_current" type="checkbox" />
          </Field>
        </CreateForm>
        {q.loading && <Loading />}
        {q.error && <ErrorBanner message={q.error} />}
        {q.data && q.data.length === 0 && <Empty label="No sessions yet." />}
        {q.data && q.data.length > 0 && (
          <>
            {canManage && (
              <BulkBar
                ids={[...sel.selected]}
                onClear={sel.clear}
                actions={[
                  {
                    label: "Delete selected sessions",
                    danger: true,
                    confirm: `Delete ${[...sel.selected].length} session(s)? Terms under them must be removed first.`,
                    run: (ids) =>
                      runEach(
                        (id) =>
                          api.DELETE(
                            "/api/v1/academic-sessions/{session_id}",
                            { params: { path: { session_id: id } } },
                          ),
                        ids,
                      ).then(() => q.reload()),
                  },
                ]}
              />
            )}
            <DataTable
              headers={[
                <SelectAllCheckbox
                  key="sel"
                  allSelected={sel.allSelected}
                  onToggle={sel.toggleAll}
                />,
                "Name",
                "Dates",
                "Current",
                "",
              ]}
            >
              {q.data.map((s: Session) => (
                <tr key={s.id}>
                  <td>
                    <SelectRowCheckbox
                      id={s.id}
                      checked={sel.selected.has(s.id)}
                      onToggle={() => sel.toggle(s.id)}
                      label={`Select ${s.name}`}
                    />
                  </td>
                  <td>{s.name}</td>
                <td>
                  {fmtDate(s.start_date) || "—"} → {fmtDate(s.end_date) || "—"}
                </td>
                <td>{s.is_current ? "✓" : ""}</td>
              <td className="row-actions">
                  <button type="button" onClick={() => setSelected(s.id)}>
                    Terms
                  </button>
                  {canManage && (
                    <RowMenu
                      label="Session actions"
                      items={[
                        {
                          label: "Delete session",
                          danger: true,
                          onSelect: () =>
                            runDelete(
                              () =>
                                api.DELETE(
                                  "/api/v1/academic-sessions/{session_id}",
                                  { params: { path: { session_id: s.id } } },
                                ),
                              `session "${s.name}"`,
                              q.reload,
                            ),
                        },
                      ]}
                    />
                  )}
                </td>
              </tr>
            ))}
          </DataTable>
          </>
        )}
      </Panel>
      {selected && <TermsPanel sessionId={selected} canManage={canManage} />}
    </>
  );
}

function TermsPanel({
  sessionId,
  canManage,
}: {
  sessionId: string;
  canManage: boolean;
}) {
  const q = useApiQuery(
    () =>
      unwrap(
        api.GET("/api/v1/terms", {
          params: { query: { session_id: sessionId } },
        }),
      ),
    [sessionId],
  );
  return (
    <Panel title="Terms of selected session">
      <CreateForm
        can={canManage}
        submitLabel="Add term"
        onSubmit={async (f) => {
          await unwrap(
            api.POST("/api/v1/terms", {
              params: { header: { "Idempotency-Key": newIdempotencyKey() } },
              body: {
                session_id: sessionId,
                name: String(f.get("name") || ""),
                ordinal: Number(f.get("ordinal")),
                start_date: dateOrNull(String(f.get("start_date") || "")),
                end_date: dateOrNull(String(f.get("end_date") || "")),
                is_current: f.get("is_current") === "on",
              },
            }),
          );
          q.reload();
        }}
      >
        <Field label="Name">
          <input name="name" required placeholder="First Term" />
        </Field>
        <OrderField name="ordinal" placeholder="1" />
        <Field label="Start">
          <input name="start_date" type="date" />
        </Field>
        <Field label="End">
          <input name="end_date" type="date" />
        </Field>
        <Field label="Current">
          <input name="is_current" type="checkbox" />
        </Field>
      </CreateForm>
      {q.loading && <Loading />}
      {q.error && <ErrorBanner message={q.error} />}
      {q.data && q.data.length === 0 && (
        <Empty label="No terms in this session." />
      )}
      {q.data && q.data.length > 0 && (
        <DataTable headers={["Name", "Ordinal", "Dates", "Current"]}>
          {q.data.map((t: Term) => (
            <tr key={t.id}>
              <td>{t.name}</td>
              <td>{t.ordinal}</td>
              <td>
                {fmtDate(t.start_date) || "—"} → {fmtDate(t.end_date) || "—"}
              </td>
              <td>{t.is_current ? "✓" : ""}</td>
            </tr>
          ))}
        </DataTable>
      )}
    </Panel>
  );
}

/**
 * "Order" label + helper everywhere the position-in-list is edited (owner
 * decision 2026-12-22: relabel "ordinal" to plainer wording).
 */
function OrderField({ name, placeholder }: { name: string; placeholder: string }) {
  return (
    <Field label="Order">
      <input name={name} type="number" min={1} placeholder={placeholder} />
      <small className="field-hint">Order in the list — lower numbers appear first.</small>
    </Field>
  );
}

function LevelsAndClassesPanel({
  canManage,
  onClassSelected,
}: {
  canManage: boolean;
  onClassSelected: (classId: string) => void;
}) {
  const levelsQ = useApiQuery(
    () => unwrap(api.GET("/api/v1/educational-levels", {})),
    [],
  );
  const [editing, setEditing] = useState<string | null>(null);
  const [levelId, setLevelId] = useState<string | null>(null);
  const classesQ = useApiQuery(
    () =>
      levelId
        ? unwrap(
            api.GET("/api/v1/classes", {
              params: { query: { level_id: levelId } },
            }),
          )
        : Promise.resolve([] as Class[]),
    [levelId],
  );
  return (
    <Panel title="Levels and classes">
      <h3 className="panel-sub">Levels</h3>
      {levelsQ.loading && <Loading />}
      {levelsQ.error && <ErrorBanner message={levelsQ.error} />}
      {levelsQ.data && levelsQ.data.length === 0 && (
        <Empty label="No levels yet." />
      )}
      {levelsQ.data && levelsQ.data.length > 0 && (
        <DataTable headers={["Name", "Order", ""]}>
          {levelsQ.data.map((l: Level) =>
            editing === l.id ? (
              <tr key={l.id}>
                <td colSpan={3}>
                  <form
                    className="inline-form"
                    onSubmit={async (e: FormEvent<HTMLFormElement>) => {
                      e.preventDefault();
                      const f = new FormData(e.currentTarget);
                      await unwrap(
                        api.PATCH(`/api/v1/educational-levels/{level_id}`, {
                          params: {
                            path: { level_id: l.id },
                            header: { "Idempotency-Key": newIdempotencyKey() },
                          },
                          body: {
                            name: String(f.get("name") || "").trim(),
                            ordinal: Number(f.get("ordinal")),
                          },
                        }),
                      );
                      setEditing(null);
                      levelsQ.reload();
                    }}
                  >
                    <input
                      name="name"
                      defaultValue={l.name}
                      required
                      aria-label="Level name"
                    />
                    <input
                      name="ordinal"
                      type="number"
                      min={1}
                      defaultValue={l.ordinal}
                      required
                      aria-label="Order"
                    />
                    <button type="submit">Save</button>
                    <button type="button" onClick={() => setEditing(null)}>
                      Cancel
                    </button>
                  </form>
                </td>
              </tr>
            ) : (
              <tr key={l.id}>
                <td>{l.name}</td>
                <td>{l.ordinal}</td>
                <td className="row-actions">
                  {canManage && (
                    <RowMenu
                      label="Level actions"
                      items={[
                        {
                          label: "Rename…",
                          onSelect: () => setEditing(l.id),
                        },
                        {
                          label: "Delete level",
                          danger: true,
                          onSelect: () =>
                            runDelete(
                              () =>
                                api.DELETE(
                                  "/api/v1/educational-levels/{level_id}",
                                  { params: { path: { level_id: l.id } } },
                                ),
                              `level "${l.name}" (classes under it must be removed first)`,
                              () => {
                                if (levelId === l.id) setLevelId(null);
                                levelsQ.reload();
                              },
                            ),
                        },
                      ]}
                    />
                  )}
                </td>
              </tr>
            ),
          )}
        </DataTable>
      )}
      <CreateForm
        can={canManage}
        submitLabel="Add level"
        onSubmit={async (f) => {
          await unwrap(
            api.POST("/api/v1/educational-levels", {
              params: { header: { "Idempotency-Key": newIdempotencyKey() } },
              body: {
                name: String(f.get("name") || "").trim(),
                ordinal: Number(f.get("ordinal")),
              },
            }),
          );
          levelsQ.reload();
        }}
      >
        <Field label="Name">
          <input name="name" required placeholder="Junior Secondary" />
        </Field>
        <OrderField name="ordinal" placeholder="1" />
      </CreateForm>
      <h3 className="panel-sub">Classes</h3>
      <Field label="Level">
        <select
          defaultValue=""
          onChange={(e) => {
            setLevelId(e.target.value || null);
          }}
        >
          <option value="">— pick a level —</option>
          {(levelsQ.data ?? []).map((l: Level) => (
            <option key={l.id} value={l.id}>
              {l.name}
            </option>
          ))}
        </select>
      </Field>
      {levelId && (
        <CreateForm
          can={canManage}
          submitLabel="Add class"
          onSubmit={async (f) => {
            await unwrap(
              api.POST("/api/v1/classes", {
                params: { header: { "Idempotency-Key": newIdempotencyKey() } },
                body: {
                  level_id: levelId,
                  name: String(f.get("name") || ""),
                  ordinal: f.get("ordinal") ? Number(f.get("ordinal")) : null,
                },
              }),
            );
            classesQ.reload();
          }}
        >
          <Field label="Class name">
            <input name="name" required placeholder="Primary 1" />
          </Field>
          <OrderField name="ordinal" placeholder="auto" />
        </CreateForm>
      )}
      {classesQ.loading && levelId && <Loading />}
      {classesQ.error && <ErrorBanner message={classesQ.error} />}
      {levelId && classesQ.data && classesQ.data.length === 0 && (
        <Empty label="No classes at this level." />
      )}
      {levelId && classesQ.data && classesQ.data.length > 0 && (
        <DataTable headers={["Name", "Order", ""]}>
          {classesQ.data.map((c: Class) => (
            <tr key={c.id}>
              <td>{c.name}</td>
              <td>{c.ordinal ?? "—"}</td>
              <td className="row-actions">
                <button type="button" onClick={() => onClassSelected(c.id)}>
                  Sections / subjects
                </button>
                {canManage && (
                  <RowMenu
                    label="Class actions"
                    items={[
                      {
                        label: "Delete class",
                        danger: true,
                        onSelect: () =>
                          runDelete(
                            () =>
                              api.DELETE("/api/v1/classes/{class_id}", {
                                params: { path: { class_id: c.id } },
                              }),
                            `class "${c.name}" (enrolled students must move first)`,
                            classesQ.reload,
                          ),
                      },
                    ]}
                  />
                )}
              </td>
            </tr>
          ))}
        </DataTable>
      )}
    </Panel>
  );
}

function ClassDetailPanel({
  classId,
  canManage,
  subjectsQ,
}: {
  classId: string;
  canManage: boolean;
  subjectsQ: QueryState<Subject[]>;
}) {
  const sectionsQ = useApiQuery(
    () =>
      unwrap(
        api.GET("/api/v1/sections", {
          params: { query: { class_id: classId } },
        }),
      ),
    [classId],
  );
  const [scope, setScope] = useState<string>(""); // "" = whole class, else section id
  const csQ = useApiQuery(
    () =>
      unwrap(
        api.GET("/api/v1/class-subjects", {
          params: { query: { class_id: classId } },
        }),
      ),
    [classId],
  );
  const subjectName = (subjectId: string): string =>
    (subjectsQ.data ?? []).find((s: Subject) => s.id === subjectId)?.name ??
    subjectId.slice(0, 8);
  const sectionName = (sectionId: string | null): string =>
    sectionId == null
      ? "Whole class"
      : (sectionsQ.data ?? []).find((s: Section) => s.id === sectionId)?.name ??
        sectionId.slice(0, 8);
  return (
    <>
      <Panel title="Sections of selected class">
        <CreateForm
          can={canManage}
          submitLabel="Add section"
          onSubmit={async (f) => {
            await unwrap(
              api.POST("/api/v1/sections", {
                params: { header: { "Idempotency-Key": newIdempotencyKey() } },
                body: { class_id: classId, name: String(f.get("name") || "") },
              }),
            );
            sectionsQ.reload();
          }}
        >
          <Field label="Section name">
            <input name="name" required placeholder="A" />
          </Field>
        </CreateForm>
        {sectionsQ.loading && <Loading />}
        {sectionsQ.error && <ErrorBanner message={sectionsQ.error} />}
        {sectionsQ.data && sectionsQ.data.length === 0 && (
          <Empty label="No sections yet — sections are optional." />
        )}
        {sectionsQ.data && sectionsQ.data.length > 0 && (
          <DataTable headers={["Name", ""]}>
            {sectionsQ.data.map((s: Section) => (
              <tr key={s.id}>
                <td>{s.name}</td>
                <td className="row-actions">
                  {canManage && (
                    <RowMenu
                      label="Section actions"
                      items={[
                        {
                          label: "Delete section",
                          danger: true,
                          onSelect: () =>
                            runDelete(
                              () =>
                                api.DELETE("/api/v1/sections/{section_id}", {
                                  params: { path: { section_id: s.id } },
                                }),
                              `section "${s.name}" (its subject offers must be removed first)`,
                              sectionsQ.reload,
                            ),
                        },
                      ]}
                    />
                  )}
                </td>
              </tr>
            ))}
          </DataTable>
        )}
      </Panel>
      <Panel title="Class subjects">
        <Field label="Offered to">
          <select
            value={scope}
            onChange={(e) => setScope(e.target.value)}
            aria-describedby="class-subject-scope-hint"
          >
            <option value="">Whole class</option>
            {(sectionsQ.data ?? []).map((s: Section) => (
              <option key={s.id} value={s.id}>
                Section {s.name}
              </option>
            ))}
          </select>
          <small id="class-subject-scope-hint" className="field-hint">
            Sections of this class may offer different subjects.
          </small>
        </Field>
        <CreateForm
          can={canManage}
          submitLabel="Assign subject"
          onSubmit={async (f) => {
            await unwrap(
              api.POST("/api/v1/class-subjects", {
                params: { header: { "Idempotency-Key": newIdempotencyKey() } },
                body: {
                  class_id: classId,
                  subject_id: String(f.get("subject_id") || ""),
                  section_id: scope === "" ? null : scope,
                  is_optional: f.get("is_optional") === "on",
                },
              }),
            );
            csQ.reload();
          }}
        >
          <Field label="Subject">
            <select name="subject_id" required defaultValue="">
              <option value="">— pick a subject —</option>
              {(subjectsQ.data ?? []).map((s: Subject) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                  {s.code ? ` (${s.code})` : ""}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Optional">
            <input name="is_optional" type="checkbox" />
          </Field>
        </CreateForm>
        {csQ.loading && <Loading />}
        {csQ.error && <ErrorBanner message={csQ.error} />}
        {csQ.data && csQ.data.length === 0 && (
          <Empty label="No subjects assigned." />
        )}
        {csQ.data && csQ.data.length > 0 && (
          <DataTable headers={["Subject", "Offered to", "Optional", ""]}>
            {csQ.data.map((cs: ClassSubject) => (
              <tr key={cs.id}>
                <td>{subjectName(cs.subject_id)}</td>
                <td>{sectionName(cs.section_id)}</td>
                <td>{cs.is_optional ? "✓" : ""}</td>
                <td className="row-actions">
                  {canManage && (
                    <RowMenu
                      label="Class subject actions"
                      items={[
                        {
                          label: "Remove offer",
                          danger: true,
                          onSelect: () =>
                            runDelete(
                              () =>
                                api.DELETE(
                                  "/api/v1/class-subjects/{class_subject_id}",
                                  { params: { path: { class_subject_id: cs.id } } },
                                ),
                              "this subject offer (enrolled students must move first)",
                              csQ.reload,
                            ),
                        },
                      ]}
                    />
                  )}
                </td>
              </tr>
            ))}
          </DataTable>
        )}
      </Panel>
    </>
  );
}

function SubjectsPanel({
  canManage,
  subjectsQ,
}: {
  canManage: boolean;
  subjectsQ: QueryState<Subject[]>;
}) {
  const sel = useRowSelection(subjectsQ.data ?? []);
  return (
    <Panel title="Subjects">
      <CreateForm
        can={canManage}
        submitLabel="Add subject"
        onSubmit={async (f) => {
          await unwrap(
            api.POST("/api/v1/subjects", {
              params: { header: { "Idempotency-Key": newIdempotencyKey() } },
              body: {
                name: String(f.get("name") || ""),
                code: String(f.get("code") || "") || null,
              },
            }),
          );
          subjectsQ.reload();
        }}
      >
        <Field label="Name">
          <input name="name" required placeholder="Mathematics" />
        </Field>
        <Field label="Code">
          <input name="code" placeholder="MTH" />
        </Field>
      </CreateForm>
      {subjectsQ.loading && <Loading />}
      {subjectsQ.error && <ErrorBanner message={subjectsQ.error} />}
      {subjectsQ.data && subjectsQ.data.length === 0 && (
        <Empty label="No subjects yet." />
      )}
      {subjectsQ.data && subjectsQ.data.length > 0 && (
        <>
          {canManage && (
            <BulkBar
              ids={[...sel.selected]}
              onClear={sel.clear}
              actions={[
                {
                  label: "Delete selected subjects",
                  danger: true,
                  confirm: `Delete ${[...sel.selected].length} subject(s)? Students enrolled in them must move first.`,
                  run: (ids) =>
                    runEach(
                      (id) =>
                        api.DELETE("/api/v1/subjects/{subject_id}", {
                          params: { path: { subject_id: id } },
                        }),
                      ids,
                    ).then(() => subjectsQ.reload()),
                },
              ]}
            />
          )}
          <DataTable
            headers={[
              <SelectAllCheckbox
                key="sel"
                allSelected={sel.allSelected}
                onToggle={sel.toggleAll}
              />,
              "Name",
              "Code",
              "",
            ]}
          >
            {subjectsQ.data.map((s: Subject) => (
              <tr key={s.id}>
                <td>
                  <SelectRowCheckbox
                    id={s.id}
                    checked={sel.selected.has(s.id)}
                    onToggle={() => sel.toggle(s.id)}
                    label={`Select ${s.name}`}
                  />
                </td>
                <td>{s.name}</td>
              <td>{s.code ?? "—"}</td>
              <td className="row-actions">
                {canManage && (
                  <RowMenu
                    label="Subject actions"
                    items={[
                      {
                        label: "Delete subject",
                        danger: true,
                        onSelect: () =>
                          runDelete(
                            () =>
                              api.DELETE("/api/v1/subjects/{subject_id}", {
                                params: { path: { subject_id: s.id } },
                              }),
                            `subject "${s.name}" (students enrolled in it must move first)`,
                            subjectsQ.reload,
                          ),
                      },
                    ]}
                  />
                )}
              </td>
            </tr>
          ))}
        </DataTable>
        </>
      )}
    </Panel>
  );
}

export function AcademicPage() {
  const { profile } = useAuth();
  const canManage = hasPermission(profile, "academic.manage");
  const [classId, setClassId] = useState<string | null>(null);
  // Hoisted so "Add subject" refreshes the "Class subjects" subject picker
  // immediately (round-1: newly-added subjects must appear without a reload).
  const subjectsQ = useApiQuery(() => unwrap(api.GET("/api/v1/subjects", {})), []);
  return (
    <section>
      <h2>Academic setup</h2>
      <p className="page-note">
        Sessions and terms first; then levels, classes and subjects.
      </p>
      <div className="page-grid">
        <SessionsPanel canManage={canManage} />
        <div className="page-stack">
          <LevelsAndClassesPanel
            canManage={canManage}
            onClassSelected={setClassId}
          />
          <SubjectsPanel canManage={canManage} subjectsQ={subjectsQ} />
        </div>
        <div className="page-stack">
          {classId ? (
            <ClassDetailPanel
              classId={classId}
              canManage={canManage}
              subjectsQ={subjectsQ}
            />
          ) : (
            <Panel title="Sections and class subjects">
              <Empty label="Pick a class on the left to manage its sections and subjects." />
            </Panel>
          )}
        </div>
      </div>
    </section>
  );
}
