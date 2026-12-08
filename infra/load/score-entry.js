// Score-entry burst — the spec's load shape (05-testing-strategy.md): "500
// concurrent teachers entering scores".
//
// STATELESS by design: each iteration writes a FRESH cell (insert path, the
// teacher's real first-entry action) with base_version null. k6's module
// state does not reliably persist per-VU across iterations, and a rewrite
// with a stale base measures the conflict queue, not the write path. The
// cell space (SEED_STUDENTS × 4 components) must exceed total iterations;
// cells are walked monotonically per VU so two VUs never share one.
//
// Budget chosen for this test (the spec names no numeric one): p95 < 1000 ms
// on the upsert, real failures (5xx/timeouts — NOT 409 conflicts) < 1%.
//
// Run: infra/load/run_load.sh  (seeds a fresh world, then runs this)

import http from "k6/http";
import { check, sleep } from "k6";
import { Counter, Rate } from "k6/metrics";
import { SharedArray } from "k6/data";

const world = new SharedArray("world", () => [JSON.parse(open(__ENV.WORLD))])[0];

const conflicts = new Counter("cell_conflicts");
const realFailures = new Rate("real_failures"); // 5xx and timeouts, not 409s

// 500 VUs, 6 stages ≈ 200s wall → ~13 iterations per VU at full pace;
// 500 × 13 = 6500 cells needed. 1500 students × 4 components = 6000; the
// modulo wraps safely (a wrapped cell conflicts once and is counted as a
// conflict, not a failure).
const VUS = 500;

export const options = {
  stages: [
    { duration: "20s", target: 50 },
    { duration: "30s", target: 50 },
    { duration: "20s", target: 200 },
    { duration: "30s", target: 200 },
    { duration: "30s", target: VUS },
    { duration: "60s", target: VUS },
  ],
  thresholds: {
    real_failures: ["rate<0.01"],
    "http_req_duration{name:upsert}": ["p(95)<1000"],
  },
};

export function setup() {
  const r = http.post(
    `${__ENV.API || "http://localhost:8001"}/api/v1/auth/login`,
    JSON.stringify({ email: world.teacher_email, password: world.teacher_password }),
    { headers: { "Content-Type": "application/json" } }
  );
  check(r, { "login 200": (res) => res.status === 200 });
  return { token: r.json("access_token") };
}

export default function (data) {
  const vu = __VU - 1;
  const nEnrol = world.subject_enrolment_ids.length;
  const nComp = world.components.length;
  // __ITER: k6's per-VU iteration number (stateless, monotonic) — cell =
  // vu + VUS × iteration: unique across the test. Walk the PAIR injectively:
  // row = cell/nComp, component = cell%nComp (separate mods repeat every
  // LCM(nEnrol, nComp) — that collision mode cost a debug run to find).
  const cell = vu + VUS * __ITER;
  const enrolment = world.subject_enrolment_ids[Math.floor(cell / nComp) % nEnrol];
  const component = world.components[cell % nComp];

  const r = http.put(
    `${__ENV.API || "http://localhost:8001"}/api/v1/assessments/${world.assessment_id}/scores`,
    JSON.stringify({
      rows: [
        {
          subject_enrolment_id: enrolment,
          component_key: component,
          status: "entered",
          value: (cell % 10) * 0.9, // 0..8.1 — under every component's max
          base_version: null,       // fresh cell: insert path
        },
      ],
    }),
    {
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${data.token}`,
      },
      tags: { name: "upsert" },
    }
  );
  check(r, {
    "upsert ok": (res) => res.status === 200 || res.status === 409,
  });
  if (r.status === 409) conflicts.add(1);
  realFailures.add(r.status >= 500 || r.status === 0);
  sleep(1); // a teacher pauses between cells
}
