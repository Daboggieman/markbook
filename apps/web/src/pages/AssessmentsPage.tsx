/**
 * Assessments admin: list with filters and create. The create form needs
 * reference data (sessions/terms/classes/subjects) plus the ACTIVE template
 * version — the API refuses a draft version with a validation error, so the
 * picker only offers status === "active".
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
  Pager,
} from "../components/ui";
import { RowMenu } from "../components/RowMenu";
import {
  BulkBar,
  runEach,
  SelectAllCheckbox,
  SelectRowCheckbox,
  useRowSelection,
} from "../components/selection";
import { usePagedQuery } from "../hooks/usePagedQuery";
import { unwrap, useApiQuery } from "../hooks/useApiQuery";

type Session = components["schemas"]["AcademicSessionResponse"];
type Term = components["schemas"]["TermResponse"];
type Class = components["schemas"]["ClassResponse"];
type Section = components["schemas"]["SectionResponse"];
type Subject = components["schemas"]["SubjectResponse"];
type Template = components["schemas"]["AssessmentTemplateResponse"];
type Version = components["schemas"]["TemplateVersionResponse"];
type Assessment = components["schemas"]["AssessmentResponse"];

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

interface Reference {
  sessions: Session[];
  terms: Term[];
  classes: Class[];
  sections: Section[];
  subjects: Subject[];
  /** Active template versions labelled "<template name> v<n>". */
  versions: { id: string; label: string }[];
}

/** One fetcher for every lookup list the create form and filters need. */
function useReference(
  sessionId: string,
  classId: string,
): { ref: Reference | null; error: string | null } {
  const q = useApiQuery(async () => {
    const [sessions, classes, subjects, templates] = await Promise.all([
      unwrap(api.GET("/api/v1/academic-sessions", {})),
      unwrap(api.GET("/api/v1/classes", {})),
      unwrap(api.GET("/api/v1/subjects", {})),
      unwrap(api.GET("/api/v1/assessment-templates", {})),
    ]);
    const terms = sessionId
      ? await unwrap(
          api.GET("/api/v1/terms", {
            params: { query: { session_id: sessionId } },
          }),
        )
      : [];
    const sections = classId
      ? await unwrap(
          api.GET("/api/v1/sections", {
            params: { query: { class_id: classId } },
          }),
        )
      : [];
    const versions = (
      await Promise.all(
        templates.map(async (t: Template) => {
          const vs = await unwrap(
            api.GET("/api/v1/assessment-templates/{template_id}/versions", {
              params: { path: { template_id: t.id } },
            }),
          );
          return vs
            .filter((v: Version) => v.status === "active")
            .map((v: Version) => ({
              id: v.id,
              label: `${t.name} v${v.version_no}`,
            }));
        }),
      )
    ).flat();
    return { sessions, terms, classes, sections, subjects, versions };
  }, [sessionId, classId]);
  return { ref: q.data, error: q.error };
}

