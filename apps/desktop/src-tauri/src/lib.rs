//! Markbook desktop (Phase 8): the Tauri shell around the web client. The
//! sync engine lives in TypeScript (apps/web/src/sync) — this process
//! contributes the window and the SQLCipher-backed local store commands
//! (spec §11.1 step 3, ADR 006 closed: SQLCipher via rusqlite's bundled
//! build — no system dependency). The backend is the referee; the desktop
//! is a mirror with an offline queue.
//!
//! Store commands: `store_execute` / `store_select` over one connection the
//! shell keeps for its lifetime. The database key is generated once (32
//! random bytes) and kept beside the database with 0600 permissions — the
//! OS-keychain handoff is the later refinement (noted in ADR 006's
//! consequences).

use rusqlite::types::Value as SqlValue;
use rusqlite::Connection;
use serde_json::{json, Map, Value as Json};
use std::fs::Permissions;
use std::os::unix::fs::PermissionsExt;
use std::path::PathBuf;
use std::sync::Mutex;
use tauri::Manager;

struct Store(Mutex<Option<Connection>>);

fn config_dir(app: &tauri::AppHandle) -> PathBuf {
    let dir = app.path().app_config_dir().expect("config dir");
    std::fs::create_dir_all(&dir).expect("create config dir");
    dir
}

/// The database key: read from key file, or generate + persist (0600).
fn db_key(app: &tauri::AppHandle) -> String {
    let dir = config_dir(app);
    let key_path = dir.join("markbook-db.key");
    if let Ok(existing) = std::fs::read_to_string(&key_path) {
        let trimmed = existing.trim().to_string();
        if trimmed.len() >= 64 {
            return trimmed;
        }
    }
    let key: String = (0..32)
        .map(|_| format!("{:02x}", rand_byte()))
        .collect();
    std::fs::write(&key_path, &key).expect("write key file");
    #[cfg(unix)]
    std::fs::set_permissions(&key_path, Permissions::from_mode(0o600)).expect("key perms");
    key
}

// Small, non-crypto-safe-only randomness for the key generation. getrandom
// is already in the tree via tauri; use it directly for real entropy.
fn rand_byte() -> u8 {
    use rand::RngCore;
    let mut b = [0u8; 1];
    rand::rngs::OsRng.fill_bytes(&mut b);
    b[0]
}

fn json_to_sql(v: &Json) -> SqlValue {
    match v {
        Json::Null => SqlValue::Null,
        Json::Bool(b) => SqlValue::Integer(*b as i64),
        Json::Number(n) => n
            .as_i64()
            .map(SqlValue::Integer)
            .unwrap_or_else(|| SqlValue::Real(n.as_f64().unwrap_or(0.0))),
        Json::String(s) => SqlValue::Text(s.clone()),
        other => SqlValue::Text(other.to_string()),
    }
}

fn sql_to_json(row: &rusqlite::Row, names: &[String]) -> Json {
    let mut out = Map::new();
    for (i, name) in names.iter().enumerate() {
        let v: rusqlite::types::Value = row.get(i).unwrap_or(SqlValue::Null);
        let j = match v {
            SqlValue::Null => Json::Null,
            SqlValue::Integer(i) => json!(i),
            SqlValue::Real(f) => json!(f),
            SqlValue::Text(s) => json!(s),
            SqlValue::Blob(b) => json!(b.iter().map(|x| format!("{x:02x}")).collect::<String>()),
        };
        out.insert(name.clone(), j);
    }
    Json::Object(out)
}

#[tauri::command]
fn store_execute(
    _app: tauri::AppHandle,
    store: tauri::State<Store>,
    sql: String,
    params: Vec<Json>,
) -> Result<Json, String> {
    let conn = store
        .0
        .lock()
        .map_err(|_| "store poisoned".to_string())?;
    let conn = conn.as_ref().ok_or("store not open")?;
    let binds: Vec<SqlValue> = params.iter().map(json_to_sql).collect();
    let n = conn
        .execute(&sql, rusqlite::params_from_iter(binds))
        .map_err(|e| e.to_string())?;
    Ok(json!({ "rows_affected": n }))
}

#[tauri::command]
fn store_select(
    store: tauri::State<Store>,
    sql: String,
    params: Vec<Json>,
) -> Result<Json, String> {
    let conn = store
        .0
        .lock()
        .map_err(|_| "store poisoned".to_string())?;
    let conn = conn.as_ref().ok_or("store not open")?;
    let binds: Vec<SqlValue> = params.iter().map(json_to_sql).collect();
    let mut stmt = conn.prepare(&sql).map_err(|e| e.to_string())?;
    let names: Vec<String> = stmt.column_names().iter().map(|s| s.to_string()).collect();
    let rows = stmt
        .query_map(rusqlite::params_from_iter(binds), |row| Ok(sql_to_json(row, &names)))
        .map_err(|e| e.to_string())?;
    let mut out = Vec::new();
    for r in rows {
        out.push(r.map_err(|e| e.to_string())?);
    }
    Ok(Json::Array(out))
}

/// The desktop's device identity for login gating (round-1 D1 follow-up).
///
/// The web signs in with a per-browser random identity; the desktop signs in
/// with a machine-bound ID instead, so clearing browser data can never orphan
/// the installed app. On Linux this is `/etc/machine-id` (stable per OS
/// install, present on essentially every distro incl. containers). Where no
/// machine-id exists we persist a generated one in the config dir (0600), so
/// the command always returns the same ID for the same install.
#[tauri::command]
fn get_machine_id(app: tauri::AppHandle) -> Result<String, String> {
    #[cfg(target_os = "linux")]
    {
        for path in ["/etc/machine-id", "/var/lib/dbus/machine-id"] {
            if let Ok(id) = std::fs::read_to_string(path) {
                let id = id.trim().to_string();
                if !id.is_empty() {
                    return Ok(id);
                }
            }
        }
    }
    let id_path = config_dir(&app).join("machine-id");
    if let Ok(existing) = std::fs::read_to_string(&id_path) {
        let trimmed = existing.trim().to_string();
        if !trimmed.is_empty() {
            return Ok(trimmed);
        }
    }
    let id: String = (0..32).map(|_| format!("{:02x}", rand_byte())).collect();
    std::fs::write(&id_path, &id).map_err(|e| e.to_string())?;
    #[cfg(unix)]
    std::fs::set_permissions(&id_path, Permissions::from_mode(0o600)).map_err(|e| e.to_string())?;
    Ok(id)
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .setup(|app| {
            let handle = app.handle().clone();
            let dir = config_dir(&handle);
            let db_path = dir.join("markbook.db");
            let key = db_key(&handle);
            let conn = Connection::open(&db_path).map_err(|e| e.to_string())?;
            conn.pragma_update(None, "key", &key).map_err(|e| e.to_string())?;
            // Prove the key is right NOW, not on the first write: a wrong
            // key on an existing database must fail at boot, not silently.
            conn.query_row("SELECT count(*) FROM sqlite_master", [], |_| Ok(()))
                .map_err(|e| format!("store open failed (wrong key or corrupt db): {e}"))?;
            app.manage(Store(Mutex::new(Some(conn))));
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            store_execute,
            store_select,
            get_machine_id
        ])
        .run(tauri::generate_context!())
        .expect("error while running markbook desktop");
}
