# Local-first deployment: keeping markbook's benefits, shedding the cloud burden

For the owner. Planning document, 2026-12-29. No code was touched for this;
the inline `markbook_throne` extraction is a separate pending job.

## 1. The problem, in one paragraph

Markbook is for Nigerian schools: unreliable electricity, computers are rare,
smartphones are near-universal, and every megabyte costs the school money. The
current build (central FastAPI + Postgres, web app, Tauri desktop, an offline
sync engine) already delivers: phone/browser access, a desktop app, offline
behaviour, low data. But it is built as a **cloud first** product — one
multi-tenant Postgres the owner must host, back up, secure, scale and answer
for. The owner wants to keep all five benefits and carry **no server, DB,
maintenance, curation or helpdesk burden** — the *only* thing they run is the
universal governing/monitoring system (markbook-throne).

## 2. The key insight: markbook is already local-first on the client

`apps/web/src/sync/` is storage-agnostic (MemoryStore / SqliteStore) and
network-agnostic (SyncApi seam); the Tauri desktop already persists SQLite with
SQLCipher (bundled, encryption proven by `store_test.rs`); CLI/dev tooling is
standard FastAPI. That means the expensive product decision was already made
correctly. What is left is a **deployment topology** decision: where the one
copy of the data lives, and what the cloud does.

## 3. The architecture flip

From **"the school is a tenant on the owner's cloud"** to **"the school is its
own island with one cheap on-site box; the cloud runs ONLY the throne."** A
school box is a stock markbook deployment (FastAPI + Postgres) on a cheap
always-on node at the school. Phones and desktop apps are clients of the box
over the school's WiFi; the box works 100% offline; when internet exists it
syncs outward only to the throne's agent channel (small, control-plane data,
never the school's records). Markbook's tenant-RLS gets simpler: one school per
box, no tenant at all on the box.

Because the box runs the **existing** markbook code, this is an operations and
wiring change, not a rewrite — roughly 90% of the code carries over.

## 4. Street-by-street options

### F1 — Serverless on the cloud (keep today's architecture, cut the bill)
Neon (serverless Postgres, autoscale-to-zero, pooled, generous free tier),
Render/Railway "sleeping" services, Supabase, Turso (libSQL, edge), Cloudflare
Workers + D1.
- Pros: the least change; near-zero cost at school-sized usage; keeps tenant
  multi-tenancy you already built.
- Cons: **does not remove the operational burden** — the owner still secures,
  patches, curates, and does helpdesk. This only lowers the *bill*, not the
  *maintenance*. Best used as a cheap staging on-ramp, not the end state.

### F2 — Local-first with an edge replica on the school box
Data lives on the box/demand devices; a sync layer keeps them coherent.
- **PouchDB + CouchDB** (mature since 2012, delta replication, offline-first)
  — CouchDB on the box (or a Pi), PouchDB in browsers/phones.
- **Yjs (CRDTs)** + y-websocket (on the box) / y-webrtc (device-to-device) —
  real-time merging edits without conflicts.
- **Automerge** — CRDT for document-shaped data; transport-agnostic.
- **PowerSync / ElectricSQL** — Postgres-to-SQLite sync; heavier, needs a
  Postgres (which the box would have) but adds a PowerSync/Electric service.
- **Zero** (from the Replicache team) — new local-first sync engine; promising,
  young (verify maintenance before trusting it).
- **RxDB** — offline-first local DB with pluggable replication; battle-tested.
Pros: true offline, many devices per school, LAN-synced, low data, and the
desktop already has an SQLite path. Cons: you still shape replication + think
about who holds the authoritative copy and the backup.

### F3 — Pure P2P, no server at all
- **Yjs + y-webrtc**: devices talk directly; needs a *signaling* server (the
  throne can host one tiny instance, or use a public one).
- **OrbitDB / IPFS / js-libp2p**: fully decentralized DB; the OrbitDB lineage
  has been in flux (migrating to "heaven") — verify today's state before
  betting on it.
