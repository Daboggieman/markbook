/**
 * System — the universal governing console (Phase 8, owner brief 2026-12-29).
 * Operator-only (Profile.is_super_admin; the server enforces it independently
 * via `require_system_admin`). Renders the alert box the nightly audit-chain
 * job writes a break into (`audit.chain_break`), lets the operator post
 * notifications/update alerts, and manages the school registry — including
 * per-school footing counts.
 *
 * The page is honest about its v1 surface: first-device approval exists as an
 * API endpoint (`POST /system/schools/{id}/devices/{device_id}/approve-first`)
 * and is covered by API tests; the console UI for it is a follow-up.
 */
import type { components } from "@markbook/api-client";
import { useEffect, useState, type FormEvent } from "react";

import { useAuth } from "../auth/AuthContext";
import { api, newIdempotencyKey } from "../api/client";
import { problemMessage } from "../api/problem";
import {
  DataTable,
  Empty,
  ErrorBanner,
  Field,
  Loading,
  Panel,
  Pager,
} from "../components/ui";
import { usePagedQuery } from "../hooks/usePagedQuery";
import { unwrap } from "../hooks/useApiQuery";
import { fmtDateTime } from "../lib/date";

type SystemAlertItem = components["schemas"]["SystemAlertItem"];
type SchoolRegistryItem = components["schemas"]["SchoolRegistryItem"];
type SchoolFooting = components["schemas"]["SchoolFootingOut"];

const SEVERITIES = ["info", "warning", "critical"] as const;

function parseJsonDetails(raw: string): Record<string, unknown> {
  const trimmed = raw.trim();
  if (!trimmed) return {};
  const parsed: unknown = JSON.parse(trimmed);
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
    throw new Error("Details must be a JSON object like {\"key\": \"value\"}");
  }
  return parsed as Record<string, unknown>;
}

/**
 * The console proper — all data hooks live here, so a blocked deep link
 * never fires a system API call.
 */
