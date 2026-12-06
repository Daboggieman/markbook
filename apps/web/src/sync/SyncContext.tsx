/**
 * The sync provider (Phase 7): arms the SyncEngine inside the Tauri desktop
 * shell; on the plain web it is a passthrough (engine null, always online).
 *
 * The score sheet consults this for its data source and save path:
 *   online (or web)  → the API, as in Phase 6
 *   offline desktop  → the local store's cache for reads, the op queue for
 *                      saves; syncNow() on reconnect settles the queue
 *
 * The online-only gates (workflow transitions, reports) read `online` —
 * §11: offline is limited to entering CA scores.
 */
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import { SyncEngine } from "./engine";
import { openapiSyncApi } from "./openapi-api";
import { MemoryStore } from "./memory-store";
import type { LocalStore } from "./store";
import type { SyncReport } from "./types";
import { isOnline, isTauri } from "../platform/tauri";

export interface SyncState {
  /** null on the plain web — no local store, no queue, no offline mode. */
  engine: SyncEngine | null;
  online: boolean;
  lastReport: SyncReport | null;
  /** Bumped after every settled sync — queries re-run on it. */
  version: number;
  syncNow: () => Promise<void>;
}

const defaultState: SyncState = {
  engine: null,
  online: true,
  lastReport: null,
  version: 0,
  syncNow: async () => {},
};

const SyncContext = createContext<SyncState>(defaultState);

export function SyncProvider({ children }: { children: ReactNode }) {
  const [online, setOnline] = useState(() => isOnline());
  const [lastReport, setLastReport] = useState<SyncReport | null>(null);
  const [version, setVersion] = useState(0);
  // The desktop's store opens ASYNC (the SQLite file + schema); the web has
  // none. Dynamic import keeps the Tauri plugin out of the browser bundle.
  const [store, setStore] = useState<LocalStore | null>(null);
  useEffect(() => {
    if (!isTauri()) return;
    let alive = true;
    void (async () => {
      const { SqliteStore } = await import("./sqlite-store");
      const opened = await SqliteStore.open();
      if (alive) setStore(opened);
    })();
    return () => {
      alive = false;
    };
  }, []);

  const engine = useMemo(
    () => (store ? new SyncEngine(store, openapiSyncApi) : null),
    [store],
  );

  useEffect(() => {
    if (!engine) return; // the plain web: nothing to arm
    const goOnline = () => setOnline(true);
    const goOffline = () => setOnline(false);
    window.addEventListener("online", goOnline);
    window.addEventListener("offline", goOffline);
    // bootstrap the local cache once, at arm-time
    void engine.bootstrap();
    return () => {
      window.removeEventListener("online", goOnline);
      window.removeEventListener("offline", goOffline);
    };
  }, [engine]);

  const syncNow = useCallback(async () => {
    if (!engine) return;
    const report = await engine.syncNow();
    setLastReport(report);
    setVersion((v) => v + 1);
  }, [engine]);

  // the reconnect sync: offline edits settle as soon as the network returns
  useEffect(() => {
    if (!engine || !online) return;
    void syncNow();
  }, [online, engine, syncNow]);

  const value = useMemo<SyncState>(
    () => ({ engine, online, lastReport, version, syncNow }),
    [engine, online, lastReport, version, syncNow],
  );
  return <SyncContext.Provider value={value}>{children}</SyncContext.Provider>;
}

export function useSync(): SyncState {
  return useContext(SyncContext);
}
