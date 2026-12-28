/**
 * Dashboard — F1/F2 (owner brief 2026-12-27): the old dev placeholder
 * ("Signed in as … effective permissions …") is gone. Starter set replaces
 * it: at-a-glance counts (students / classes / subjects / assessments), the
 * current academic session, and the five newest assessments. This is a
 * PROPOSAL for discussion — the owner explicitly wants to decide what the
 * dashboard should hold.
 *
 * Every fetch degrades independently: a tile the actor has no permission to
 * see is simply not shown, so the dashboard never 500s under a limited role.
 */
import type { components } from "@markbook/api-client";
import { useAuth } from "../auth/AuthContext";
import { api } from "../api/client";
import { ErrorBanner, Loading, Panel } from "../components/ui";
import { unwrap, useApiQuery } from "../hooks/useApiQuery";

type Session = components["schemas"]["AcademicSessionResponse"];
type Term = components["schemas"]["TermResponse"];
type Class = components["schemas"]["ClassResponse"];
type Subject = components["schemas"]["SubjectResponse"];
type Assessment = components["schemas"]["AssessmentResponse"];

/** Outcome of one dashboard fetch: a permission miss shows as `ok: false`. */
type Out<T> = { ok: true; value: T } | { ok: false; value: undefined };

async function ok<T>(fn: () => Promise<T>): Promise<Out<T>> {
  try {
    return { ok: true, value: await fn() };
  } catch {
    return { ok: false, value: undefined };
  }
}

interface DashboardData {
  current: Session | undefined;
  termsOut: Out<Term[]>;
  studentsTotal: number | null;
  classesOut: Out<Class[]>;
  subjectsOut: Out<Subject[]>;
  assessmentsOut: Out<{ items: Assessment[]; total: number }>;
}

function useDashboard(): { data: DashboardData | null; error: string | null } {
  const q = useApiQuery(async (): Promise<DashboardData> => {
    const sessionsOut = await ok(() => unwrap(api.GET("/api/v1/academic-sessions", {})));
    const sessions = sessionsOut.ok ? (sessionsOut.value ?? []) : [];
    const current = sessions.find((s) => s.is_current);
    const termsOut: Out<Term[]> = current
      ? await ok(() =>
          unwrap(
            api.GET("/api/v1/terms", {
              params: { query: { session_id: current.id } },
            }),
          ),
        )
      : { ok: false, value: undefined };
    const studentsOut = await ok(() =>
      unwrap(api.GET("/api/v1/students", { params: { query: { page_size: 1 } } })),
    );
    const classesOut = await ok(() => unwrap(api.GET("/api/v1/classes", {})));
    const subjectsOut = await ok(() => unwrap(api.GET("/api/v1/subjects", {})));
    const assessmentsOut = await ok(() =>
      unwrap(
        api.GET("/api/v1/assessments", {
          params: { query: { page_size: 5 } },
        }),
      ),
    );
    return {
      current,
      termsOut,
      studentsTotal: studentsOut.ok ? studentsOut.value?.total ?? 0 : null,
      classesOut,
      subjectsOut,
      assessmentsOut,
    };
  }, []);
  return { data: q.data as DashboardData | null, error: q.error };
}

const termName = (terms: Term[] | undefined, id: string): string =>
  terms?.find((t) => t.id === id)?.name ?? id.slice(0, 8);
const className = (classes: Class[] | undefined, id: string): string =>
  classes?.find((c) => c.id === id)?.name ?? id.slice(0, 8);
const subjectName = (subjects: Subject[] | undefined, id: string): string =>
  subjects?.find((s) => s.id === id)?.name ?? id.slice(0, 8);

export function DashboardPage() {
  useAuth();
  const { data, error } = useDashboard();

  return (
    <section>
      <h2>Dashboard</h2>
      {error && <ErrorBanner message={error} />}
      {!data && !error ? <Loading label="Loading dashboard…" /> : null}
      {data && (
        <>
          <div className="stat-row">
            {data.current && (
              <div className="stat-tile">
                <span className="stat-label">Current session</span>
                <span className="stat-value">{data.current.name}</span>
              </div>
            )}
            {data.studentsTotal !== null && (
              <div className="stat-tile">
                <span className="stat-label">Students</span>
                <span className="stat-value">{data.studentsTotal}</span>
              </div>
            )}
            {data.classesOut.ok && (
              <div className="stat-tile">
                <span className="stat-label">Classes</span>
                <span className="stat-value">{(data.classesOut.value ?? []).length}</span>
              </div>
            )}
            {data.subjectsOut.ok && (
              <div className="stat-tile">
                <span className="stat-label">Subjects</span>
                <span className="stat-value">{(data.subjectsOut.value ?? []).length}</span>
              </div>
            )}
            {data.assessmentsOut.ok && (
              <div className="stat-tile">
                <span className="stat-label">Assessments</span>
                <span className="stat-value">{data.assessmentsOut.value?.total ?? 0}</span>
              </div>
            )}
          </div>

          <Panel title="Recent assessments">
            {!data.assessmentsOut.ok ? (
              <p className="hint">You do not have permission to view assessments.</p>
            ) : (data.assessmentsOut.value?.items.length ?? 0) === 0 ? (
              <p className="hint">No assessments yet.</p>
            ) : (
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Subject</th>
                    <th>Term</th>
                    <th>Class</th>
                    <th>State</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody>
                  {(data.assessmentsOut.value?.items ?? []).map((a: Assessment) => (
                    <tr key={a.id}>
                      <td>{subjectName(data.subjectsOut.ok ? data.subjectsOut.value : undefined, a.subject_id)}</td>
                      <td>{termName(data.termsOut.ok ? data.termsOut.value : undefined, a.term_id)}</td>
                      <td>{className(data.classesOut.ok ? data.classesOut.value : undefined, a.class_id)}</td>
                      <td>
                        <span className={`state-badge state-${a.workflow_state}`}>
                          {a.workflow_state}
                        </span>
                      </td>
                      <td>
                        <a href={`/assessments/${a.id}/sheet`}>Sheet</a>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </Panel>
        </>
      )}
    </section>
  );
}
