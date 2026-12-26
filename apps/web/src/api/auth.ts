/**
 * Typed auth calls against the generated client. The generated `paths` type
 * means a renamed or restructured endpoint fails here at compile time.
 */
import type { components } from "@markbook/api-client";

import { api, deviceIdentity, deviceToken, saveDeviceToken, tokens } from "./client";

export type Profile = components["schemas"]["UserProfileResponse"];
export type EffectivePermission = components["schemas"]["EffectivePermission"];

export interface LoginResult {
  ok: boolean;
  /** Set when login failed; the RFC 7807 `detail` from the API. */
  detail?: string;
}

/** The device credential presented at login: identity + minted token. */
export interface LoginCredential {
  identity: string;
  token: string | null;
}

/**
 * Resolve the device credential this client presents: the Tauri desktop asks
 * the shell for its machine-bound ID first; the browser uses its own random
 * identity. The server-issued token is included when we already hold one.
 */
export async function deviceCredential(): Promise<LoginCredential> {
  return { identity: await deviceIdentity(), token: deviceToken() };
}

/** The login request body, wired from the resolved credential. */
function loginBody(
  email: string,
  password: string,
  credential: LoginCredential,
): components["schemas"]["LoginRequest"] {
  return {
    email,
    password,
    device_id: credential.identity,
    ...(credential.token ? { device_token: credential.token } : {}),
  };
}

/** A rejected login, surfaced as the API's problem `detail`. */
function loginFailure(error: unknown): LoginResult {
  return {
    ok: false,
    detail: (error as { detail?: string } | null)?.detail ?? "Login failed",
  };
}

/**
 * Apply a successful login: keep the session tokens, and persist the device
 * token when the API minted one (first login under a fresh school, or the
 * first login after an administrator approves the device).
 */
function applyLoginSuccess(data: components["schemas"]["LoginResponse"]): void {
  tokens.access = data.access_token;
  tokens.refresh = data.refresh_token;
  if (data.device_token) saveDeviceToken(data.device_token);
}

export async function login(email: string, password: string): Promise<LoginResult> {
  const { data, error } = await api.POST("/api/v1/auth/login", {
    body: loginBody(email, password, await deviceCredential()),
  });
  if (error || !data) return loginFailure(error);
  applyLoginSuccess(data);
  return { ok: true };
}

export async function logout(): Promise<void> {
  try {
    await api.POST("/api/v1/auth/logout", {});
  } catch {
    // best-effort — clearing local state is the part that matters
  }
  tokens.clear();
}

export async function fetchProfile(): Promise<Profile | null> {
  const { data } = await api.GET("/api/v1/auth/users/me", {});
  return data ?? null;
}

export interface ReauthResult {
  ok: boolean;
  /** "MFA_REQUIRED" when the account needs an authenticator code. */
  code?: string;
  detail?: string;
}

/**
 * Step-up credential check (spec §7.1). On success the NEW access token
 * (same session, carrying the reauth_at claim) replaces the current one —
 * the follow-up sensitive call goes out with it via authedFetch.
 *
 * Call it without a code first: a 401 MFA_REQUIRED tells you the account
 * has TOTP enrolled, and the dialog reveals the code field. No profile
 * round-trip needed to learn that.
 */
export async function reauth(password: string, totpCode?: string): Promise<ReauthResult> {
  const { data, error } = await api.POST("/api/v1/auth/reauth", {
    body: totpCode ? { password, totp_code: totpCode } : { password },
  });
  if (error || !data) {
    const problem = error as { code?: string; detail?: string } | null;
    return {
      ok: false,
      code: problem?.code,
      detail: problem?.detail ?? "Re-authentication failed",
    };
  }
  tokens.access = data.access_token;
  return { ok: true };
}
