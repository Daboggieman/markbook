/**
 * Role administration (round-1 U1): the school's roles with their permission
 * grants. The Users screen already grants/revokes whole roles per user; this
 * page is where the roles themselves come from — the four migration-seeded
 * presets (Administrator, Teacher, Registrar, Examiner) plus whatever custom
 * roles the Super Admin builds here.
 *
 * Actions:
 * - list roles                    roles.view
 * - permission catalogue viewer   permissions.view   (shared global catalogue)
 * - create / rename / attach      roles.manage
 * - detach a permission           roles.manage
 * - delete a (non-preset) role    roles.delete
 *
 * Super-admin and preset roles cannot be deleted (API refuses 422; the UI
 * disables the button so the reason is visible before the round trip). A
 * custom role's grants can be scoped school-wide (default), to assigned
 * records, or to the actor's own records — the fine-grained scope picker of
 * round-1 U1.
 */
import type { components } from "@markbook/api-client";
import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
  type ReactNode,
} from "react";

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
import { unwrap, useApiQuery } from "../hooks/useApiQuery";

type RoleWithPermissions = components["schemas"]["RoleWithPermissions"];
type PermissionResponse = components["schemas"]["PermissionResponse"];

/**
 * The three grant scopes Phase 6 supports. `school` = every record in the
 * school; `assigned` = only records a role was assigned to; `own` = only the
 * actor's own records. The UI defaults to `school` and lets the manager narrow
 * a custom role (the round-1 fine-tuning ask).
 */
const SCOPES = ["school", "assigned", "own"] as const;
const scopeLabel: Record<(typeof SCOPES)[number], string> = {
  school: "School-wide",
  assigned: "Assigned records",
  own: "Own records",
};
const permScopeLabel = (s: string): string =>
  scopeLabel[s as keyof typeof scopeLabel] ?? s;

function ScopeSelect({
  value,
  onChange,
  name,
  defaultValue = "school",
}: {
  /** Controlled mode (per-permission add). */
  value?: string;
  onChange?: (v: string) => void;
  /** Uncontrolled mode (batch create) — read back via FormData. */
  name?: string;
  defaultValue?: string;
}) {
  const controlled = name === undefined;
  return (
    <label className="field">
      <span>Scope</span>
      {controlled ? (
        <select value={value} onChange={(e) => onChange?.(e.target.value)}>
          {SCOPES.map((s) => (
            <option key={s} value={s}>
              {s} — {scopeLabel[s]}
            </option>
          ))}
        </select>
      ) : (
        <select name={name} defaultValue={defaultValue}>
          {SCOPES.map((s) => (
            <option key={s} value={s}>
              {s} — {scopeLabel[s]}
            </option>
          ))}
        </select>
      )}
    </label>
  );
}

