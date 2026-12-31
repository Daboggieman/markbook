# The Complete Decision - markbook + VERSAL (2026-12-29)

> **Pointer:** the canonical copy of this record now lives at
> `versal/docs/decision-record-versal.md`. Edit there going forward;
> this markbook copy is historical and may drift stale.

> Owner's final plan, agreed in conversation today. This is the record to build
> from. Plain words. Anything marked OPEN is the one thing still awaiting the
> owner's nod.

## 1. Name and shape
- The universal governing system is named **VERSAL** (it was briefly
  "markbook-throne" - that name is retired).
- VERSAL is a standalone software, its own project. It is NOT embedded in
  markbook, and it never will be.

## 2. What happens to markbook's hosting (the F4 flip)
- Markbook keeps all five benefits (browser from a phone, desktop app for those
  with computers, offline behaviour, low data cost, data stays in the school).
- **The school is its own island; the owner hosts ONLY VERSAL.**
- Each school runs ONE cheap on-site **box**: a stock markbook deployment
  (FastAPI + Postgres) on a Raspberry Pi 5 or a used mini-PC (~$50-90, one-time,
  school-side), plus one small **agent**.
- The box is also the school's WiFi hotspot ("Markbook-WiFi"), so the app works
  with zero internet at the school. Power cuts are survived (crash-safe Postgres
  WAL + idempotent migrations); an optional cheap UPS handles the short cuts.
- **Phones**: installable PWA over the school WiFi - no app store, no data plan
  needed at school. Android-first pilot; iOS PWA needs an HTTPS glue step (local
  CA or tunnel) - deferred.
- **Desktop**: the existing Tauri app is kept as-is (SQLCipher encrypted local
  copy, works fully offline, syncs to the box over LAN).
- **The box dials out only; it never listens on the internet.** No open ports, no
  public certificates, nothing to harden. This is a design rule, not a choice.
- A teacher at home (off WiFi) is served by syncing on the next school visit, or
  by a small encrypted control-signal relay via VERSAL - never the school's
  records.

## 3. What VERSAL is (and is not)
- **VERSAL = the brain; the school boxes = its nodes; VERSAL orchestrates.**
- VERSAL holds ONLY control-plane data: the school registry, the approved-first-
  device ledger, per-school health dashboards, the update feed, the alert box,
  the error-inbox, and the replication-mesh brain (which peers store whose
  copies, the used-space ledger, staleness alerts).
- **VERSAL hosts NO school data and NO keys.** School records never live on the
  owner's server, ever.
- Boxes are treated as an unreliable-at-any-moment cooperative: VERSAL picks
  peers by health (uptime, last heartbeat, region), no box is anyone's single
  point of backup, and an offline box degrades gracefully.
- Cross-school **message relay** moves encrypted control signals, not records.

## 4. The school agreement (storage, backups, liability)
- **No 40% capacity carve-out.** Boxes donate mesh storage on a needs basis (a
  few GB per school), shown transparently as a per-school "used space" figure.
  Not a percentage tax.
- **Mesh scope = backup replication + update distribution ONLY.** No other or
  private projects run on school boxes until availability/privacy/trust are
  proven. Only then, and only as a separate opt-in node tier on non-records
  hardware.
- **Liability guard [OPEN - owner nod pending]:** VERSAL's restore guarantee =
  best-effort + 2-of-3 quorum, conditional on the school keeping its own Layer-1
  USB and its box being up at replication time. Recommended to keep; it bounds
  the owner's worst case.
- Consent is explicit in the agreement: cross-school encrypted storage,
  data-residency expectations, and that the grid is a value-add on top of the
  school's own USB - written in plain language.

## 5. Backups, precisely
- **Incremental + deduplicated. Never full-every-time.**
  - Database: full base + WAL archiving (near-continuous, tiny deltas).
  - Documents/files: changed-block delta sync (rsync-style).
  - The one full seed happens over LAN/USB at setup, never via the internet.
  - Weekly replication carries only the delta (e.g., +150 MB changed ->
    ~150 MB replicated, NOT the whole 5 GB). Unchanged chunks are never
    re-sent or re-stored.
  - Tool: **restic** (open-source, encrypted, chunked-dedup, incremental,
    multi-target), wrapped by the agent.
