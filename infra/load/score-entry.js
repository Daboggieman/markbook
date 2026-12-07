// Score-entry burst — the spec's load shape (05-testing-strategy.md): "500
// concurrent teachers entering scores". Each virtual user writes its OWN cell
// (disjoint subject_enrolment × component), so batches never collide on
// base_version — what's under load is the write path, not the conflict path.
//
// Latency budget chosen for this test: p95 < 1000 ms on the batch upsert
// (grid entry must feel instant; the spec names no numeric budget) and an
// error rate under 1%.
//
// Run (API on :8001 with the load world seeded):
//   ~/k6/k6-v1.4.0-linux-amd64/k6 run --env WORLD=infra/load/world.json infra/load/score-entry.js

import http from "k6/http";
import { check, sleep } from "k6";
import { Counter, Rate } from "k6/metrics";
import { SharedArray } from "k6/data";

const world = new SharedArray("world", () => [JSON.parse(open(__ENV.WORLD))])[0];

const conflicts = new Counter("cell_conflicts");
const realFailures = new Rate("real_failures"); // 5xx, timeouts — not 409s

export const options = {
  stages: [
    { duration: "20s", target: 50 },
    { duration: "30s", target: 50 },
    { duration: "20s", target: 200 },
    { duration: "30s", target: 200 },
    { duration: "30s", target: 500 },
    { duration: "60s", target: 500 },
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
  // 500 disjoint cells: enrolment = vu/4, component = vu%4 — unique for
  // vu < 600 (150 enrolments × 4 components). Overlapping cells would
  // collide on base_version and measure the lock queue, not the write path.
  const enrolment = world.subject_enrolment_ids[Math.floor(vu / 4) % world.subject_enrolment_ids.length];
  const component = world.components[vu % world.components.length];
  const key = `cell-${vu}`; // per-VU version tracking
  const base = globalThis[key] ?? null;

  const rows = [
    {
      subject_enrolment_id: enrolment,
      component_key: component,
      status: "entered",
      value: (vu % 10) * 0.9, // 0..8.1 — under every component's max (ca 10/test 20/exam 60)
      base_version: base,
    },
  ];
  const r = http.put(
    `${__ENV.API || "http://localhost:8001"}/api/v1/assessments/${world.assessment_id}/scores`,
    JSON.stringify({ rows }),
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
  if (r.status === 200) {
    globalThis[key] = r.json()[0]?.version ?? null;
  }
  sleep(1); // a teacher pauses between cells
}
