/**
 * The desktop/web platform seam (Phase 7).
 *
 * The Tauri window loads this same web bundle; the desktop-specific behavior
 * (the offline local store, the sync engine) arms itself only when running
 * inside Tauri. Detection: Tauri 2 injects __TAURI_INTERNALS__ before any
 * script runs.
 */

export function isTauri(): boolean {
  return typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
}

/**
 * Online-offline state. navigator.onLine is the honest browser signal; the
 * engine's last sync outcome refines it (a failed sync means "effectively
 * offline" for the online-only gates even if the OS radio says otherwise).
 * The shell listens and gates the online-only actions (submit/review/
 * approve/lock/publish/correct/reports) on it — §11: offline is limited to
 * entering CA scores.
 */
export function isOnline(): boolean {
  return typeof navigator === "undefined" ? true : navigator.onLine;
}
