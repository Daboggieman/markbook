/**
 * Students admin: list with filters, duplicate-gated create, archive,
 * enrolment and guardian management per student.
 *
 * The create flow mirrors the backend contract: a plain POST may be refused
 * with POSSIBLE_DUPLICATE; the UI checks first (check-duplicates) and offers
 * an explicit "create anyway" (allow_duplicate) only when candidates exist.
 */
import type { components } from "@markbook/api-client";
import { useState, type FormEvent, type ReactNode } from "react";
import { Link } from "react-router";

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
import { fmtDate } from "../lib/date";
import { unwrap, useApiQuery } from "../hooks/useApiQuery";

type Student = components["schemas"]["StudentResponse"];
type Candidate = components["schemas"]["DuplicateCandidate"];
type Session = components["schemas"]["AcademicSessionResponse"];
type Class = components["schemas"]["ClassResponse"];
type Section = components["schemas"]["SectionResponse"];
type Guardian = components["schemas"]["GuardianResponse"];

/** B2 (owner brief 2026-12-27): the DoB field is dd/mm/yyyy text, but the API
 * wants ISO. Converts a dd/mm/yyyy entry to yyyy-mm-dd; anything else passes
 * through unchanged so the backend's validator gives the precise error. */
const dobToIso = (v: FormDataEntryValue | null): string | null => {
  const s = String(v ?? "").trim();
  if (s === "") return null;
  const m = /^(\d{1,2})\/(\d{1,2})\/(\d{4})$/.exec(s);
  if (!m) return s;
  const [, d = "", mo = "", y = ""] = m;
  return `${y}-${mo.padStart(2, "0")}-${d.padStart(2, "0")}`;
};

/** Shared G2 archive/unarchive: POSTs the student's version, reloads, and
 * surfaces any guard refusal (e.g. the student is mid-session) as a row error. */
const toggleStatus = async (
  op: "archive" | "unarchive",
  s: Student,
  reload: () => void,
  setRowError: (msg: string | null) => void,
): Promise<void> => {
  setRowError(null);
  try {
    await unwrap(
      api.POST(
        op === "archive"
          ? "/api/v1/students/{student_id}/archive"
          : "/api/v1/students/{student_id}/unarchive",
        {
          params: {
            header: { "Idempotency-Key": newIdempotencyKey() },
            path: { student_id: s.id },
          },
          body: { version: s.version },
        },
      ),
    );
    reload();
  } catch (err) {
    setRowError(problemMessage(err));
  }
};

