# ADR 007: Desktop local store — SQLCipher via the bundled build

Date: 2026-12-08
Supersedes: ADR 006 (which shipped plain SQLite with the encryption flagged
for this phase's hardening review)
Decides: spec §11.1 step 3 ("SQLite file encrypted at rest — SQLCipher or an
OS-keychain-wrapped key")

## Context

ADR 006 shipped tauri-plugin-sql (plain SQLite) because SQLCipher needed a
custom plugin build or stronghold's heavy dependency chain, and flagged the
at-rest gap for Phase 8. The threat model's "lost laptop with cached data"
row stayed open.

Phase 8 closed it by dropping the plugin entirely: the desktop crate now
owns the store. rusqlite with the **`bundled-sqlcipher-vendored-openssl`**
feature compiles SQLCipher AND OpenSSL from source inside the crate's build
— no system dependency, no plugin fork, no stronghold chain. The crate
exposes two commands (`store_execute`, `store_select`) over one connection;
the TypeScript adapter (`apps/web/src/sync/sqlite-store.ts`, the same
`LocalStore` seam ADR 006 kept open) sits on `invoke`.

## Decision

**SQLCipher, bundled, in our own crate.** The database key: 32 random bytes,
generated on first boot, stored beside the database with `0600` permissions.
The boot sequence proves the key (`SELECT count(*) FROM sqlite_master`
fails fast on a wrong key rather than corrupting later).

The proof of encryption is a Rust test
(`src-tauri/tests/store_test.rs::db_file_is_encrypted_at_rest`): the file on
disk contains no plaintext, does not carry SQLite's magic header, reads back
with the right key, and refuses a wrong one. (Run 2026-12-08: passed.)

## Consequences

- The at-rest row in the threat model (§13.2, lost laptop) CLOSES: the file
  is unreadable without the key.
- **The residual risk moves to the KEY's storage**: a 0600 file beside the
  database is protection against casual theft and other-user reads, not
  against root or a compromised desktop session. The OS-keychain handoff
  (libsecret on Linux, DPAPI on Windows, Keychain on macOS) is the
  refinement that closes it fully — recorded here as the follow-up, not
  silently dropped.
- tauri-plugin-sql is GONE from the desktop crate (the compiler flagged it
  unused; the dependency removal is part of this ADR).
- The `LocalStore` seam proved out: the swap touched one TS file, the Rust
  commands, and the dependency list — exactly what ADR 006 predicted.
