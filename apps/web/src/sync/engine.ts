/**
 * The offline sync engine (Phase 7, spec §11).
 *
 * Storage-agnostic (LocalStore) and network-agnostic (SyncApi): tests inject
 * fakes for both; the Tauri shell injects the real ones. The protocol is the
 * substance:
 *
 *   bootstrap()  — pull the scope once, cache wholesale (the stale cache
 *                  drops — the server's assignment set IS the truth, so
 *                  reconciliation is free)
 *   queueEdit()  — every score edit becomes an §11.2 op; same-cell edits
 *                  collapse to the latest before any push
 *   syncNow()    — push pending ops → settle per-op outcomes (applied,
 *                  duplicate, conflict, rejected) → pull changes since the
 *                  cursor → update the cache → advance the cursor
 *   resolveConflict() — §11.4: the user picks a side; "mine" re-queues the
 *                  op rebased on the server's version, "server" drops mine
 *
 * Wipe rules (§11.1 step 4): DEVICE_REVOKED on any push outcome, a 403 on
 * pull, or an explicit wipe() call empties the store — cache, queue, meta,
 * device identity. The device's data outlives nothing.
 */
import type { CachedAssessment, OpOutcome, ScoreEdit, SyncOp, SyncReport } from "./types";
import { opCellKey } from "./types";
import type { LocalStore } from "./store";

export interface PullScore {
  assessment_id: string;
  subject_enrolment_id: string;
  component_key: string;
  status: string;
  value: string | null;
  version: number;
  updated_at: string;
}

export interface SyncApi {
  /** POST /sync/push — the outcomes are the server's settled results. */
  push(deviceId: string | null, ops: SyncOp[]): Promise<OpOutcome[]>;
  /** GET /sync/bootstrap — the scope-filtered cache payload. */
  bootstrap(deviceId: string | null): Promise<CachedAssessment[]>;
  /** GET /sync/pull — changed rows since the cursor. */
  pull(
    deviceId: string | null,
    since: string,
  ): Promise<{ cursor: string; scores: PullScore[] }>;
}

const CURSOR_KEY = "pull_cursor";
const LAST_SYNC_KEY = "last_sync_at";

export class SyncEngine {
  constructor(
    private store: LocalStore,
    private api: SyncApi,
  ) {}

  async bootstrap(): Promise<void> {
    const deviceId = await this.store.getDeviceId();
    const assessments = await this.api.bootstrap(deviceId);
    // wholesale replace: the server's scope is the truth — assessments no
    // longer assigned drop here (§11.5's revoked-scope rule, by reconciliation)
    await this.store.saveBootstrap(deviceId, assessments);
  }

  /** The cached scope, for the offline sheet's read path (§11.1 step 2). */
  async cachedAssessments(): Promise<CachedAssessment[]> {
    return this.store.getAssessments();
  }

  /** Mint the §11.2 op for one score edit and queue it (collapse applies). */
  async queueEdit(edit: ScoreEdit): Promise<SyncOp> {
    const op: SyncOp = {
      idempotency_key: crypto.randomUUID(),
      op_type: "score.upsert",
      assessment_id: edit.assessmentId,
      subject_enrolment_id: edit.subjectEnrolmentId,
      component_key: edit.componentKey,
      status: edit.status,
      value: edit.value,
      base_version: edit.baseVersion,
      client_time: new Date().toISOString(),
    };
    await this.store.queueOp(op);
    return op;
  }

  async syncNow(): Promise<SyncReport> {
    const report: SyncReport = {
      pushed: 0,
      applied: 0,
      duplicates: 0,
      conflicts: [],
      rejected: [],
      pulled: 0,
      wiped: false,
    };

    const deviceId = await this.store.getDeviceId();
    const pending = await this.store.pendingOps();
    if (pending.length > 0) {
      report.pushed = pending.length;
      let outcomes: OpOutcome[];
      try {
        outcomes = await this.api.push(deviceId, pending);
      } catch (err) {
        return this._failReport(report, err);
      }
      const settled: string[] = [];
      for (const outcome of outcomes) {
        if ((outcome.detail ?? "").includes("DEVICE_REVOKED")) {
          await this.store.wipe(); // §11.1 step 4 — the device is dead
          report.wiped = true;
          return report;
        }
        if (outcome.status === "applied" || outcome.status === "duplicate") {
          if (outcome.status === "duplicate") report.duplicates += 1;
          else report.applied += 1;
          settled.push(outcome.idempotency_key);
        } else if (outcome.status === "conflict") {
          report.conflicts.push(outcome); // stays queued — §11.4's choice
        } else {
          // rejected: the op can never apply — drop it, surface the why; the
          // user re-edits (a NEW op) after fixing whatever failed
          report.rejected.push({
            op: pending.find((o) => o.idempotency_key === outcome.idempotency_key)!,
            detail: outcome.detail,
          });
          settled.push(outcome.idempotency_key);
        }
      }
      if (settled.length) await this.store.removeOps(settled);
    }

    // pull: changed rows since the cursor, into the cache
    const since = (await this.store.getMeta(CURSOR_KEY)) ?? "";
    try {
      const { cursor, scores } = await this.api.pull(deviceId, since);
      await this._applyPulled(scores);
      await this.store.setMeta(CURSOR_KEY, cursor);
      report.pulled = scores.length;
    } catch (err) {
      // a 403 here is the revoked device's first contact — wipe (§11.1)
      if ((err as { status?: number })?.status === 403) {
        await this.store.wipe();
        report.wiped = true;
      }
      return report;
    }
    await this.store.setMeta(LAST_SYNC_KEY, new Date().toISOString());
    return report;
  }

  /** §11.4: the user picked a side. "mine" re-queues the op rebased on the
   * server's current version (with a resolution note); "server" drops mine —
   * the pull restores the server's value. Auto-merge never happens here. */
  async resolveConflict(outcome: OpOutcome, choice: "mine" | "server"): Promise<void> {
    const pending = await this.store.pendingOps();
    const mine = pending.find((o) => o.idempotency_key === outcome.idempotency_key);
    if (!mine) return;
    await this.store.removeOps([outcome.idempotency_key]);
    if (choice === "mine" && outcome.server_version !== null) {
      await this.store.queueOp({
        ...mine,
        idempotency_key: crypto.randomUUID(),
        base_version: outcome.server_version, // rebase on the server's truth
        reason: `conflict resolution: kept device value over server v${outcome.server_version}`,
        client_time: new Date().toISOString(),
      });
    }
    // "server": the next pull (or syncNow's pull step) restores the server value
  }

  private async _applyPulled(scores: PullScore[]): Promise<void> {
    if (scores.length === 0) return;
    const assessments = await this.store.getAssessments();
    for (const score of scores) {
      const ass = assessments.find((a) => a.assessment_id === score.assessment_id);
      if (!ass) continue; // outside the cached scope
      const row = ass.rows.find((r) => r.subject_enrolment_id === score.subject_enrolment_id);
      if (!row) continue;
      row.scores[score.component_key] = {
        component_key: score.component_key,
        status: score.status,
        value: score.value,
        version: score.version,
      };
    }
    await this.store.saveBootstrap(await this.store.getDeviceId(), assessments);
  }

  private async _failReport(report: SyncReport, err: unknown): Promise<SyncReport> {
    const status = (err as { status?: number })?.status;
    if (status === 403) {
      await this.store.wipe(); // revoked on contact (§11.1 step 4)
      report.wiped = true;
    }
    return report;
  }
}