function SystemConsole() {
  const [noticeBusy, setNoticeBusy] = useState(false);
  const [registerBusy, setRegisterBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const alertsQ = usePagedQuery((pageSize, cursor, before) => {
    const query = {
      ...(before ? { before } : cursor ? { cursor } : {}),
      page_size: pageSize,
    };
    return unwrap(api.GET("/api/v1/system/alerts", { params: { query } }));
  }, []);

  const [registry, setRegistry] = useState<SchoolRegistryItem[] | null>(null);
  const [footings, setFootings] = useState<Record<string, SchoolFooting>>({});
  const [registryError, setRegistryError] = useState<string | null>(null);
  const [registryTick, setRegistryTick] = useState(0);
  useEffect(() => {
    let live = true;
    setRegistryError(null);
    unwrap(api.GET("/api/v1/system/schools", {}))
      .then(async (schools) => {
        if (!live) return;
        setRegistry(schools);
        // per-school footing (RLS-correct server-side); tolerate a failed one
        const bits = await Promise.all(
          schools.map(async (s) => {
            try {
              const f = await unwrap(
                api.GET("/api/v1/system/schools/{school_id}/footing", {
                  params: { path: { school_id: s.id } },
                }),
              );
              return [s.id, f] as const;
            } catch {
              return [s.id, null] as const;
            }
          }),
        );
        if (live) {
          setFootings(
            Object.fromEntries(bits.filter(([, f]) => f !== null)) as Record<
              string,
              SchoolFooting
            >,
          );
        }
      })
      .catch((err) => {
        if (live) setRegistryError(problemMessage(err));
      });
    return () => {
      live = false;
    };
  }, [registryTick]);

  async function postNotice(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    const data = new FormData(form);
    setNoticeBusy(true);
    setError(null);
    setNotice(null);
    try {
      const details = parseJsonDetails(String(data.get("details") ?? ""));
      await unwrap(
        api.POST("/api/v1/system/alerts", {
          body: {
            code: String(data.get("code") ?? "system.notice"),
            severity: (String(data.get("severity") ?? "info") as
              | "info"
              | "warning"
              | "critical"),
            details,
          },
        }),
      );
      setNotice(`Notice posted — the alert box now shows it at the top.`);
      form.reset();
      alertsQ.reload();
    } catch (err) {
      setError(problemMessage(err));
    } finally {
      setNoticeBusy(false);
    }
  }

  async function registerSchool(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    const data = new FormData(form);
    setRegisterBusy(true);
    setError(null);
    setNotice(null);
    try {
      await unwrap(
        api.POST("/api/v1/system/schools", {
          params: { header: { "Idempotency-Key": newIdempotencyKey() } },
          body: { name: String(data.get("name") ?? "") },
        }),
      );
      setNotice("School registered into the universal system.");
      form.reset();
      setRegistryTick((t) => t + 1); // refetch the registry (with footings)
    } catch (err) {
      setError(problemMessage(err));
    } finally {
      setRegisterBusy(false);
    }
  }

  return (
    <section>
      <h2>System</h2>
      <p className="hint">
        The universal governing realm: every school's alert box (the nightly
        audit-chain job writes a break here), notifications, and the school
        registry.
      </p>
      {error && <ErrorBanner message={error} />}
      {notice && <p role="status">{notice}</p>}

      <Panel title="Post a notification / update alert">
        <form onSubmit={postNotice} className="inline-form">
          <Field label="Code">
            <input name="code" defaultValue="update.available" maxLength={64} />
          </Field>
          <Field label="Severity">
            <select name="severity" defaultValue="info">
              {SEVERITIES.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Details (JSON)">
            <input
              name="details"
              placeholder='{"min_version": "1.2.0"}'
              maxLength={500}
            />
          </Field>
          <button type="submit" disabled={noticeBusy}>
            Post notice
          </button>
        </form>
      </Panel>

      <Panel title={`Alert box — school-wide`}>
        {alertsQ.loading ? (
          <Loading label="Loading alerts…" />
        ) : alertsQ.error ? (
          <ErrorBanner message={alertsQ.error} />
        ) : alertsQ.page.items.length === 0 ? (
          <Empty label="No alerts yet — the audit verification found nothing to flag." />
        ) : (
          <>
            <DataTable
              headers={["When", "Severity", "Code", "School", "Details"]}
            >
              {alertsQ.page.items.map((a: SystemAlertItem) => (
                <tr key={a.id}>
                  <td>{fmtDateTime(a.at)}</td>
                  <td>
                    <span
                      className={`state-badge ${
                        a.severity === "critical"
                          ? "state-locked"
                          : a.severity === "warning"
                            ? "state-pending"
                            : "state-draft"
                      }`}
                    >
                      {a.severity}
                    </span>
                  </td>
                  <td>
                    <code>{a.code}</code>
                  </td>
                  <td>{a.school_id ? a.school_id.slice(0, 8) : "system-wide"}</td>
                  <td>
                    {a.details ? <code>{JSON.stringify(a.details)}</code> : "—"}
                  </td>
                </tr>
              ))}
            </DataTable>
            <Pager
              canPrev={alertsQ.canPrev}
              canNext={alertsQ.canNext}
              onPrev={alertsQ.prev}
              onNext={alertsQ.next}
              range={alertsQ.rangeText}
              pageSize={alertsQ.pageSize}
              onPageSize={alertsQ.setPageSize}
            />
          </>
        )}
      </Panel>

      <Panel title="School registry">
        <form onSubmit={registerSchool} className="inline-form">
          <Field label="School name">
            <input name="name" placeholder="Brightfield College" maxLength={255} />
          </Field>
          <button type="submit" disabled={registerBusy}>
            Register school
          </button>
        </form>
        {registryError && <ErrorBanner message={registryError} />}
        {registry === null && !registryError ? (
          <Loading label="Loading registry…" />
        ) : registry === null ? null : registry.length === 0 ? (
          <Empty label="No schools registered yet." />
        ) : (
          <ul className="activity-list">
            {registry.map((s) => {
              const f = footings[s.id];
              return (
                <li key={s.id}>
                  <span className="activity-label">{s.name}</span>
                  <span className="activity-time">
                    since {fmtDateTime(s.created_at)}
                  </span>
                  {f && (
                    <span className="activity-time">
                      · {f.device_count} devices · {f.active_user_count} active
                      users
                    </span>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </Panel>
    </section>
  );
}

/**
 * The page gate: only the markbook system administrator sees the console.
 * The server enforces `require_system_admin` independently — this guard stops
 * a blocked deep link from even mounting the console's data-fetching hooks.
 */
export function SystemPage() {
  const { profile } = useAuth();
  if (!profile?.is_super_admin) {
    return (
      <section>
        <h2>System</h2>
        <p className="hint">
          The universal governing console is for markbook's system administrator.
        </p>
      </section>
    );
  }
  return <SystemConsole />;
}
