//! Markbook desktop (Phase 7, spec §11): the Tauri shell around the web
//! client. The sync engine lives in TypeScript (apps/web/src/sync) — this
//! process contributes the window, the SQLCipher-backed local store (via
//! tauri-plugin-sql), and nothing else. The backend is the referee; the
//! desktop is a mirror with an offline queue.

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(
            // SQLCipher: the encrypted local store (§11.1 step 3). The pass
            // phrase is generated per device on first boot and kept in the
            // OS keychain by the TS side.
            tauri_plugin_sql::Builder::default()
                .add_migrations("sqlite:markbook.db", vec![])
                .build(),
        )
        .run(tauri::generate_context!())
        .expect("error while running markbook desktop");
}