/** Local copy of AcademicPage's CreateForm (module-private by design). */function CreateForm({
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

interface StudentDraft {
  first_name: string;
  middle_name: string | null;
  last_name: string;
  dob: string | null;
  sex: string | null;
  admission_no: string | null;
}

const draftFrom = (f: FormData): StudentDraft => ({
  first_name: String(f.get("first_name") || ""),
  middle_name: String(f.get("middle_name") || "") || null,
  last_name: String(f.get("last_name") || ""),
  dob: dobToIso(f.get("dob")),
  sex: String(f.get("sex") || "") || null,
  admission_no: String(f.get("admission_no") || "") || null,
});

/**
 * Create panel with the duplicate gate: submit runs check-duplicates first;
 * candidates are shown with an explicit "create anyway" confirmation.
 */
function CreateStudentPanel({
  canCreate,
  onCreated,
}: {
  canCreate: boolean;
  onCreated: () => void;
}) {
  const [candidates, setCandidates] = useState<{
    draft: StudentDraft;
    hits: Candidate[];
  } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);

  const create = async (draft: StudentDraft, allow: boolean) => {
    await unwrap(
      api.POST("/api/v1/students", {
        params: { header: { "Idempotency-Key": newIdempotencyKey() } },
        body: { ...draft, guardian_ids: [], allow_duplicate: allow },
      }),
    );
    setDone(`${draft.first_name} ${draft.last_name} created`);
    setCandidates(null);
    onCreated();
  };

  const check = async (f: FormData) => {
    setBusy(true);
    setError(null);
    setDone(null);
    const draft = draftFrom(f);
    try {
      const check = await unwrap(
        api.POST("/api/v1/students/check-duplicates", {
          body: { first_name: draft.first_name, last_name: draft.last_name },
        }),
      );
      if (check.candidates.length > 0) {
        setCandidates({ draft, hits: check.candidates });
      } else {
        await create(draft, false);
      }
    } catch (err) {
      setError(problemMessage(err));
    } finally {
      setBusy(false);
    }
  };

  if (!canCreate) return null;
  return (
    <Panel title="Enrol student">
      <form
        className="inline-form"
        onSubmit={async (e: FormEvent<HTMLFormElement>) => {
          e.preventDefault();
          await check(new FormData(e.currentTarget));
        }}
      >
        <Field label="First name">
          <input name="first_name" required />
        </Field>
        <Field label="Middle">
          <input name="middle_name" />
        </Field>
        <Field label="Last name">
          <input name="last_name" required />
        </Field>
        <Field label="Date of birth">
          <input name="dob" placeholder="dd/mm/yyyy" inputMode="numeric" />
        </Field>
        <Field label="Sex">
          <select name="sex" defaultValue="">
            <option value="">—</option>
            <option value="m">Male</option>
            <option value="f">Female</option>
          </select>
        </Field>
        <Field label="Admission no.">
          <input name="admission_no" />
        </Field>
        <button type="submit" disabled={busy}>
          Check &amp; create
        </button>
      </form>
      {error && <ErrorBanner message={error} />}
      {done && <p className="loading">{done}</p>}
      {candidates && (
        <div className="duplicate-confirm">
          <p>
            <strong>{candidates.hits.length} similar student(s) found:</strong>
          </p>
          <DataTable headers={["Name", "DOB", "Admission no.", "Similarity"]}>
            {candidates.hits.map((c) => (
              <tr key={c.student_id}>
                <td>
                  {c.first_name} {c.last_name}
                </td>
                <td>{fmtDate(c.dob) || "—"}</td>
                <td>{c.admission_no ?? "—"}</td>
                <td>{Math.round(c.similarity * 100)}%</td>
              </tr>
            ))}
          </DataTable>
          <button
            type="button"
            disabled={busy}
            onClick={() => create(candidates.draft, true)}
          >
            Create anyway (allow duplicate)
          </button>{" "}
          <button
            type="button"
            onClick={() => {
              setCandidates(null);
            }}
          >
            Cancel
          </button>
        </div>
      )}
    </Panel>
  );
}

function EnrolForm({
  studentId,
  onDone,
}: {
  studentId: string;
  onDone: () => void;
}) {
  const sessionsQ = useApiQuery(
    () => unwrap(api.GET("/api/v1/academic-sessions", {})),
    [],
  );
  const classesQ = useApiQuery(
    () => unwrap(api.GET("/api/v1/classes", {})),
    [],
  );
  const [sessionId, setSessionId] = useState("");
  const [classId, setClassId] = useState("");
  const sectionsQ = useApiQuery(
    () =>
      classId
        ? unwrap(
            api.GET("/api/v1/sections", {
              params: { query: { class_id: classId } },
            }),
          )
        : Promise.resolve([] as Section[]),
    [classId],
  );
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  return (
    <form
      className="inline-form"
      onSubmit={async (e: FormEvent<HTMLFormElement>) => {
        e.preventDefault();
        setBusy(true);
        setError(null);
        try {
          const f = new FormData(e.currentTarget);
          const section = String(f.get("section_id") || "");
          await unwrap(
            api.POST("/api/v1/enrolments", {
              params: { header: { "Idempotency-Key": newIdempotencyKey() } },
              body: {
                student_id: studentId,
                session_id: String(f.get("session_id") || ""),
                class_id: String(f.get("class_id") || ""),
                ...(section ? { section_id: section } : {}),
              },
            }),
          );
          onDone();
        } catch (err) {
          setError(problemMessage(err));
        } finally {
          setBusy(false);
        }
      }}
    >
      <Field label="Session">
        <select
          name="session_id"
          required
          value={sessionId}
          onChange={(e) => setSessionId(e.target.value)}
        >
          <option value="">—</option>
          {(sessionsQ.data ?? []).map((s: Session) => (
            <option key={s.id} value={s.id}>
              {s.name}
            </option>
          ))}
        </select>
      </Field>
      <Field label="Class">
        <select
          name="class_id"
          required
          value={classId}
          onChange={(e) => setClassId(e.target.value)}
        >
          <option value="">—</option>
          {(classesQ.data ?? []).map((c: Class) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </select>
      </Field>
      <Field label="Section">
        <select name="section_id" defaultValue="">
          <option value="">—</option>
          {(sectionsQ.data ?? []).map((s: Section) => (
            <option key={s.id} value={s.id}>
              {s.name}
            </option>
          ))}
        </select>
      </Field>
      <button type="submit" disabled={busy || !sessionId || !classId}>
        Enrol
      </button>
      {error && <ErrorBanner message={error} />}
    </form>
  );
}

function GuardiansPanel({
  studentId,
  canCreate,
}: {
  studentId: string;
  canCreate: boolean;
}) {
  const q = useApiQuery(
    () =>
      unwrap(
        api.GET("/api/v1/students/{student_id}/guardians", {
          params: { path: { student_id: studentId } },
        }),
      ),
    [studentId],
  );
  return (
    <div>
      {q.loading && <Loading />}
      {q.error && <ErrorBanner message={q.error} />}
      {q.data && q.data.length === 0 && <Empty label="No guardians linked." />}
      {q.data && q.data.length > 0 && (
        <DataTable headers={["Name", "Phone", "Email"]}>
          {q.data.map((g: Guardian) => (
            <tr key={g.id}>
              <td>{g.name}</td>
              <td>{g.phone ?? "—"}</td>
              <td>{g.email ?? "—"}</td>
            </tr>
          ))}
        </DataTable>
      )}
      {canCreate && (
        <CreateForm
          can={canCreate}
          submitLabel="Create & link guardian"
          onSubmit={async (f) => {
            const g = await unwrap(
              api.POST("/api/v1/guardians", {
                params: { header: { "Idempotency-Key": newIdempotencyKey() } },
                body: {
                  name: String(f.get("name") || ""),
                  phone: String(f.get("phone") || "") || null,
                  email: String(f.get("email") || "") || null,
                  address: String(f.get("address") || "") || null,
                },
              }),
            );
            await unwrap(
              api.POST("/api/v1/students/{student_id}/guardians", {
                params: {
                  header: { "Idempotency-Key": newIdempotencyKey() },
                  path: { student_id: studentId },
                },
                body: { guardian_id: g.id, is_primary: false },
              }),
            );
            q.reload();
          }}
        >
          <Field label="Guardian name">
            <input name="name" required />
          </Field>
          <Field label="Phone">
            <input name="phone" />
          </Field>
          <Field label="Email">
            <input name="email" />
          </Field>
        </CreateForm>
      )}
    </div>
  );
}

function StudentsPageInner() {
  const { profile } = useAuth();
  const canCreate = hasPermission(profile, "students.create");
  const canArchive = hasPermission(profile, "students.archive");
  const canViewDetails = hasPermission(profile, "students.view_details");
  const canEdit = hasPermission(profile, "students.edit");
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  const [sessionId, setSessionId] = useState("");
  const [classId, setClassId] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const [rowError, setRowError] = useState<string | null>(null);
  const sessionsQ = useApiQuery(
    () => unwrap(api.GET("/api/v1/academic-sessions", {})),
    [],
  );
  const classesQ = useApiQuery(
    () =>
      sessionId
        ? unwrap(api.GET("/api/v1/classes", {}))
        : Promise.resolve([] as Class[]),
    [sessionId],
  );
  const listQ = usePagedQuery(
    (pageSize, cursor, before) => {
      const query = {
        ...(q ? { q } : {}),
        ...(status ? { status } : {}),
        ...(sessionId ? { session_id: sessionId } : {}),
        ...(classId ? { class_id: classId } : {}),
        ...(before ? { before } : cursor ? { cursor } : {}),
        page_size: pageSize,
      };
      return unwrap(api.GET("/api/v1/students", { params: { query } }));
    },
    [q, status, sessionId, classId],
  );
  const sel = useRowSelection(listQ.page.items);
  const studentById = (id: string): Student | undefined =>
    listQ.page.items.find((s) => s.id === id);
  const bulkArchive = (ids: string[]): Promise<void> => {
    const targets = ids.filter(
      (id) => studentById(id)?.status === "active",
    );
    if (targets.length === 0) return Promise.resolve();
    return runEach(
      (id) =>
        api.POST("/api/v1/students/{student_id}/archive", {
          params: {
            header: { "Idempotency-Key": newIdempotencyKey() },
            path: { student_id: id },
          },
          body: { version: studentById(id)?.version ?? 1 },
        }),
      targets,
    ).then(() => listQ.reload());
  };
  const bulkUnarchive = (ids: string[]): Promise<void> => {
    const targets = ids.filter(
      (id) => studentById(id)?.status === "archived",
    );
    if (targets.length === 0) return Promise.resolve();
    return runEach(
      (id) =>
        api.POST("/api/v1/students/{student_id}/unarchive", {
          params: {
            header: { "Idempotency-Key": newIdempotencyKey() },
            path: { student_id: id },
          },
          body: { version: studentById(id)?.version ?? 1 },
        }),
      targets,
    ).then(() => listQ.reload());
  };
  return (
    <section>
      <h2>Students</h2>
      <CreateStudentPanel canCreate={canCreate} onCreated={listQ.reload} />
      <Panel title="All students">
        <div className="inline-form">
          <Field label="Search">
            <input
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder="name, class or ID…"
            />
          </Field>
          <Field label="Status">
            <select value={status} onChange={(e) => setStatus(e.target.value)}>
              <option value="">all</option>
              <option value="active">active</option>
              <option value="archived">archived</option>
            </select>
          </Field>
          <Field label="Session">
            <select
              value={sessionId}
              onChange={(e) => {
                setSessionId(e.target.value);
                setClassId("");
              }}
            >
              <option value="">all</option>
              {(sessionsQ.data ?? []).map((s: Session) => (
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
              disabled={!sessionId}
            >
              <option value="">all</option>
              {(classesQ.data ?? []).map((c: Class) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </select>
          </Field>
        </div>
        {listQ.loading && <Loading />}
        {listQ.error && <ErrorBanner message={listQ.error} />}
        {listQ.page.items.length === 0 && !listQ.loading && (
          <Empty label="No students match." />
        )}
        {listQ.page.items.length > 0 && (
          <>
            <BulkBar
              ids={[...sel.selected]}
              onClear={sel.clear}
              actions={[
                ...(canArchive
                  ? [
                      {
                        label: "Archive selected",
                        danger: true,
                        confirm: `Archive ${[...sel.selected].length} student(s)? They stop appearing in new sessions but their history is kept.`,
                        run: bulkArchive,
                      },
                    ]
                  : []),
                ...(canEdit
                  ? [
                      {
                        label: "Unarchive selected",
                        confirm: `Unarchive ${[...sel.selected].length} student(s)?`,
                        run: bulkUnarchive,
                      },
                    ]
                  : []),
              ]}
            />
            <DataTable
              headers={[
                <SelectAllCheckbox
                  key="sel"
                  allSelected={sel.allSelected}
                  onToggle={sel.toggleAll}
                />,
                "Name",
                "Admission no.",
                "Sex",
                "DOB",
                "Status",
                "",
              ]}
            >
              {listQ.page.items.map((s: Student) => (
                <tr key={s.id}>
                  <td>
                    <SelectRowCheckbox
                      id={s.id}
                      checked={sel.selected.has(s.id)}
                      onToggle={() => sel.toggle(s.id)}
                      label={`Select ${s.first_name} ${s.last_name}`}
                    />
                  </td>
                  <td>
                    {canViewDetails ? (
                      <Link to={`/students/${s.id}`}>
                        {s.first_name} {s.middle_name ?? ""} {s.last_name}
                      </Link>
                    ) : (
                      <>
                        {s.first_name} {s.middle_name ?? ""} {s.last_name}
                      </>
                    )}
                  </td>
                  <td>{s.admission_no ?? "—"}</td>
                  <td>
                    {s.sex === "m"
                      ? "Male"
                      : s.sex === "f"
                        ? "Female"
                        : (s.sex ?? "—")}
                  </td>
                  <td>{fmtDate(s.dob) || "—"}</td>
                  <td>{s.status}</td>
                  <td className="row-actions">
                    {s.status === "active" ? (
                      <button
                        type="button"
                        onClick={() => setOpen(open === s.id ? null : s.id)}
                      >
                        Enrol / guardians
                      </button>
                    ) : (
                      <></>
                    )}
                    {s.status === "active" && canArchive && (
                      <RowMenu
                        label="Student actions"
                        items={[
                          {
                            label: "Archive student",
                            danger: true,
                            onSelect: () =>
                              toggleStatus(
                                "archive",
                                s,
                                listQ.reload,
                                setRowError,
                              ),
                          },
                        ]}
                      />
                    )}
                    {s.status === "archived" && canEdit && (
                      <RowMenu
                        label="Student actions"
                        items={[
                          {
                            label: "Unarchive student",
                            onSelect: () =>
                              toggleStatus(
                                "unarchive",
                                s,
                                listQ.reload,
                                setRowError,
                              ),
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
        {open && listQ.page.items.length > 0 && (
          <div className="student-detail">
            {(() => {
              const s = listQ.page.items.find((x: Student) => x.id === open);
              if (!s || s.status !== "active") return null;
              return (
                <>
                  <p>
                    <strong>
                      {s.first_name} {s.last_name}
                    </strong>{" "}
                    — actions
                  </p>
                  <EnrolForm studentId={s.id} onDone={listQ.reload} />
                  <GuardiansPanel studentId={s.id} canCreate={canCreate} />
                </>
              );
            })()}
          </div>
        )}
      </Panel>
    </section>
  );
}

export function StudentsPage() {
  const { profile } = useAuth();
  if (!hasPermission(profile, "students.view")) {
    return (
      <section>
        <h2>Students</h2>
        <ErrorBanner message="You do not have permission to view students." />
      </section>
    );
  }
  return <StudentsPageInner />;
}