/** One inline form with its own busy/error state (matches the other pages). */
function InlineForm({
  onSubmit,
  submitLabel,
  children,
  className = "inline-form",
}: {
  onSubmit: (form: FormData) => Promise<void>;
  submitLabel: string;
  children: ReactNode;
  className?: string;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  return (
    <form
      className={className}
      onSubmit={async (e: FormEvent<HTMLFormElement>) => {
        e.preventDefault();
        setBusy(true);
        setError(null);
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

/** Add-one-permission picker for a single role. */
function AddPermissionForm({
  roleId,
  catalogue,
  heldCodes,
  onDone,
}: {
  roleId: string;
  catalogue: PermissionResponse[];
  heldCodes: string[];
  onDone: () => void;
}) {
  const available = catalogue.filter((p) => !heldCodes.includes(p.code));
  const [code, setCode] = useState("");
  const [scope, setScope] = useState("school");
  return (
    <InlineForm
      submitLabel="Add"
      className="inline-form slim"
      onSubmit={async () => {
        if (!code) return;
        await api.POST("/api/v1/roles/{role_id}/permissions", {
          params: {
            header: { "Idempotency-Key": newIdempotencyKey() },
            path: { role_id: roleId },
          },
          body: { permission_codes: [code], scope_type: scope },
        });
        onDone();
      }}
    >
      <label className="field">
        <span>Permission</span>
        <select value={code} onChange={(e) => setCode(e.target.value)}>
          {available.map((p) => (
            <option key={p.code} value={p.code}>
              {p.code}
            </option>
          ))}
        </select>
      </label>
      <ScopeSelect value={scope} onChange={setScope} />
    </InlineForm>
  );
}

/** C1 (owner brief 2026-12-27): the batch permission picker is a TRUE overlay
 * dropdown — it floats over the page (positioned vs the toggle button), never
 * pushes content down. Clicking outside, or Esc, closes it. The checkboxes and
 * Scope select live INSIDE the role form so FormData still collects them. */
function AddRoleForm({
  catalogue,
  onDone,
}: {
  catalogue: PermissionResponse[];
  onDone: () => void;
}) {
  const [picking, setPicking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const formRef = useRef<HTMLFormElement>(null);

  useEffect(() => {
    if (!picking) return;
    const onDoc = (e: MouseEvent | KeyboardEvent) => {
      if (e instanceof KeyboardEvent) {
        if (e.key === "Escape") setPicking(false);
        return;
      }
      // Stay open for any input INSIDE this form (including the submit
      // button) so FormData still sees the checkboxes when the form submits.
      if (formRef.current?.contains(e.target as Node)) return;
      setPicking(false);
    };
    document.addEventListener("mousedown", onDoc);
    document.addEventListener("keydown", onDoc);
    return () => {
      document.removeEventListener("mousedown", onDoc);
      document.removeEventListener("keydown", onDoc);
    };
  }, [picking]);

  return (
    <form
      ref={formRef}
      className="inline-form"
      onSubmit={async (e: FormEvent<HTMLFormElement>) => {
        e.preventDefault();
        setBusy(true);
        setError(null);
        const form = e.currentTarget;
        try {
          const f = new FormData(form);
          const name = String(f.get("name") || "").trim();
          if (!name) {
            setError("Role name is required.");
            return;
          }
          const description = String(f.get("description") || "").trim() || null;
          const scope = String(f.get("scope") || "school");
          const picked = catalogue
            .filter((p) => f.get(`perm_${p.code}`) === "on")
            .map((p) => [p.code, scope] as [string, string]);
          await api.POST("/api/v1/roles", {
            params: { header: { "Idempotency-Key": newIdempotencyKey() } },
            body: { name, description, permission_ids: picked },
          });
          form.reset();
          onDone();
        } catch (err) {
          setError(problemMessage(err));
        } finally {
          setBusy(false);
        }
      }}
    >
      <Field label="Name">
        <input name="name" required minLength={2} />
      </Field>
      <Field label="Description">
        <input name="description" />
      </Field>
      <div className="overlay-wrap">
        <button type="button" aria-expanded={picking} onClick={() => setPicking(!picking)}>
          Pick permissions
        </button>
        {picking && (
          <div className="overlay-menu" role="menu">
            <p className="dim">Permissions for this role (pick any).</p>
            <div className="check-grid">
              {catalogue.map((p) => (
                <label key={p.code} className="check">
                  <input type="checkbox" name={`perm_${p.code}`} />
                  <span>{p.code}</span>
                </label>
              ))}
            </div>
            <div className="scope-row">
              <ScopeSelect name="scope" defaultValue="school" />
              <p className="dim">Applied to every permission checked above.</p>
            </div>
          </div>
        )}
      </div>
      <button type="submit" disabled={busy}>
        Add role
      </button>
      {error && <ErrorBanner message={error} />}
    </form>
  );
}

export function RolesPage() {
  const { profile } = useAuth();
  const canView = hasPermission(profile, "roles.view");
  const canCatalogue = hasPermission(profile, "permissions.view");
  const canManage = hasPermission(profile, "roles.manage");
  const canDelete = hasPermission(profile, "roles.delete");

  const [error, setError] = useState<string | null>(null);
  const [rowError, setRowError] = useState<string | null>(null);
  const [reloadTick, setReloadTick] = useState(0);
  const reload = () => setReloadTick((t) => t + 1);
  const [addingFor, setAddingFor] = useState<string | null>(null);
  const [editingFor, setEditingFor] = useState<string | null>(null);

  const rolesQ = useApiQuery(
    () => unwrap(api.GET("/api/v1/roles", {})),
    [reloadTick],
  );
  const catalogueQ = useApiQuery(
    () => (canCatalogue ? unwrap(api.GET("/api/v1/permissions", {})) : Promise.resolve([] as PermissionResponse[])),
    [canCatalogue],
  );
  const catalogue = useMemo(
    () => catalogueQ.data ?? [],
    [catalogueQ.data],
  );

  if (!canView) {
    return (
      <ErrorBanner message="You don’t have permission to view roles. Ask the school’s Super Admin." />
    );
  }

  return (
    <div className="page-columns">
      <section>
        <Panel
          title="Roles"
          actions={
            canManage && <AddRoleForm catalogue={catalogue} onDone={reload} />
          }
        >
          {rolesQ.loading && <Loading />}
          {rolesQ.error && <ErrorBanner message={rolesQ.error} />}
          {error && <ErrorBanner message={error} />}
          {rowError && <ErrorBanner message={rowError} />}
          {(rolesQ.data?.length ?? 0) === 0 && !rolesQ.loading && (
            <Empty label="No roles yet." />
          )}
          {rolesQ.data && rolesQ.data.length > 0 && (
            <div className="role-grid">
              {rolesQ.data.map((r) => (
                <div
                  key={r.id}
                  className={`role-card${r.is_preset ? " preset" : ""}`}
                >
                  <div className="role-card-head">
                    <strong>{r.name}</strong>
                    <span className="badges">
                      {r.is_preset && <span className="tag">Preset</span>}
                      {r.is_super_admin && (
                        <span className="tag super-admin">Super admin</span>
                      )}
                    </span>
                  </div>
                  {r.description && <p className="dim">{r.description}</p>}
                  {r.permissions.length === 0 ? (
                    <Empty label="No permissions." />
                  ) : (
                    <ul className="perm-list">
                      {r.permissions.map((p) => (
                        <li key={p.code}>
                          <span className="perm-code">{p.code}</span>
                          <span className="perm-scope" title={permScopeLabel(p.scope_type)}>
                            {p.scope_type}
                          </span>
                          {canManage && p.code !== "roles.manage" && (
                            <button
                              type="button"
                              className="btn-mini"
                              aria-label={`Remove ${p.code} from ${r.name}`}
                              onClick={async () => {
                                setRowError(null);
                                try {
                                  await api.DELETE(
                                    "/api/v1/roles/{role_id}/permissions/{permission_code}",
                                    {
                                      params: { path: { role_id: r.id, permission_code: p.code } },
                                    },
                                  );
                                  reload();
                                } catch (err) {
                                  setRowError(problemMessage(err));
                                }
                              }}
                            >
                              ×
                            </button>
                          )}
                        </li>
                      ))}
                    </ul>
                  )}
                  <div className="role-card-actions">
                    {canManage &&
                      addingFor === r.id && (
                        <AddPermissionForm
                          roleId={r.id}
                          catalogue={catalogue}
                          heldCodes={r.permissions.map((p) => p.code)}
                          onDone={() => {
                            setAddingFor(null);
                            reload();
                          }}
                        />
                      )}
                    {canManage && (
                      <button type="button" onClick={() => setAddingFor(addingFor === r.id ? null : r.id)}>
                        {addingFor === r.id ? "Done adding" : "+ Permission"}
                      </button>
                    )}
                    {canManage &&
                      editingFor === r.id && (
                        <InlineForm
                          submitLabel="Save name"
                          className="inline-form slim"
                          onSubmit={async (f) => {
                            setRowError(null);
                            const name = String(f.get("name") || "").trim();
                            if (!name) return;
                            await api.PATCH("/api/v1/roles/{role_id}", {
                              params: { path: { role_id: r.id } },
                              body: { name },
                            });
                            setEditingFor(null);
                            reload();
                          }}
                        >
                          <input name="name" key={r.id} defaultValue={r.name} />
                        </InlineForm>
                      )}
                    {canManage && (
                      <button type="button" onClick={() => setEditingFor(editingFor === r.id ? null : r.id)}>
                        {editingFor === r.id ? "Done rename" : "Rename"}
                      </button>
                    )}
                    {canDelete && !r.is_super_admin && !r.is_preset && (
                      <button
                        type="button"
                        className="btn-danger"
                        onClick={async () => {
                          if (!window.confirm(`Delete role "${r.name}"? Users holding it lose these permissions.`)) return;
                          setRowError(null);
                          try {
                            await api.DELETE("/api/v1/roles/{role_id}", {
                              params: { path: { role_id: r.id } },
                            });
                            reload();
                          } catch (err) {
                            setRowError(problemMessage(err));
                          }
                        }}
                      >
                        Delete
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
        </Panel>
      </section>

      {canCatalogue && (
        <section>
          <Panel title="Permission catalogue">
            <p className="dim">
              The global list of capabilities these roles grant. Presets already
              bundle most of these; custom roles pick from here.
            </p>
            {catalogueQ.loading && <Loading />}
            {catalogue.length === 0 && !catalogueQ.loading && (
              <Empty label="No permissions." />
            )}
            {catalogue.length > 0 && (
              <DataTable headers={["Code", "Description"]}>
                {catalogue.map((p) => (
                  <tr key={p.code}>
                    <td className="perm-code">{p.code}</td>
                    <td>{p.description ?? ""}</td>
                  </tr>
                ))}
              </DataTable>
            )}
          </Panel>
        </section>
      )}
    </div>
  );
}
