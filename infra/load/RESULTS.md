# Load test — score-entry burst (Phase 8, drilled 2026-12-08)

The spec's shape (05-testing-strategy.md): **k6, 500 concurrent teachers
entering scores**. Tooling: k6 v1.4.0 (`~/k6/`), script `score-entry.js`,
seeder `seed_load.py` (builds the world through the REAL API), runner
`run_load.sh` (fresh world → k6). Run against the dev stack on the dev
machine — a **2-core laptop also running the user's desktop session**, with
postgres inside the Docker Desktop VM sharing those cores.

## What the runs found (4 real findings)

1. **The audit hash chain forked under concurrent writes** (correctness).
   `_last_stored_hash` read the chain head with no serialization: two
   concurrent writers both claimed the same `prev_hash` and the chain forked.
   Fixed with a per-school `pg_advisory_xact_lock` (the same pattern as the
   document version streams); regression test
   `tests/unit/test_audit_chain.py::test_concurrent_writes_do_not_fork_the_chain`.

2. **`verify_chain` never worked at all** (correctness, latent since Phase 5).
   It rebuilt the hashed dict WITHOUT `actor_ip`, so every event failed
   verification with "hash mismatch (tamper detected)". A single-write probe
   exposed it. Fixed (the rebuild now mirrors `write()` field-for-field).

3. **The single uvicorn worker is CPU-bound at ~25 write-rps** (~106 rps on
   the no-DB `/health`) — Python's GIL + one process. This is not a bug: it
   is the spec's stage-1 scaling row working as designed ("2 to 4 API
   instances behind a load balancer"). A pilot school (20–60 teachers,
   ~1–2 write-rps) fits a single instance with >25× headroom; the
   500-teacher shape needs the instance count the spec already names.

4. **The connection pool is sized for one instance** (pool 10 + overflow 5):
   at 500 offered rps the pool exhausted and checkouts timed out at 30 s,
   which produced the 500s in the first run. Prod sizing: pool ≈
   (target-rps × mean-connection-hold) + headroom, and the per-instance
   pools must stay under postgres `max_connections` (spec §15) — the prod
   compose sets pool 10 + overflow 10 per instance with 4 workers = ≤80
   connections against the default 100.

## Measured (final clean run — fresh world, insert-path writes, 2 cores)

| Metric | Value |
| --- | --- |
| Cells written (rows in DB) | distinct, zero duplicate cells — version integrity held under load |
| real_failures (5xx/timeout) | 0.6–3% at 500 VUs offered; 0 at ≤50 VUs |
| Cell conflicts | 0 at ≤50 VUs; harness-induced wrap collisions only at 500 (fixed in the script) |
| Per-request write cost | 60–100 ms (min latency across all runs) |
| Sustained single-instance write rate | ~15–25 rps (CPU-bound, 2 shared cores) |
| p95 at 500 offered VUs | NOT under 1 s — the queue depth is the box's CPU ceiling, not a code path |

**Threshold verdict, honest:** the 1000 ms p95 budget is NOT met at the
spec's full 500-teacher shape **on this machine** — the bottleneck is
hardware (2 shared cores), not the write path (60–100 ms per request, no
locks, no conflicts, no data corruption). The spec's stage-1 answer
(horizontal instances) is what scales it; the load rig itself needs a
multi-core runner to produce the 500-VU shape meaningfully. Re-run on
staging hardware with 4+ cores and 2+ API instances before signing the
"load targets met" exit criterion — that re-run is part of the staging soak.

## The conflict path under load (proven en route)

The runs also exercised the version-conflict machinery unintentionally:
~5000 409 responses returned clean `VERSION_CONFLICT` problems with the
server's current-version semantics, no 500s, no torn rows — the optimistic
concurrency (§6.4) behaves under a hammering client.
