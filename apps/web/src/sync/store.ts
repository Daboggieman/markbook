/**
 * The storage seam the sync engine runs against (Phase 7, spec §11.1).
 *
 * Implementations: memory-store.ts (tests + the story-less web preview) and
 * the Tauri shell's SQLCipher adapter (later in this phase). The engine only
 * ever talks to this interface — the wipe semantics (§11.1 step 4: logout,
 * DEVICE_REVOKED, repeated auth failure) all funnel through `wipe()`.
 */
import type { CachedAssessment, SyncOp } from "./types";

export interface LocalStore {
  /** Replace the cached scope (§11.1 step 2's cache_* tables). */
  saveBootstrap(deviceId: string | null, assessments: CachedAssessment[]): Promise<void>;

  /** The cached scope, for rendering the offline sheet. */
  getAssessments(): Promise<CachedAssessment[]>;

  /** Queue an op; an existing pending op for the SAME CELL collapses —
   * the latest edit wins (§11.2). */
  queueOp(op: SyncOp): Promise<void>;

  /** The pending (uncollapsed) ops, oldest first — the push order. */
  pendingOps(): Promise<SyncOp[]>;

  /** Drop settled ops from the queue (their results are durable server-side). */
  removeOps(idempotencyKeys: string[]): Promise<void>;

  /** meta: the pull cursor, the device id, the last-sync time. */
  getMeta(key: string): Promise<string | null>;
  setMeta(key: string, value: string): Promise<void>;

  /** §11.1 step 4: EVERYTHING goes — cache, queue, meta, device identity. */
  wipe(): Promise<void>;

  /** The device this store is bound to, if any. */
  getDeviceId(): Promise<string | null>;
}
