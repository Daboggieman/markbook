/**
 * The SQLCipher-backed LocalStore (Phase 8, spec §11.1 step 3, ADR 006
 * CLOSED) — the adapter the Tauri desktop shell runs, over the shell's own
 * `store_execute` / `store_select` commands (a rusqlite connection opened
 * with the bundled SQLCipher build; the database key lives beside the
 * database with 0600 permissions until the OS-keychain handoff).
 *
 * Tables (§11.1): cache_assessments (one JSON row per assessment),
 * pending_ops (the §11.2 queue; same-cell collapse), meta (the pull cursor,
 * device id, last sync). The Rust side owns the connection and the key; the
 * TS side owns the schema and the shapes.
 *
 * All statements are parameterised ($1..$n); no user input is interpolated.
 */
import { invoke } from "@tauri-apps/api/core";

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

async function exec(sql: string, params: unknown[] = []): Promise<number> {
  const r = await invoke<{ rows_affected: number }>("store_execute", { sql, params });
  return r.rows_affected;
}

async function select<T>(sql: string, params: unknown[] = []): Promise<T[]> {
  return invoke<T[]>("store_select", { sql, params });
}

export class SqliteStore implements LocalStore {
  private constructor() {}

  /** Open (creating the schema on first boot). The shell opens the
   * SQLCipher connection at setup; this call only ensures the schema. */
  static async open(): Promise<SqliteStore> {
    await exec(SCHEMA); // multiple statements in one call: rusqlite executes sequentially
    return new SqliteStore();
  }

  async saveBootstrap(deviceId: string | null, assessments: CachedAssessment[]): Promise<void> {
    // wholesale replace (the same contract as MemoryStore): the server's
    // scope is the truth
    await exec("DELETE FROM cache_assessments");
    for (const a of assessments) {
      await exec("INSERT INTO cache_assessments (assessment_id, payload) VALUES ($1, $2)", [
        a.assessment_id,
        JSON.stringify(a),
      ]);
    }
    if (deviceId) await this.setMeta("device_id", deviceId);
  }

  async getAssessments(): Promise<CachedAssessment[]> {
    const rows = await select<{ payload: string }>(
      "SELECT payload FROM cache_assessments",
    );
    return rows.map((r) => JSON.parse(r.payload) as CachedAssessment);
  }

  async queueOp(op: SyncOp): Promise<void> {
    // §11.2 collapse: an existing op for the same cell is replaced
    await exec("DELETE FROM pending_ops WHERE cell_key = $1", [opCellKey(op)]);
    await exec(
      "INSERT INTO pending_ops (idempotency_key, cell_key, payload, queued_at) VALUES ($1, $2, $3, $4)",
      [op.idempotency_key, opCellKey(op), JSON.stringify(op), new Date().toISOString()],
    );
  }

  async pendingOps(): Promise<SyncOp[]> {
    const rows = await select<{ payload: string }>(
      "SELECT payload FROM pending_ops ORDER BY queued_at, idempotency_key",
    );
    return rows.map((r) => JSON.parse(r.payload) as SyncOp);
  }

  async removeOps(idempotencyKeys: string[]): Promise<void> {
    for (const key of idempotencyKeys) {
      await exec("DELETE FROM pending_ops WHERE idempotency_key = $1", [key]);
    }
  }

  async getMeta(key: string): Promise<string | null> {
    const rows = await select<{ value: string | null }>(
      "SELECT value FROM meta WHERE key = $1",
      [key],
    );
    return rows[0]?.value ?? null;
  }

  async setMeta(key: string, value: string): Promise<void> {
    await exec(
      "INSERT INTO meta (key, value) VALUES ($1, $2) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
      [key, value],
    );
  }

  async wipe(): Promise<void> {
    // §11.1 step 4: cache, queue, meta — the device's data outlives nothing
    await exec("DELETE FROM cache_assessments");
    await exec("DELETE FROM pending_ops");
    await exec("DELETE FROM meta");
  }

  async getDeviceId(): Promise<string | null> {
    return this.getMeta("device_id");
  }
}
