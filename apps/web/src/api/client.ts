/**
 * The single HTTP seam for the whole app.
 *
 * - The access token lives in MEMORY only (never localStorage — an XSS
 *   there must not be able to read a long-lived credential; spec §13.1).
 * - The refresh token is persisted: the API hands it back in the login
 *   response body (identity contract, Phase 1), so the SPA has nowhere
 *   else to keep it. Revisit if the backend grows a refresh cookie.
 * - A 401 triggers ONE single-flight refresh, then replays the original
 *   request. Concurrent 401s share the same refresh promise, so N parallel
 *   failures never mint N refresh calls (rotation would revoke the family).
 */
import { createClient, type paths } from "@markbook/api-client";

export const API_BASE_URL: string =
  (import.meta.env?.VITE_API_BASE_URL as string | undefined) ?? "http://localhost:8001";

const REFRESH_KEY = "markbook.refresh";
/**
 * The browser's stable device identity for login gating (round-1 D1 + follow-up).
 * Two pieces back the "device" on the web:
 *  - DEVICE_KEY: the per-browser identity, a lookup + display key for Devices;
 *  - DEVICE_TOKEN_KEY: the server-issued secret token minted at first login.
 * A registered device must present BOTH. The token is stored as its raw form
 * here; the API keeps only its SHA-256. Forgetting it (cleared storage) sends
 * the device back to "not approved" until an administrator re-approves it.
 */
const DEVICE_KEY = "markbook.deviceId";
const DEVICE_TOKEN_KEY = "markbook.deviceToken";

const store = {
  get(key: string): string | null {
    try {
      return localStorage.getItem(key);
    } catch {
      return null; // private window / storage disabled — auth still works in-memory
    }
  },
  set(key: string, value: string | null): void {
    try {
      if (value === null) localStorage.removeItem(key);
      else localStorage.setItem(key, value);
    } catch {
      // as above — degrade, never crash
    }
  },
};

/** The access token lives in a module variable — genuinely in memory. */
let accessToken: string | null = null;

/** Session tokens. Access stays in memory; only the refresh token persists. */
export const tokens = {
  get access(): string | null {
    return accessToken;
  },
  set access(v: string | null) {
    accessToken = v;
  },
  get refresh(): string | null {
    return store.get(REFRESH_KEY);
  },
  set refresh(v: string | null) {
    store.set(REFRESH_KEY, v);
  },
  clear(): void {
    accessToken = null;
    store.set(REFRESH_KEY, null);
  },
};

/**
 * The stable identity this browser presents at login (round-1 D1). Generated
 * once and persisted, so the same browser is recognised across page loads.
 * The API registers the school's first-ever device on first login and rejects
 * unregistered browsers until an administrator approves them in Devices.
 */
export function deviceId(): string {
  let id = store.get(DEVICE_KEY);
  if (!id) {
    id = newIdempotencyKey();
    store.set(DEVICE_KEY, id);
  }
  return id;
}

/**
 * The server-issued device token for this browser, or null if it has not been
 * minted yet (first login / post-approval). Presented alongside `deviceId` at
 * every login. The API mints (and returns) it on the first credentialled
 * login; we persist it here once handed back.
 */
export function deviceToken(): string | null {
  return store.get(DEVICE_TOKEN_KEY);
}

export function saveDeviceToken(token: string): void {
  store.set(DEVICE_TOKEN_KEY, token);
}

export function clearDeviceToken(): void {
  store.set(DEVICE_TOKEN_KEY, null);
}

/**
 * True when this web bundle is running inside the Tauri desktop shell (which
 * wraps the same `web/dist` the browser serves — its frontendDist). The shell
 * exposes the IPC bridge on `window.__TAURI_INTERNALS__`; the browser never
 * has it, so feature-detecting keeps this bundle hermetic in both places.
 */
export function inTauri(): boolean {
  return typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
}

let machineIdPromise: Promise<string | null> | null = null;

/**
 * The machine-bound identity the desktop shell reports (get_machine_id:
 * /etc/machine-id on Linux, a persisted id elsewhere). Null outside the shell.
 */
export function tauriMachineId(): Promise<string | null> {
  if (!inTauri()) return Promise.resolve(null);
  machineIdPromise ??= (async () => {
    try {
      // Loaded only on the desktop, where @tauri-apps/api is a real dep.
      const { invoke } = await import("@tauri-apps/api/core");
      const id = await invoke<string>("get_machine_id");
      return typeof id === "string" && id.length > 0 ? id : null;
    } catch {
      return null; // IPC failure → fall back to the browser identity
    }
  })();
  return machineIdPromise;
}

/**
 * The device identity this client presents at login:
 *  - desktop (Tauri): the machine-bound ID, so installed apps are never
 *    orphaned by cleared browser data;
 *  - browser: the per-browser random identity.
 */