function CreateAssessmentPanel({
  canManage,
  onCreated,
}: {
  canManage: boolean;
  onCreated: () => void;
}) {
  const [sessionId, setSessionId] = useState("");
  const [classId, setClassId] = useState("");
  // Own reference data driven by THIS form's selections (not the page
  // filter's): choosing a session here must load that session's terms and
  // choosing a class must load its sections (round-1 fix).
  const { ref, error } = useReference(sessionId, classId);
  if (!canManage) return null;
  if (!ref) return <Loading label="Loading reference data…" />;
  return (
    <Panel title="Create assessment">
      <CreateForm
        can={canManage}
        submitLabel="Create"
        onSubmit={async (f) => {
          const section = String(f.get("section_id") || "");
          const template = String(f.get("template_version_id") || "");
          await unwrap(
            api.POST("/api/v1/assessments", {
              params: { header: { "Idempotency-Key": newIdempotencyKey() } },
              body: {
                term_id: String(f.get("term_id") || ""),
                class_id: String(f.get("class_id") || ""),
                subject_id: String(f.get("subject_id") || ""),
                ...(section ? { section_id: section } : {}),
                // Template is optional (owner brief 2026-12-27).
                ...(template ? { template_version_id: template } : {}),
              },
            }),
          );
          onCreated();
        }}
      >
        {error && <ErrorBanner message={error} />}
        <Field label="Session">
          <select
            value={sessionId}
            onChange={(e) => setSessionId(e.target.value)}
            required
          >
            <option value="">—</option>
            {ref.sessions.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Term">
          <select name="term_id" required defaultValue="">
            <option value="">—</option>
            {ref.terms.map((t) => (
              <option key={t.id} value={t.id}>
                {t.name}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Class">
          <select
            name="class_id"
            value={classId}
            onChange={(e) => setClassId(e.target.value)}
            required
          >
            <option value="">—</option>
            {ref.classes.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Section (optional)">
          <select name="section_id" defaultValue="">
            <option value="">—</option>
            {ref.sections.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Subject">
          <select name="subject_id" required defaultValue="">
            <option value="">—</option>
            {ref.subjects.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
                {s.code ? ` (${s.code})` : ""}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Template version (active; optional)">
          <select name="template_version_id" defaultValue="">
            <option value="">—</option>
            {ref.versions.map((v) => (
              <option key={v.id} value={v.id}>
                {v.label}
              </option>
            ))}
          </select>
        </Field>
      </CreateForm>
    </Panel>
  );
}

function AssessmentsPageInner() {
  const { profile } = useAuth();
  const canManage = hasPermission(profile, "assessments.manage");
  const [sessionId, setSessionId] = useState("");
  const [classId, setClassId] = useState("");
  const [subjectId, setSubjectId] = useState("");
  // Prefill from ?state=... — dashboard "things to review" links land on the
  // right workflow filter. Read at mount, no router dependency.
  const [state, setState] = useState(
    () => new URLSearchParams(window.location.search).get("state") ?? "",
  );
  const [rowError, setRowError] = useState<string | null>(null);
  const { ref, error: refError } = useReference(sessionId, classId);
  const listQ = usePagedQuery(
    (pageSize, cursor, before) => {
      const query = {
        ...(sessionId ? { session_id: sessionId } : {}),
        ...(classId ? { class_id: classId } : {}),
        ...(subjectId ? { subject_id: subjectId } : {}),
        ...(state ? { workflow_state: state } : {}),
        ...(before ? { before } : cursor ? { cursor } : {}),
        page_size: pageSize,
      };
      return unwrap(api.GET("/api/v1/assessments", { params: { query } }));
    },
    [sessionId, classId, subjectId, state],
  );
  const termName = (id: string): string =>
    ref?.terms.find((t) => t.id === id)?.name ?? id.slice(0, 8);
  const className = (id: string): string =>
    ref?.classes.find((c) => c.id === id)?.name ?? id.slice(0, 8);
  const subjectName = (id: string): string =>
    ref?.subjects.find((s) => s.id === id)?.name ?? id.slice(0, 8);
  const sel = useRowSelection(listQ.page.items);
  return (
    <section>
      <h2>Assessments</h2>
      <CreateAssessmentPanel canManage={canManage} onCreated={listQ.reload} />
      <Panel title="All assessments">
        <div className="inline-form">
          <Field label="Session">
            <select
              value={sessionId}
              onChange={(e) => setSessionId(e.target.value)}
            >
              <option value="">all</option>
              {(ref?.sessions ?? []).map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Class">
            <select
              value={classId}
              onChange={(e) => setClassId(e.target.value)}
            >
              <option value="">all</option>
              {(ref?.classes ?? []).map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Subject">
            <select
              value={subjectId}
              onChange={(e) => setSubjectId(e.target.value)}
            >
              <option value="">all</option>
              {(ref?.subjects ?? []).map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Workflow state">
            <select value={state} onChange={(e) => setState(e.target.value)}>
              <option value="">all</option>
              {[
                "draft",
                "returned",
                "submitted",
                "under_review",
                "approved",
                "locked",
                "published",
              ].map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          </Field>
        </div>
        {refError && <ErrorBanner message={refError} />}
        {listQ.loading && <Loading />}
        {listQ.error && <ErrorBanner message={listQ.error} />}
        {listQ.page.items.length === 0 && !listQ.loading && (
          <Empty label="No assessments yet." />
        )}
        {listQ.page.items.length > 0 && (
          <>
            <BulkBar
              ids={[...sel.selected]}
              onClear={sel.clear}
              actions={
                canManage
                  ? [
                      {
                        label: "Delete selected",
                        danger: true,
                        confirm: `Delete ${[...sel.selected].length} assessment(s)? Scores and review history are erased with them.`,
                        run: (ids) =>
                          runEach(
                            (id) =>
                              api.DELETE(
                                "/api/v1/assessments/{assessment_id}",
                                {
                                  params: { path: { assessment_id: id } },
                                },
                              ),
                            ids,
                          ).then(() => listQ.reload()),
                      },
                    ]
                  : []
              }
            />
            <DataTable
              headers={[
                <SelectAllCheckbox
                  key="sel"
                  allSelected={sel.allSelected}
                  onToggle={sel.toggleAll}
                />,
                "Subject",
                "Term",
                "Class",
                "Workflow state",
                "",
              ]}
            >
              {listQ.page.items.map((a: Assessment) => (
                <tr key={a.id}>
                  <td>
                    <SelectRowCheckbox
                      id={a.id}
                      checked={sel.selected.has(a.id)}
                      onToggle={() => sel.toggle(a.id)}
                      label={`Select ${subjectName(a.subject_id)}`}
                    />
                  </td>
                  <td>{subjectName(a.subject_id)}</td>
                  <td>{termName(a.term_id)}</td>
                  <td>{className(a.class_id)}</td>
                  <td>
                    <span className={`state-badge state-${a.workflow_state}`}>
                      {a.workflow_state}
                    </span>
                  </td>
                  <td className="row-actions">
                    <a href={`/assessments/${a.id}/sheet`}>
                      {a.workflow_state === "draft" ||
                      a.workflow_state === "returned"
                        ? "Enter scores"
                        : a.workflow_state === "submitted" ||
                            a.workflow_state === "under_review"
                          ? "Review"
                          : "Open"}
                    </a>
                    {canManage && (
                      <RowMenu
                        label="Assessment actions"
                        items={[
                          {
                            label: "Delete assessment",
                            danger: true,
                            onSelect: () => {
                              if (
                                !window.confirm(
                                  `Delete this ${a.workflow_state} assessment? ` +
                                    "Scores and review history are erased with it.",
                                )
                              ) {
                                return;
                              }
                              setRowError(null);
                              api
                                .DELETE("/api/v1/assessments/{assessment_id}", {
                                  params: {
                                    path: { assessment_id: a.id },
                                  },
                                })
                                .then(() => listQ.reload())
                                .catch((err: unknown) =>
                                  setRowError(problemMessage(err)),
                                );
                            },
                          },
                        ]}
                      />
                    )}
                  </td>
                </tr>
              ))}
            </DataTable>
            <Pager
              canPrev={listQ.canPrev}
              canNext={listQ.canNext}
              onPrev={listQ.prev}
              onNext={listQ.next}
              range={listQ.rangeText}
              pageSize={listQ.pageSize}
              onPageSize={listQ.setPageSize}
            />
          </>
        )}
        {rowError && <ErrorBanner message={rowError} />}
      </Panel>
    </section>
  );
}

export function AssessmentsPage() {
  const { profile } = useAuth();
  if (!hasPermission(profile, "assessments.view")) {
    return (
      <section>
        <h2>Assessments</h2>
        <ErrorBanner message="You do not have permission to view assessments." />
      </section>
    );
  }
  return <AssessmentsPageInner />;
}
