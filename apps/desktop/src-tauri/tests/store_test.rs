//! The store's encryption proof (ADR 006 closed): the database file on disk
//! must be unreadable without the key, and readable with it. Runs the real
//! rusqlite/SQLCipher build the shell uses.

use rusqlite::Connection;

fn open_with_key(path: &std::path::Path, key: &str) -> rusqlite::Result<Connection> {
    let conn = Connection::open(path)?;
    conn.pragma_update(None, "key", key)?;
    // force a read of the catalog: a wrong key fails HERE, not lazily
    conn.query_row("SELECT count(*) FROM sqlite_master", [], |_| Ok(()))?;
    Ok(conn)
}

#[test]
fn db_file_is_encrypted_at_rest() {
    let dir = tempfile::tempdir().expect("tmp");
    let path = dir.path().join("enc.db");
    let key = "test-key-0123456789abcdef0123456789abcdef";

    {
        let conn = open_with_key(&path, key).expect("open with key");
        // NOTE: rusqlite's Connection::execute steps only the FIRST statement
        // of a multi-statement string — so CREATE and INSERT must be separate
        // calls, or the row never lands and the read-back below fails with
        // QueryReturnedNoRows.
        conn.execute("CREATE TABLE t (x TEXT)", [])
            .expect("create");
        conn.execute("INSERT INTO t VALUES ('secret-student-name')", [])
            .expect("insert");
    }

    // 1. the file on disk must NOT contain the plaintext
    let raw = std::fs::read(&path).expect("read db file");
    let raw_str = raw.iter().map(|b| *b as char).collect::<String>();
    assert!(
        !raw_str.contains("secret-student-name"),
        "plaintext found in the database file — encryption did not engage"
    );
    // SQLCipher files don't start with SQLite's magic header
    assert!(
        !raw.starts_with(b"SQLite format 3"),
        "file still has the plaintext SQLite header — encryption did not engage"
    );

    // 2. the right key reads it back
    let conn = open_with_key(&path, key).expect("reopen with the right key");
    let value: String = conn
        .query_row("SELECT x FROM t LIMIT 1", [], |r| r.get(0))
        .expect("read with key");
    assert_eq!(value, "secret-student-name");

    // 3. the wrong key fails the catalog probe
    let wrong = open_with_key(&path, "wrong-key-ffffffffffffffffffffffff");
    assert!(
        wrong.is_err(),
        "a wrong key opened the database — it is not encrypted"
    );
}