export async function deviceIdentity(): Promise<string> {
  return (await tauriMachineId()) ?? deviceId();
}

/** True while a refresh round-trip is in flight — callers render a spinner. */
export let refreshInFlight = false;

let refreshing: Promise<string | null> | null = null;

async function refreshInner(): Promise<string | null> {
  const rt = tokens.refresh;
  if (!rt) return null;
  const res = await fetch(`${API_BASE_URL}/api/v1/auth/refresh`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ refresh_token: rt }),
  });
  if (!res.ok) {
    tokens.refresh = null; // reuse/rotation failure — the family is dead
    return null;
  }
  const body = (await res.json()) as { access_token: string; refresh_token?: string };
  tokens.access = body.access_token;
  // Rotation: the API replaces the presented refresh token and delivers the
  // new one — persist it or the NEXT refresh reads as reuse and revokes
  // the family.
  if (body.refresh_token) tokens.refresh = body.refresh_token;
  return body.access_token;
}

/**
 * Rotate the refresh token; returns the new access token or null.
 * Single-flight across ALL callers (the boot effect and the 401
 * interceptor): React StrictMode mounts the boot effect twice in dev, and
 * two concurrent rotations on one token race the server's reuse check.
 */
export async function refreshAccessToken(): Promise<string | null> {
  refreshing ??= refreshInner().finally(() => {
    refreshing = null;
    refreshInFlight = false;
  });
  refreshInFlight = refreshing !== null;
  return refreshing;
}

/**
 * Routes that deliberately carry no Idempotency-Key. The header is the
 * create/transition contract (spec §8, option A — enforced API-wide); these
 * are the exceptions the API itself does not require, here kept clean: auth
 * round-trips, the query-shaped duplicate check, and sync push (which has
 * its own durable per-op dedupe, Phase 7).
 */
const IDEMPOTENCY_EXCLUDED = [
  "/api/v1/auth/login",
  "/api/v1/auth/logout",
  "/api/v1/auth/reauth",
  "/api/v1/auth/refresh",
  "/api/v1/auth/users/me/mfa/verify",
  "/api/v1/students/check-duplicates",
  "/api/v1/sync/push",
];

/** A unique key per logical attempt. Prefers crypto.randomUUID (secure
 * context) with a simple fallback for environments without it (old jsdom,
 * some test runners) — the server only requires a non-empty string, and the
 * value travels inside the Request, so the seam reuses it when it replays
 * the same call after a 401-refresh. */
export function newIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `idem-${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
}

const authedFetch: typeof fetch = async (input, init) => {
  // openapi-fetch hands us a fully-formed Request (init may be empty), so the
  // headers must come from the REQUEST, not from init: building them from
  // init alone drops the Request's Content-Type, FastAPI can no longer parse
  // the body, and every POST dies as a 422 with an array detail ("[object
  // Object]" in the UI). With a string input, init still carries everything.
  const headers = new Headers(input instanceof Request ? input.headers : init?.headers);
  const access = tokens.access;
  if (access && !headers.has("Authorization")) {
    headers.set("Authorization", `Bearer ${access}`);
  }
  // Idempotency-Key (spec §8, option A): every create/transition POST carries
  // one. Generated ONCE per logical attempt and reused if this same call is
  // replayed after a 401-refresh, so a retry dedupes server-side instead of
  // double-applying. Excluded routes above never get it.
  const reqUrl = String(input instanceof Request ? input.url : input);
  const method = (input instanceof Request ? input.method : init?.method ?? "GET").toUpperCase();
  if (method === "POST" && !IDEMPOTENCY_EXCLUDED.some((p) => reqUrl.includes(p))) {
    if (!headers.has("Idempotency-Key")) {
      headers.set("Idempotency-Key", newIdempotencyKey());
    }
  }
  // A fresh Request per call so a 401-retry can re-send the body: cloning
  // the ORIGINAL input per attempt — a Request's body can only be read
  // once, so building from a clone that a previous attempt already consumed
  // throws "body is disturbed" and kills the retry mid-flight.
  const build = (): Request =>
    input instanceof Request
      ? new Request(input.clone(), { headers })
      : new Request(input, { ...(init ?? {}), headers });
  let res = await fetch(build());
  if (
    res.status === 401 &&
    tokens.access &&
    // The auth endpoints' 401s are the MESSAGE (MFA_REQUIRED, reuse
    // detection, bad credentials) — rotating and retrying would only
    // consume the family and loop; surface them to the caller untouched.
    !String(input instanceof Request ? input.url : input).includes("/auth/")
  ) {
    // refreshAccessToken is single-flight — concurrent 401s share one rotation
    const fresh = await refreshAccessToken();
    if (fresh) {
      headers.set("Authorization", `Bearer ${fresh}`);
      res = await fetch(build());
    }
  }
  return res;
};

export const api = createClient<paths>({ baseUrl: API_BASE_URL, fetch: authedFetch });