- **Braid protocol**: a CRDT-over-HTTP standard for building your own sync.
Pros: the absolute lowest cost (zero per-school cloud). Cons: NAT/TURN relay
woes over the internet, no durable central copy unless a peer keeps one, theft
of the box loses data unless encrypted backups exist, cross-school movement is
complicated. Good for very small schools; not the standard topology.

### F4 — The recommended blueprint: school box + throne-only cloud
1. **School box** (Raspberry Pi 5 ~$60-90, or a used mini-PC ~$40-60, or the
   school's own desktop): runs a stock markbook (FastAPI + Postgres) + a small
   **agent**. The agent does: heartbeat/health, pull updates, push the
   alert/notification box, auto-report errors (with school context), and
   receive registry/approval signals.
2. **Phones**: installable PWA (Android over LAN HTTP is fine; iOS needs HTTPS
   — solve with a per-school local CA or a tunnel, or an equivalent). Optionally
   a tiny native shell later.
3. **Desktop (Tauri)**: works offline stand-alone and syncs to the box over LAN.
4. **markbook-throne — the ONLY thing the owner hosts**: a small service
   holding the registry (schools + approved first device), per-school status /
   health dashboards, update distribution (owner publishes once; agents pull),
   the alert/notification box, cross-school message relay (signals, not data),
   and an error-inbox that turns support into triage instead of archaeology.
   The throne **never stores school records** — only control-plane metadata.
   Hosted as one docker-compose on one VPS (~$5-12/mo) or a serverless free
   tier → the owner's entire hosting surface.
5. **Backups**: default = encrypted local backup at the school (USB/external).
   Optional *school-paid* cloud archive (Backblaze B2 ~$6/TB/mo) if a school
   opts in. Nobody free-rides the owner's disk.
6. **Theft/abuse**: SQLCipher at rest (already in the desktop) + full-disk
   encryption on the box; a stolen box is a brick without the school's keys;
   the throne registry lets a school re-provision.

Pros: keeps every benefit, owner hosts only the thin throne, backups are
school-local by default, data sovereignty is school-local. Cons: the box is on
the school's electricity (mitigate by making the box restart-safe — it already
is: migrations are idempotent, the DB survives boots); iOS-PWA-over-HTTP needs a
glue step; admissions/updates cross the border only via the agent channel.

### F5 — Host-less offline (one doing-device holds the DB)
The desktop app *is* the school's "server" and syncs to phones over
WiFi-direct/manual export. Simplest, literal zero cost, but availability
depends on one person's machine and backups are thin. Good for a single-class
school; not the standard.

## 5. The four operational burdens, and how each is shed

| Burden | Today (cloud) | After the flip (throne-only) |
|---|---|---|
| Server + DB cost | owner pays, scales with schools | school box (one-time, school-side) + one small throne VPS |
| Maintenance/patching | owner updates one prod DB | box runs stock markbook; owner publishes updates to the throne once, agents pull + auto-update; re-provisioning is a re-image |
| Curation | owner designs every school's setup | opinionated image defaults; on-site school super-admin does day-to-day; owner curates the *app*, not every install |
| Helpdesk | schools email the owner | school super-admins trained on site; auto-reports with context; public community/support repo + WhatsApp group for selective escalation |

## 6. Rough costs (verify before committing — these are 2026-era estimates)

- Existing central design: ~$15-60/mo + demanded ops attention, growing with
  schools. Serverless free/cheap tiers can flatten the *bill* but not the
  *attention*.
- School box: one-time ~$50-90 hardware + school electricity/WiFi. Zero
  monthly.
- Throne-only: one VPS ~$5-12/mo (or a free tier) — the whole thing.
- Optional school cloud backup: ~$6/TB/mo on Backblaze B2, school-paid.

## 7. Gotchas to solve (not blockers)

- iOS installable PWA needs HTTPS — LAN-local CA (Caddy + mkcert-style) or a
  tunnel per school. Android Chrome installs PWAs from LAN HTTP.
- One-school-per-box removes the tenant game — simpler, but the audit chain and
  roles still apply per school (they already do).
