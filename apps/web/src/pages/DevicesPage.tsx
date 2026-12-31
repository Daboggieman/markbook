/**
 * Devices screen (Phase 7, spec §11.1): register a device for offline work,
 * see your registered devices, revoke one. The per-device key is shown
 * EXACTLY ONCE — the registration response is its only delivery — so the
 * page makes the copy affordance unmissable.
 *
 * Self-service: any signed-in actor registers/revokes their OWN devices;
 * the backend enforces ownership independently (the UI merely mirrors it).
 */
import type { components } from "@markbook/api-client";
import { useEffect, useState, type FormEvent } from "react";

import { hasPermission, useAuth } from "../auth/AuthContext";
import { api, deviceIdentity, deviceId, newIdempotencyKey } from "../api/client";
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
import {
  BulkBar,
  runEach,
  SelectAllCheckbox,
  SelectRowCheckbox,
  useRowSelection,
} from "../components/selection";
import { fmtDate, fmtDateTime } from "../lib/date";

type DeviceItem = components["schemas"]["DeviceListItem"];

export function DevicesPage() {
  const { profile } = useAuth();
  const canManage = hasPermission(profile, "devices.manage");
  // The "you" tag: the browser id immediately, then the machine-bound id when
  // the Tauri desktop reports it (the login gate resolves the same way).
  const [thisBrowser, setThisBrowser] = useState<string>(deviceId());
  useEffect(() => {
    let live = true;
    deviceIdentity().then((id) => {
      if (live) setThisBrowser(id);
    });
    return () => {
      live = false;
    };
  }, []);
  const devicesQ = usePagedQuery((pageSize, cursor, before) => {
    const query = {
      ...(before ? { before } : cursor ? { cursor } : {}),
      page_size: pageSize,
    };
    return unwrap(api.GET("/api/v1/sync/devices", { params: { query } }));
  }, []);
  const sel = useRowSelection(devicesQ.page.items);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [freshKey, setFreshKey] = useState<string | null>(null);

  if (devicesQ.loading) return <Loading label="Loading devices…" />;
  if (devicesQ.error) return <ErrorBanner message={devicesQ.error} />;

  const devices = devicesQ.page.items;
  const iAmHere = devices.some(
    (d) => d.identity === thisBrowser && !d.revoked_at,
  );

  async function approve(deviceIdToApprove: string) {
    setBusy(true);
    setError(null);
    try {
      await unwrap(
        api.POST("/api/v1/sync/devices/{device_id}/approve", {
          params: {
            header: { "Idempotency-Key": newIdempotencyKey() },
            path: { device_id: deviceIdToApprove },
          },
        }),
      );
      setNotice("Device approved — it can now sign in.");
      devicesQ.reload();
    } catch (err) {
      setError(problemMessage(err));
    } finally {
      setBusy(false);
    }
  }

  async function register(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    const data = new FormData(form);
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await unwrap(
        api.POST("/api/v1/sync/devices/register", {
          params: { header: { "Idempotency-Key": newIdempotencyKey() } },
          body: {
            label: String(data.get("label") ?? "") || undefined,
            platform: String(data.get("platform") ?? "") || undefined,
          },
        }),
      );
      setFreshKey(res.device_key);
      setNotice(
        `Device registered (${res.device_id.slice(0, 8)}…). Copy the key now — it is never shown again.`,
      );
      form.reset();
      devicesQ.reload();
    } catch (err) {
      setError(problemMessage(err));
    } finally {
      setBusy(false);
    }
  }

  async function revoke(deviceId: string) {
    setBusy(true);
    setError(null);
    try {
      await unwrap(
        api.POST("/api/v1/sync/devices/{device_id}/revoke", {
          params: {
            header: { "Idempotency-Key": newIdempotencyKey() },
            path: { device_id: deviceId },
          },
        }),
      );
      devicesQ.reload();
    } catch (err) {
      setError(problemMessage(err));
    } finally {
      setBusy(false);
    }
  }

  async function reregister(deviceId: string) {
    setBusy(true);
    setError(null);
    try {
      await unwrap(
        api.POST("/api/v1/sync/devices/{device_id}/re-register", {
          params: {
            header: { "Idempotency-Key": newIdempotencyKey() },
            path: { device_id: deviceId },
          },
        }),
      );
      setNotice(
        "Device is pending approval again — the next sign-in puts it in the queue for a device manager to approve.",
      );
      devicesQ.reload();
    } catch (err) {
      setError(problemMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section>
      <h2>Devices</h2>
      <p className="hint">
        Sign-in is restricted to registered devices (round-1 D1). The first
        login under a school registers that browser automatically; any other
        browser is held here as <em>pending</em> until an administrator
        approves it. You are{" "}
        {iAmHere ? (
          <>
            on a <strong>registered</strong> browser
          </>
        ) : (
          <>
            on browser <code>{thisBrowser.slice(0, 8)}…</code> — find it below
            or ask an administrator to approve it
          </>
        )}
        . Registering a device here also enables offline work.
      </p>

      <Panel title="Register a device">
        <form onSubmit={register} className="inline-form">
          <Field label="Label">
            <input name="label" placeholder="Staff laptop" maxLength={100} />
          </Field>
          <Field label="Platform">
            <input
              name="platform"
              placeholder="windows / mac / linux"
              maxLength={50}
            />
          </Field>
          <button type="submit" disabled={busy}>
            Register
          </button>
        </form>
        {freshKey && (
          <div role="status" className="device-key">
            <p>
              <strong>
                Device {notice ?? "registered"} — copy the key now; it is never
                shown again:
              </strong>
            </p>
            <code>{freshKey}</code>
          </div>
        )}
        {notice && !freshKey && <p role="status">{notice}</p>}
      </Panel>

      {error && <ErrorBanner message={error} />}

      <Panel title={`${devicesQ.page.total} devices`}>
        {devices.length === 0 ? (
          <Empty label="No devices registered yet." />
        ) : (
          <>
            {canManage && (
              <BulkBar
                ids={[...sel.selected]}
                onClear={sel.clear}
                actions={[
                  {
                    label: "Revoke selected",
                    danger: true,
                    confirm: `Revoke ${[...sel.selected].length} device(s)? Each wipes its local data on next contact.`,
                    run: (ids) =>
                      runEach(
                        (id) =>
                          api.POST(
                            "/api/v1/sync/devices/{device_id}/revoke",
                            {
                              params: {
                                header: {
                                  "Idempotency-Key": newIdempotencyKey(),
                                },
                                path: { device_id: id },
                              },
                            },
                          ),
                        ids,
                      ).then(() => devicesQ.reload()),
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
                "Device",
                "Registered",
                "Last seen",
                "Status",
                "",
              ]}
            >
              {devices.map((d: DeviceItem) => (
                <tr key={d.id}>
                  <td>
                    <SelectRowCheckbox
                      id={d.id}
                      checked={sel.selected.has(d.id)}
                      onToggle={() => sel.toggle(d.id)}
                      label={`Select ${d.label ?? d.identity?.slice(0, 8) ?? d.id}`}
                    />
                  </td>
                  <td>
                    <span className="device-label">
                      {d.label ?? (d.identity ? "Browser" : "—")}
                    </span>
                    {d.identity ? (
                      <span className="device-identity" title={d.identity}>
                        {d.identity.slice(0, 8)}…
                      </span>
                    ) : (
                      <span className="device-identity">sync</span>
                    )}
                  </td>
                  <td>{fmtDate(d.registered_at)}</td>
                  <td>
                    {d.last_seen_at ? fmtDateTime(d.last_seen_at) : "never"}
                  </td>
                  <td>
                    {d.revoked_at ? (
                      <span className="state-badge state-locked">revoked</span>
                    ) : d.pending_approval ? (
                      <span className="state-badge state-pending">pending</span>
                    ) : (
                      <span className="state-badge state-draft">active</span>
                    )}
                  </td>
                  <td>
                    {d.pending_approval && canManage && (
                      <button
                        type="button"
                        className="btn-mini"
                        disabled={busy}
                        onClick={() => void approve(d.id)}
                        aria-label={`Approve ${d.label ?? d.id}`}
                      >
                        Approve
                      </button>
                    )}
                    {!d.revoked_at &&
                      !d.pending_approval && (
                        <button
                          type="button"
                          className="btn-danger"
                          disabled={busy}
                          onClick={() => void revoke(d.id)}
                          aria-label={`Revoke ${d.label ?? d.id}`}
                        >
                          Revoke
                        </button>
                      )}
                    {d.revoked_at &&
                      d.identity &&
                      (canManage || d.identity === thisBrowser) && (
                        <button
                          type="button"
                          className="btn-mini"
                          disabled={busy}
                          onClick={() => void reregister(d.id)}
                          aria-label={`Re-register ${d.label ?? d.id}`}
                        >
                          Re-register
                        </button>
                      )}
                    {d.identity === thisBrowser && (
                      <span className="device-me" title="This browser">
                        you
                      </span>
                    )}
                  </td>
                </tr>
              ))}
            </DataTable>
            <Pager
              canPrev={devicesQ.canPrev}
              canNext={devicesQ.canNext}
              onPrev={devicesQ.prev}
              onNext={devicesQ.next}
              range={devicesQ.rangeText}
              pageSize={devicesQ.pageSize}
              onPageSize={devicesQ.setPageSize}
            />
          </>
        )}
      </Panel>
    </section>
  );
}
