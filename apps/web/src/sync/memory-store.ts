/**
 * In-memory LocalStore — the vitest adapter and the web preview's store.
 * Same contract the Tauri SQLCipher adapter will implement; the engine's
 * tests run identically against either.
 */
import type { CachedAssessment, SyncOp } from "./types";
import { opCellKey } from "./types";
import type { LocalStore } from "./store";

export class MemoryStore implements LocalStore {
  private deviceId: string | null = null;
  private assessments: CachedAssessment[] = [];
  private ops = new Map<string, SyncOp>(); // idempotency_key → op
  private meta = new Map<string, string>();

  async saveBootstrap(deviceId: string | null, assessments: CachedAssessment[]): Promise<void> {
    this.deviceId = deviceId ?? this.deviceId;
    // fresh bootstrap replaces the cache wholesale — the server's scope is
    // the truth, stale cached assessments drop (§11.5 reconciliation)
    this.assessments = assessments;
  }

  async getAssessments(): Promise<CachedAssessment[]> {
    return this.assessments;
  }

  async queueOp(op: SyncOp): Promise<void> {
    // §11.2: ops for the same cell collapse to the latest one
    const key = opCellKey(op);
    for (const [id, pending] of this.ops) {
      if (opCellKey(pending) === key) this.ops.delete(id);
    }
    this.ops.set(op.idempotency_key, op);
  }

  async pendingOps(): Promise<SyncOp[]> {
    return [...this.ops.values()];
  }

  async removeOps(idempotencyKeys: string[]): Promise<void> {
    for (const k of idempotencyKeys) this.ops.delete(k);
  }

  async getMeta(key: string): Promise<string | null> {
    return this.meta.get(key) ?? null;
  }

  async setMeta(key: string, value: string): Promise<void> {
    this.meta.set(key, value);
  }

  async wipe(): Promise<void> {
    this.deviceId = null;
    this.assessments = [];
    this.ops.clear();
    this.meta.clear();
  }

  async getDeviceId(): Promise<string | null> {
    return this.deviceId;
  }

  // test affordances — not part of the interface
  hasOp(idempotencyKey: string): boolean {
    return this.ops.has(idempotencyKey);
  }

  metaSize(): number {
    return this.meta.size;
  }
}
