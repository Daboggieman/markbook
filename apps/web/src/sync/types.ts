/**
 * The offline sync engine's types (Phase 7, spec §11).
 *
 * The engine is storage-agnostic: `LocalStore` is the seam between the
 * protocol logic (engine.ts) and wherever the client persists data — an
 * in-memory adapter in tests, a SQLCipher/SQLite adapter inside the Tauri
 * shell. The server never learns which is running; neither does the engine.
 *
 * Offline scope (§11): entering CA scores ONLY. Everything else is
 * online-only and the shell gates it; the engine never queues other ops.
 */

export type ScoreStatus = "entered" | "missing" | "absent" | "exempt";

/** One offline score edit, the §11.2 wire shape. */
export interface SyncOp {
  idempotency_key: string;
  op_type: "score.upsert";
  assessment_id: string;
  subject_enrolment_id: string;
  component_key: string;
  status: ScoreStatus;
  value: string | null;
  base_version: number | null;
  /** The resolution note on a conflict-resolution op (§11.4). */
  reason?: string;
  client_time: string;
}

/** A cell edit as the score sheet produces it — the engine mints the op. */
export interface ScoreEdit {
  assessmentId: string;
  subjectEnrolmentId: string;
  componentKey: string;
  status: ScoreStatus;
  value: string | null;
  baseVersion: number | null;
}

/** The cell key that collapses ops: latest edit per cell wins (§11.2). */
export const opCellKey = (op: SyncOp): string =>
  `${op.assessment_id}|${op.subject_enrolment_id}|${op.component_key}`;

export interface BootstrapScore {
  component_key: string;
  status: string;
  value: string | null;
  version: number;
}

export interface BootstrapRow {
  subject_enrolment_id: string;
  student_id: string;
  student_name: string;
  admission_no: string;
  scores: Record<string, BootstrapScore>;
}

export interface CachedAssessment {
  assessment_id: string;
  class_id: string;
  subject_id: string;
  workflow_state: string;
  template_version_id: string;
  template_definition: { components: { key: string; label: string; max_score: string }[] };
  rows: BootstrapRow[];
}

/** One op's settled outcome as the server reported it (§11.3). */
export interface OpOutcome {
  idempotency_key: string;
  status: "applied" | "conflict" | "rejected" | "duplicate";
  new_version: number | null;
  server_value: string | null;
  server_version: number | null;
  detail: string | null;
}

export interface SyncReport {
  pushed: number;
  applied: number;
  duplicates: number;
  /** Conflicts await the user's §11.4 choice — resolve with resolveConflict. */
  conflicts: OpOutcome[];
  rejected: { op: SyncOp; detail: string | null }[];
  pulled: number;
  /** True when the device was revoked and the local store was wiped (§11.1). */
  wiped: boolean;
}
