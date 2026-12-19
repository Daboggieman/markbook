/**
 * The SyncApi implementation over the generated openapi-fetch client — the
 * real transport the Tauri shell's engine runs on (Phase 7). The tests fake
 * the seam; this file IS the seam: it maps the generated wire types onto the
 * engine's types explicitly, so a schema drift fails HERE, loudly.
 */
import { api } from "../api/client";
import { problemMessage } from "../api/problem";
import type { components } from "@markbook/api-client";
import type { OpOutcome, SyncOp } from "./types";
import type { CachedAssessment } from "./types";
import type { PullScore, SyncApi } from "./engine";

/** The wire types — the seam maps THESE onto the engine's types. */
type WireBootstrap = components["schemas"]["BootstrapAssessment"];

async function unwrap<T>(call: Promise<{ data?: T; error?: unknown; response?: Response }>): Promise<T> {
  const res = await call;
  if (res.error !== undefined && res.error !== null) {
    const problem = res.error as { status?: number };
    if (problem.status === 403) {
      // the revoked device's first contact — the engine wipes on this
      throw Object.assign(new Error(problemMessage(res.error)), { status: 403 });
    }
    throw Object.assign(new Error(problemMessage(res.error)), {
      status: problem.status,
    });
  }
  return res.data as T;
}

/** The wire statuses are the union — assert at the seam, nowhere else. */
function toOpOutcome(raw: {
  idempotency_key: string;
  status: string;
  new_version?: number | null;
  server_value?: string | null;
  server_version?: number | null;
  detail?: string | null;
}): OpOutcome {
  return {
    idempotency_key: raw.idempotency_key,
    status: raw.status as OpOutcome["status"],
    new_version: raw.new_version ?? null,
    server_value: raw.server_value ?? null,
    server_version: raw.server_version ?? null,
    detail: raw.detail ?? null,
  };
}

function toCachedAssessment(raw: WireBootstrap): CachedAssessment {
  return {
    assessment_id: raw.assessment_id,
    class_id: raw.class_id,
    subject_id: raw.subject_id,
    workflow_state: raw.workflow_state,
    template_version_id: raw.template_version_id,
    template_definition: {
      components: (
        (raw.template_definition as { components?: { key: string; label: string; max_score: string }[] })
          .components ?? []
      ).map((c) => ({ key: c.key, label: c.label, max_score: c.max_score })),
    },
    rows: raw.rows,
  };
}

export const openapiSyncApi: SyncApi = {
  async push(deviceId: string | null, ops: SyncOp[]): Promise<OpOutcome[]> {
    const body = await unwrap(
      api.POST("/api/v1/sync/push", {
        params: { header: { "x-device-id": deviceId ?? undefined } },
        body: {
          ops: ops.map((op) => ({
            idempotency_key: op.idempotency_key,
            op_type: op.op_type,
            assessment_id: op.assessment_id,
            subject_enrolment_id: op.subject_enrolment_id,
            component_key: op.component_key,
            status: op.status,
            value: op.value,
            base_version: op.base_version,
            reason: op.reason,
            client_time: op.client_time,
          })),
        },
      }),
    );
    return body.results.map(toOpOutcome);
  },

  async bootstrap(deviceId: string | null): Promise<CachedAssessment[]> {
    const body = await unwrap(
      api.GET("/api/v1/sync/bootstrap", {
        params: { header: { "x-device-id": deviceId ?? undefined } },
      }),
    );
    return body.assessments.map(toCachedAssessment);
  },

  async pull(
    deviceId: string | null,
    since: string,
  ): Promise<{ cursor: string; scores: PullScore[] }> {
    // the pull's scope is the actor's assignments — the device id is not
    // part of its contract
    void deviceId;
    const body = await unwrap(
      api.GET("/api/v1/sync/pull", {
        params: { query: { since } },
      }),
    );
    return { cursor: body.cursor, scores: body.scores };
  },
};
