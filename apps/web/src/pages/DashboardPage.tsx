/**
 * Dashboard — Phase 8, owner brief 2026-12-27 "populate the dashboard":
 * a single `GET /api/v1/dashboard/summary` call, permission-gated on the
 * server (a field the actor cannot see is `None`, not an error). The page
 * renders whatever the summary contains — counts, the review pipeline,
 * per-role "things to review" queues, and the recent activity feed.
 *
 * `/assessments?state=...` links land on the workflows the actor can act on;
 * `/devices` lands on device approval.
 */
import type { components } from "@markbook/api-client";
import { useAuth } from "../auth/AuthContext";
import { api } from "../api/client";
import { ErrorBanner, Loading, Panel } from "../components/ui";
import { unwrap, useApiQuery } from "../hooks/useApiQuery";
import { fmtDateTime } from "../lib/date";

type Summary = components["schemas"]["DashboardSummary"];
type ReviewQueue = components["schemas"]["ReviewQueue"];
type ActivityItem = components["schemas"]["ActivityItem"];

/** Outcome of the single summary fetch: a (rare) failure shows an error. */
function useDashboard(): { data: Summary | null; error: string | null } {
  const q = useApiQuery(async (): Promise<Summary> => {
    const result = await unwrap(api.GET("/api/v1/dashboard/summary", {}));
    return result;
  }, []);
  return { data: q.data as Summary | null, error: q.error };
}

const queueHref = (q: ReviewQueue): string =>
  q.workflow_state ? `${q.href}?state=${encodeURIComponent(q.workflow_state)}` : q.href;

export function DashboardPage() {
  useAuth();
  const { data, error } = useDashboard();

  const tiles: Array<{ label: string; value: string }> = [];
  if (data) {
    if (data.current_session) {
      tiles.push({ label: "Current session", value: data.current_session.name });
    }
    if (data.students_total !== null && data.students_total !== undefined) {
      tiles.push({ label: "Students", value: String(data.students_total) });
    }
    if (data.guardians_total !== null && data.guardians_total !== undefined) {
      tiles.push({ label: "Guardians", value: String(data.guardians_total) });
    }
    if (data.classes_total !== null && data.classes_total !== undefined) {
      tiles.push({ label: "Classes", value: String(data.classes_total) });
    }
    if (data.subjects_total !== null && data.subjects_total !== undefined) {
      tiles.push({ label: "Subjects", value: String(data.subjects_total) });
    }
    if (data.assessments_total !== null && data.assessments_total !== undefined) {
      tiles.push({ label: "Assessments", value: String(data.assessments_total) });
    }
  }

  const openQueues = data?.things_to_review.filter((q) => q.count > 0) ?? [];
  const hasQueues = (data?.things_to_review.length ?? 0) > 0;
  const activity = data?.recent_activity ?? null;

  return (
    <section>
      <h2>Dashboard</h2>
      {error && <ErrorBanner message={error} />}
      {!data && !error ? <Loading label="Loading dashboard…" /> : null}
      {data && (
        <>
          {tiles.length > 0 && (
            <div className="stat-row">
              {tiles.map((t) => (
                <div className="stat-tile" key={t.label}>
                  <span className="stat-label">{t.label}</span>
                  <span className="stat-value">{t.value}</span>
                </div>
              ))}
            </div>
          )}

          {data.pending_reviews && (
            <Panel title="Pending reviews">
              <div className="stat-row stat-row-compact">
                <div className="stat-tile">
                  <span className="stat-label">Awaiting review start</span>
                  <span className="stat-value">{data.pending_reviews.submitted}</span>
                </div>
                <div className="stat-tile">
                  <span className="stat-label">Under review</span>
                  <span className="stat-value">{data.pending_reviews.under_review}</span>
                </div>
              </div>
            </Panel>
          )}

          {hasQueues && (
            <Panel title="Things to review">
              {openQueues.length === 0 ? (
                <p className="hint">All caught up — nothing is waiting on you.</p>
              ) : (
                <ul className="queue-list">
                  {openQueues.map((q) => (
                    <li key={q.key}>
                      <a href={queueHref(q)} className="queue-link">
                        <span>{q.label}</span>
                        <span className="queue-count">{q.count}</span>
                      </a>
                    </li>
                  ))}
                </ul>
              )}
            </Panel>
          )}

          {activity !== null && (
            <Panel title="Latest activity">
              {activity.length === 0 ? (
                <p className="hint">No activity recorded yet.</p>
              ) : (
                <ul className="activity-list">
                  {activity.map((a: ActivityItem, i: number) => (
                    <li key={i}>
                      <span className="activity-label">{a.label}</span>
                      {" — "}
                      <span className="activity-actor">
                        {a.actor_name ? a.actor_name : "System"}
                      </span>
                      <span className="activity-time">{fmtDateTime(a.at)}</span>
                    </li>
                  ))}
                </ul>
              )}
            </Panel>
          )}
        </>
      )}
    </section>
  );
}