- Teacher movement across schools: device approval is school-local after the
  throne approves the first device — a transfer needs a token from the new
  school's admin (by design).
- Real-time sync *over the internet* (a teacher on home WiFi syncing the box)
  needs the box to be reachable: either periodic sync on next school visit, or
  the throne as a relay for **encrypted control-plane** messages — never the
  school's records.

## 8. Decision list for the owner

1. Topology: F4 (recommended) vs F2 vs F3 vs F5 vs F1-only. Likely a blend:
   F4 standard, F3/F5 for tiny schools.
2. Keep a serverless staging (F1) for now, or cut the cloud immediately?
3. What exactly does markbook-throne hold? Registry + first-device approval +
   dashboards + update distribution + alert box + cross-school relay +
   error-inbox — approve/trim this list.
4. School box hardware: standardize on Raspberry Pi 5 vs any used mini-PC.
5. Optional school cloud backups: offer as school-paid B2, or local-only?
6. iOS-PWA-over-HTTPS: learn the glue now or defer (Android-first pilot).

## 9. Owner decisions (2026-12-29) — the plan is now settled

Owner rulings taken in conversation this day:

- **The universal system is named VERSAL** (was "markbook-throne"). Standing name, use it henceforth.
- **VERSAL = the brain; school boxes = its nodes; VERSAL orchestrates.** VERSAL is a
  coordinator/routing/monitoring plane, not a data store. Boxes are an unreliable-at-any-
  moment cooperative; VERSAL routes around them (health-weighted peer choice, graceful
  degradation, no box is anyone's single point of backup).
- **Mesh scope: backup replication + update distribution ONLY. No other/private projects
  on school boxes** until availability/privacy/trust are proven, and then only as a
  separate opt-in node tier on non-records hardware.
- **Encryption and keys are non-negotiable.** All cross-school blobs are encrypted on the
  box with the school's keys; VERSAL never holds keys and restores are school-initiated.
- **The 40% capacity carve-out is REMOVED.** Boxes donate mesh storage on a needs basis
  (a few GB per school), transparently shown as a "used space" figure per school, never a
  percentage tax. One liability guard stays in the agreement: VERSAL's restore guarantee
  = best-effort + 2-of-3 quorum, conditional on the school keeping its own Layer-1 USB and
  its box being up at replication time.
- **Backups are INCREMENTAL + DEDUPLICATED, not full-every-time.** Model: database =
  full base + WAL archiving (near-continuous tiny deltas); documents/files = changed-
  block delta sync (rsync-style). The first full seed happens over LAN/USB at setup so no
  initial bulk crosses the internet. Weekly replication ≈ the school's delta (e.g., +150 MB
  changed → ~150 MB replicated, not the whole 5 GB). Tool: restic (or borg) — open-source,
  encrypted, chunked-dedup, incremental, multi-target (peer over SSH/SFTP, USB, B2). The
  agent wraps it: encrypt on box → restic to 2 chosen healthy peers weekly + WAL
  continuously → automated restore-tests → report to VERSAL.
- **Per-school resilience stack**: Layer 0 box-local WAL+base (crashes), Layer 1 encrypted
  USB off-site with history (disk death / damage / undo / theft), Layer 2 2-of-3 encrypted
  remote copies on healthy peers (site disaster), optional school-paid B2 belt-and-braces.

### Open (awaiting owner nod)
- Whether to keep the one liability-guard clause (best-effort + conditional) verbatim.

## 10. Next build order (unchanged from decision)
1. VERSAL (FastAPI, reuses owner's stack): registry + first-device approval + alert box +
   health dashboards + update distribution + replication mesh brain (peer choice, ledger,
   staleness alerts) + agent ingest.
2. The agent on the box: heartbeat, update pull/push, error report, backup/restore-verify
   report, restic-wrap for replication.
3. Box image: stock markbook + agent + hotspot + dedicated encrypted mesh partition + UPS
   note, one flashing recipe.
4. PWA-over-LAN polish; Android-first pilot.