- **Three protection layers per school:**
  - Layer 0 - box-local WAL + nightly base: crashes, power cuts.
  - Layer 1 - encrypted USB rotated off-site, with history (7 daily + 4 weekly +
    monthly): disk death, damage, "undo a bad deletion", theft.
  - Layer 2 - 2-of-3 encrypted remote copies on healthy peer boxes: fire, flood,
    theft of the whole site. Optional belt-and-braces: school-paid cloud archive
    (Backblaze B2 / R2, ~$6/TB/mo).
- **Fully-offline schools** (no internet at all): monthly physical swap - the
  backup USB is carried to the partner school's box and imported. Accepted.
- **Restore is school-initiated and verified.** The agent runs automatic restore-
  tests nightly/weekly (restore a copy, count-check it) and reports to VERSAL:
  "backup OK / verified restore X ago / peer replication OK". The owner's only
  job is reading that dashboard.

## 6. Encryption and keys (non-negotiable)
- Every byte leaving a box is encrypted ON the box, client-side, before upload,
  with keys the school holds. VERSAL, cloud providers and peer schools see
  ciphertext only.
- The honest cost: if a school loses every copy AND its key, the data is gone by
  design. Onboarding therefore issues a **recovery envelope**: a paper sheet with
  the school id and a recovery phrase split across 2-3 trusted people (principal,
  school owner, a relative). VERSAL records who to contact, never the phrase.
- A stolen box or USB is a brick (SQLCipher + full-disk encryption on the box).

## 7. Onboarding a school (30 minutes)
1. School contacts the owner -> registered in VERSAL.
2. Owner approves its first device (or it ships pre-approved in the box image).
3. Box arrives pre-imaged (or a USB image is flashed on site). One school super-
   admin is created on the spot; a recovery envelope is issued.
4. The school then approves its own devices and manages its own staff. The owner
   only watches the VERSAL dashboard.

## 8. Updates and support
- Owner publishes a markbook release ONCE to VERSAL; agents pull it and
  auto-apply. The mesh can also peer-serve updates to a no-internet neighbor.
- VERSAL tells a school running an old version that a new one exists (the
  original "notify schools on old versions" requirement, delivered for free).
- Helpdesk burden: trained on-site school super-admins + auto-reports with
  context to the VERSAL error-inbox + a community channel for selective
  escalation. The owner is the triage point, not the library.

## 9. Cost reality (owner's whole footprint)
- Box: one-time ~$50-90, school-side. Zero monthly.
- VERSAL: one small VPS, ~$5-12/mo (or a free tier). That is everything.
- Optional school cloud backup: ~$6/TB/mo, school-paid.
- Owner storage: zero. Owner monthly spend: one VPS.

## 10. What stays from the original five-item brief
- DONE in markbook: audit-events review endpoint (item 1), device re-register
  (item 3), atomic idempotency (item 4).
- Item 2 became VERSAL (above) - extracted, not embedded.
- Item 5: markbook's nightly audit-chain job now ships chain-break alerts to
  VERSAL as a best-effort outbound webhook (`MARKBOOK_THRONE_URL` /
  `MARKBOOK_THRONE_TOKEN`, no-op when unset) - the endpoint name will be pointed
  at VERSAL once built. Alerts carry full details (error_count, errors, job).

## 11. Build order (committed)
1. **VERSAL v1** - FastAPI (reuses the owner's whole stack): registry +
   first-device approval + alert box + health dashboards + update feed +
   error-inbox + replication-mesh brain (peer choice, ledger, staleness).
2. **The agent** on the box: heartbeat, update pull/apply, error report,
   backup/restore-verify report, restic-wrap for replication.
3. **Box image**: stock markbook + agent + hotspot + a dedicated encrypted mesh
   partition + UPS note, one flashing recipe.
4. **PWA-over-LAN** polish; Android-first pilot; iOS HTTPS glue later.

## 12. OPEN (one line)
- The liability guard in the school agreement (section 4): keep or drop? Owner's
  nod decides; everything else in this record is settled.
