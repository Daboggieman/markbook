/**
 * The sync engine's suite (Phase 7, §14 from the client side): offline
 * edits queue and collapse, push applies and settles, the duplicate replay
 * cleans the queue, conflicts surface both values and resolve per §11.4,
 * a revoked device wipes the store, and the pull advances the cursor.
 *
 * Both seams are fakes: MemoryStore (the real adapter) + a scripted SyncApi —
 * the engine's protocol is what's under test, not the transport.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";

import { SyncEngine, type SyncApi } from "./engine";
import { MemoryStore } from "./memory-store";
import type { CachedAssessment, OpOutcome, SyncOp } from "./types";

const ASSESSMENT = "00000000-0000-7000-8000-0000000000a1";
const SE_ADA = "00000000-0000-7000-8000-0000000000b1";
const SE_BAYO = "00000000-0000-7000-8000-0000000000b2";
const DEVICE = "00000000-0000-7000-8000-0000000000c1";

function cachedAssessment(): CachedAssessment {
  return {
    assessment_id: ASSESSMENT,
    class_id: "00000000-0000-7000-8000-0000000000d1",
    subject_id: "00000000-0000-7000-8000-0000000000d2",
    workflow_state: "draft",
    template_version_id: "00000000-0000-7000-8000-0000000000d3",
    template_definition: {
      components: [{ key: "CA1", label: "First CA", max_score: "10.00" }],
    },
    rows: [
      {
        subject_enrolment_id: SE_ADA,
        student_id: "00000000-0000-7000-8000-0000000000e1",
        student_name: "Ada Sync",
        admission_no: "SYN-1",
        scores: {},
      },
      {
        subject_enrolment_id: SE_BAYO,
        student_id: "00000000-0000-7000-8000-0000000000e2",
        student_name: "Bayo Sync",
        admission_no: "SYN-2",
        scores: {},
      },
    ],
  };
}

function edit(over: Partial<Parameters<SyncEngine["queueEdit"]>[0]> = {}) {
  return {
    assessmentId: ASSESSMENT,
    subjectEnrolmentId: SE_ADA,
    componentKey: "CA1",
    status: "entered" as const,
    value: "8.00",
    baseVersion: null,
    ...over,
  };
}

function appliedOutcome(op: SyncOp, version = 1): OpOutcome {
  return {
    idempotency_key: op.idempotency_key,
    status: "applied",
    new_version: version,
    server_value: null,
    server_version: null,
    detail: null,
  };
}

function makeApi(partial: Partial<SyncApi> = {}): SyncApi {
  return {
    push: vi.fn(async (_d: string | null, ops: SyncOp[]) => ops.map((op) => appliedOutcome(op))),
    bootstrap: vi.fn(async () => [cachedAssessment()]),
    pull: vi.fn(async (_d: string | null, since: string) => ({ cursor: `${since || "2026-12-02T09:00:00+00:00"}|next`, scores: [] })),
    ...partial,
  };
}

let store: MemoryStore;
let engine: SyncEngine;

beforeEach(async () => {
  store = new MemoryStore();
  await store.saveBootstrap(DEVICE, [cachedAssessment()]);
  engine = new SyncEngine(store, makeApi());
});

describe("SyncEngine", () => {
  it("bootstraps: caches the scope wholesale, drops unassigned assessments", async () => {
    const api = makeApi({
      bootstrap: vi.fn(async () => []), // the scope revoked everything
    });
    engine = new SyncEngine(store, api);
    await engine.bootstrap();
    expect(await store.getAssessments()).toEqual([]); // stale cache dropped
  });

  it("queues an edit as an op with an idempotency key", async () => {
    const op = await engine.queueEdit(edit());
    expect(op.idempotency_key).toMatch(/[0-9a-f-]{36}/);
    expect(await store.pendingOps()).toHaveLength(1);
  });

  it("collapses same-cell edits to the latest before push (§11.2)", async () => {
    const api = makeApi();
    engine = new SyncEngine(store, api);
    await engine.queueEdit(edit({ value: "5.00", baseVersion: null }));
    await engine.queueEdit(edit({ value: "8.00", baseVersion: null })); // same cell
    const pending = await store.pendingOps();
    expect(pending).toHaveLength(1);
    expect(pending[0]!.value).toBe("8.00"); // the latest wins

    // a different cell does NOT collapse
    await engine.queueEdit(edit({ subjectEnrolmentId: SE_BAYO, value: "6.00" }));
    expect(await store.pendingOps()).toHaveLength(2);
  });

  it("pushes, settles applied ops, and clears the queue", async () => {
    const push = vi.fn(async (_d: string | null, ops: SyncOp[]) => ops.map((o) => appliedOutcome(o, 3)));
    const api = makeApi({ push });
    engine = new SyncEngine(store, api);
    await engine.queueEdit(edit({ value: "8.00" }));
    await engine.queueEdit(edit({ subjectEnrolmentId: SE_BAYO, value: "6.00" }));

    const report = await engine.syncNow();
    expect(report.pushed).toBe(2);
    expect(report.applied).toBe(2);
    expect(report.duplicates).toBe(0);
    expect(await store.pendingOps()).toHaveLength(0);
    expect(push).toHaveBeenCalledWith(DEVICE, expect.anything());
    // the cursor advanced
    expect(await store.getMeta("pull_cursor")).toContain("|");
  });

  it("replays duplicates without re-queueing (retry after timeout, §14)", async () => {
    // the first push "times out" (the promise never resolves) but the server
    // applied — simulate: the api throws, THEN the retry push says duplicate
    const push = vi
      .fn<SyncApi["push"]>()
      .mockRejectedValueOnce(new Error("network timeout"))
      .mockImplementationOnce(async (_d, ops) =>
        ops.map((op) => ({ ...appliedOutcome(op, 1), status: "duplicate" as const })),
      );
    engine = new SyncEngine(store, makeApi({ push }));
    const op = await engine.queueEdit(edit());

    const first = await engine.syncNow(); // the timeout — the op stays queued
    expect(first.wiped).toBe(false);
    expect(await store.pendingOps()).toHaveLength(1);

    const second = await engine.syncNow(); // the retry — the server answers duplicate
    expect(second.duplicates).toBe(1);
    expect(await store.pendingOps()).toHaveLength(0);
    expect(await store.hasOp(op.idempotency_key)).toBe(false);
  });

  it("conflict surfaces both values; resolve MINE requeues rebased (§11.4)", async () => {
    const outcome = {
      idempotency_key: "",
      status: "conflict" as const,
      new_version: null,
      server_value: "9.00",
      server_version: 4,
      detail: "Score version conflict",
    };
    const api = makeApi({
      push: vi.fn(async (_d: string | null, ops: SyncOp[]) => ops.map((op) => ({ ...outcome, idempotency_key: op.idempotency_key }))),
    });
    engine = new SyncEngine(store, api);
    await engine.queueEdit(edit({ value: "8.00", baseVersion: 2 }));

    const report = await engine.syncNow();
    expect(report.conflicts).toHaveLength(1);
    expect(report.conflicts[0]!.server_value).toBe("9.00"); // the server side
    const [mine] = await store.pendingOps();
    expect(mine!.value).toBe("8.00"); // my side, still queued for the choice

    // keep MINE — a NEW op rebased on the server's current version
    await engine.resolveConflict(report.conflicts[0]!, "mine");
    const rebased = await store.pendingOps();
    expect(rebased).toHaveLength(1);
    expect(rebased[0]!.base_version).toBe(4); // the server's current version
    expect(rebased[0]!.idempotency_key).not.toBe(mine!.idempotency_key); // a NEW op
    expect(rebased[0]!.reason).toContain("conflict resolution");
  });

  it("conflict resolve SERVER drops my op (the pull restores the value, §11.4)", async () => {
    const outcome = {
      idempotency_key: "",
      status: "conflict" as const,
      new_version: null,
      server_value: "9.00",
      server_version: 4,
      detail: "Score version conflict",
    };
    const api = makeApi({
      push: vi.fn(async (_d: string | null, ops: SyncOp[]) => ops.map((op) => ({ ...outcome, idempotency_key: op.idempotency_key }))),
    });
    engine = new SyncEngine(store, api);
    await engine.queueEdit(edit({ value: "8.00", baseVersion: 2 }));
    const report = await engine.syncNow();

    await engine.resolveConflict(report.conflicts[0]!, "server");
    expect(await store.pendingOps()).toHaveLength(0);
  });

  it("applies pulled changes to the cache and advances the cursor", async () => {
    const api = makeApi({
      pull: vi.fn(async () => ({
        cursor: "2026-12-02T10:00:00+00:00|00000000-0000-7000-8000-0000000000f1",
        scores: [
          {
            assessment_id: ASSESSMENT,
            subject_enrolment_id: SE_ADA,
            component_key: "CA1",
            status: "entered",
            value: "7.50",
            version: 5,
            updated_at: "2026-12-02T10:00:00+00:00",
          },
        ],
      })),
    });
    engine = new SyncEngine(store, api);
    const report = await engine.syncNow();
    expect(report.pulled).toBe(1);
    const [ass] = await store.getAssessments();
    expect(ass!.rows[0]!.scores["CA1"]).toEqual({
      component_key: "CA1",
      status: "entered",
      value: "7.50",
      version: 5,
    });
    expect(await store.getMeta("pull_cursor")).toBe(
      "2026-12-02T10:00:00+00:00|00000000-0000-7000-8000-0000000000f1",
    );
  });

  it("wipes the store when the device is revoked (§11.1 step 4)", async () => {
    const api = makeApi({
      push: vi.fn(async (_d: string | null, ops: SyncOp[]) =>
        ops.map((op) => ({
          ...appliedOutcome(op),
          status: "rejected" as const,
          detail: "DEVICE_REVOKED",
        })),
      ),
    });
    engine = new SyncEngine(store, api);
    await engine.queueEdit(edit());

    const report = await engine.syncNow();
    expect(report.wiped).toBe(true);
    expect(await store.getAssessments()).toEqual([]);
    expect(await store.pendingOps()).toHaveLength(0);
    expect(await store.getDeviceId()).toBeNull(); // the device identity gone
    expect(await store.metaSize()).toBe(0);
  });

  it("wipes the store when pull answers 403 (revocation on contact)", async () => {
    const err = Object.assign(new Error("forbidden"), { status: 403 });
    const api = makeApi({ pull: vi.fn(async () => Promise.reject(err)) });
    engine = new SyncEngine(store, api);

    const report = await engine.syncNow();
    expect(report.wiped).toBe(true);
    expect(await store.getDeviceId()).toBeNull();
  });

  it("drops rejected ops and surfaces why", async () => {
    const api = makeApi({
      push: vi.fn(async (_d: string | null, ops: SyncOp[]) =>
        ops.map((op) => ({
          ...appliedOutcome(op),
          status: "rejected" as const,
          detail: "Assessment is submitted; scores are editable only in draft and returned",
        })),
      ),
    });
    engine = new SyncEngine(store, api);
    await engine.queueEdit(edit());

    const report = await engine.syncNow();
    expect(report.rejected).toHaveLength(1);
    expect(report.rejected[0]!.detail).toContain("submitted");
    expect(await store.pendingOps()).toHaveLength(0); // the dead op dropped
  });
});
