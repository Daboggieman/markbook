/**
 * The SQLite-backed LocalStore (Phase 7, spec §11.1 step 3) — the adapter
 * the Tauri desktop shell runs, over @tauri-apps/plugin-sql.
 *
 * Tables (spec §11.1): cache_assessments (the bootstrap scope as one JSON
 * row per assessment), pending_ops (the §11.2 queue; same-cell collapse),
 * meta (the pull cursor, device id, last sync).
 *
 * Encryption at rest: recorded in ADR 006 — the plugin's SQLite build is
 * not SQLCipher; the interim posture is the OS's full-disk encryption plus
 * the minimal cache scope (§13.1's threat-model row stays flagged for the
 * Phase 8 hardening review, where SQLCipher or stronghold lands).
 *
 * All statements are parameterised; the ids are the keys, never user input
 * interpolated.
 */
import Database from "@tauri-apps/plugin-sql";

import type { CachedAssessment, SyncOp } from "./types";
import { opCellKey } from "./types";
import type { LocalStore } from "./store";

const SCHEMA = `
CREATE TABLE IF NOT EXISTS cache_assessments (
  assessment_id TEXT PRIMARY KEY,
  payload       TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pending_ops (
  idempotency_key TEXT PRIMARY KEY,
  cell_key        TEXT NOT NULL,
  payload         TEXT NOT NULL,
  queued_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_pending_ops_cell ON pending_ops (cell_key);
CREATE TABLE IF NOT EXISTS meta (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
`;

export class SqliteStore implements LocalStore {
  private constructor(private db: Database) {}

  /** Open (creating the schema on first boot). The caller arms the engine
   * with the ready store — the async open can't sit in a constructor. */
  static async open(deviceDbPath = "sqlite:markbook.db"): Promise<SqliteStore> {
    const db = await Database.load(deviceDbPath);
    await db.execute(SCHEMA);
    return new SqliteStore(db);
  }

  async saveBootstrap(deviceId: string | null, assessments: CachedAssessment[]): Promise<void> {
    // wholesale replace (the same contract as MemoryStore): the server's
    // scope is the truth
    await this.db.execute("DELETE FROM cache_assessments");
    for (const a of assessments) {
      await this.db.execute(
        "INSERT INTO cache_assessments (assessment_id, payload) VALUES ($1, $2)",
        [a.assessment_id, JSON.stringify(a)],
      );
    }
    if (deviceId) await this.setMeta("device_id", deviceId);
  }

  async getAssessments(): Promise<CachedAssessment[]> {
    const rows = await this.db.select<{ payload: string }[]>(
      "SELECT payload FROM cache_assessments",
    );
    return rows.map((r) => JSON.parse(r.payload) as CachedAssessment);
  }

  async queueOp(op: SyncOp): Promise<void> {
    // §11.2 collapse: an existing op for the same cell is replaced
    await this.db.execute("DELETE FROM pending_ops WHERE cell_key = $1", [
      opCellKey(op),
    ]);
    await this.db.execute(
      "INSERT INTO pending_ops (idempotency_key, cell_key, payload, queued_at) VALUES ($1, $2, $3, $4)",
      [op.idempotency_key, opCellKey(op), JSON.stringify(op), new Date().toISOString()],
    );
  }

  async pendingOps(): Promise<SyncOp[]> {
    const rows = await this.db.select<{ payload: string }[]>(
      "SELECT payload FROM pending_ops ORDER BY queued_at, idempotency_key",
    );
    return rows.map((r) => JSON.parse(r.payload) as SyncOp);
  }

  async removeOps(idempotencyKeys: string[]): Promise<void> {
    for (const key of idempotencyKeys) {
      await this.db.execute("DELETE FROM pending_ops WHERE idempotency_key = $1", [key]);
    }
  }

  async getMeta(key: string): Promise<string | null> {
    const rows = await this.db.select<{ value: string }[]>(
      "SELECT value FROM meta WHERE key = $1",
      [key],
    );
    return rows[0]?.value ?? null;
  }

  async setMeta(key: string, value: string): Promise<void> {
    await this.db.execute(
      "INSERT INTO meta (key, value) VALUES ($1, $2) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
      [key, value],
    );
  }

  async wipe(): Promise<void> {
    // §11.1 step 4: cache, queue, meta — the device's data outlives nothing
    await this.db.execute("DELETE FROM cache_assessments");
    await this.db.execute("DELETE FROM pending_ops");
    await this.db.execute("DELETE FROM meta");
  }

  async getDeviceId(): Promise<string | null> {
    return this.getMeta("device_id");
  }
}
