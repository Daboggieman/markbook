# ADR 006: Desktop local store — SQLite now, at-rest encryption flagged

Status: **superseded by ADR 007** (2026-12-08: the Phase 8 hardening review
closed the gap with a bundled SQLCipher build in our own crate; the
`LocalStore` seam this ADR kept open is what made the swap a one-file change)
Date: 2026-12-04
Decides: spec §11.1 step 3 ("SQLite file encrypted at rest — SQLCipher or an
OS-keychain-wrapped key")

## Context

The desktop client caches the sync scope locally (`cache_*`, `pending_ops`,
`meta` — student names, admission numbers, score values). The threat model
(§13.2, "lost laptop with cached data") requires that store encrypted at
rest. The store sits behind a seam (`LocalStore`), so the choice is
confined to one adapter.

Options considered:

- **tauri-plugin-sql (SQLite)** — official, compiles clean, but its bundled
  SQLite is NOT SQLCipher: no per-file passphrase support.
- **SQLCipher** — the spec's first choice; requires a custom Rust plugin
  build (rusqlite with the `sqlcipher` feature against the SQLCipher
  system library) — a fork of plugin-sql or a hand-rolled plugin.
- **tauri-plugin-stronghold** — the official encrypted KV vault
  (AES-256-GCM snapshots); maps onto the LocalStore shape but drags the
  iota_stronghold Rust dependency chain into the build.

## Decision

**SQLite via tauri-plugin-sql ships in Phase 7; at-rest encryption is
flagged for Phase 8's hardening review, to be closed with either a
SQLCipher-backed plugin build or stronghold.**

Interim posture, explicitly recorded as a gap against §13.2:

- the cache scope is MINIMAL by construction (§11.1: assigned assessments in
  editable states only — no published results, no documents, no other
  students);
- revocation wipes the store completely on first contact (§11.1 step 4,
  engine-tested);
- the device expects the OS's full-disk encryption (standard on corporate
  laptops) as the interim at-rest control.

## Consequences

- The sync engine and its tests are storage-agnostic today; swapping the
  adapter for SQLCipher/stronghold touches ONE file plus this ADR.
- The threat-model row is not closed; the Phase 8 review owns it. The
  09-phase-acceptance record lists this as Phase 7's known gap.
