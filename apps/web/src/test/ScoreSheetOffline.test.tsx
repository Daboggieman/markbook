/**
 * The score sheet's OFFLINE branch (Phase 7, §11 from the client side; E4
 * moves the grid to the x-data-spreadsheet widget): with the sync engine
 * armed and the network down, the sheet reads the local cache into the
 * widget, saves become queued ops (never a PUT), and the workflow
 * transitions — online-only — are disabled.
 */
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter, Route, Routes } from "react-router";

import type { components } from "@markbook/api-client";

import { api } from "../api/client";
import { AuthContext, type AuthState } from "../auth/AuthContext";
import { ScoreSheetPage } from "../pages/ScoreSheetPage";
import type { SyncEngine } from "../sync/engine";
import { useSync, type SyncState } from "../sync/SyncContext";

type Sheet = components["schemas"]["ScoreSheetResponse"];
type Profile = components["schemas"]["UserProfileResponse"];

vi.mock("../api/client", () => ({
  api: { GET: vi.fn(), PUT: vi.fn(), POST: vi.fn() },
}));

vi.mock("../sync/SyncContext", () => ({
  useSync: vi.fn(),
  SyncProvider: ({ children }: { children: React.ReactNode }) => children,
}));

interface FakeWidget {
  data: Record<string, any> | null;
  loadData: (d: unknown) => FakeWidget;
  change: (cb: (json: unknown) => void) => FakeWidget;
  cell: (ri: number, ci: number, sheetIndex?: number) => { text?: string } | null;
  deleteSheet: () => void;
  __emit: () => void;
}

const xs = vi.hoisted(() => {
  const state: { widget: FakeWidget | null; opts: Record<string, unknown> | null } = {
    widget: null,
    opts: null,
  };
  function make(): FakeWidget {
    let data: Record<string, any> | null = null;
    const handlers: Array<(json: unknown) => void> = [];
    const widget: FakeWidget = {
      data,
      loadData(d) {
        data = d as Record<string, any>;
        widget.data = data;
        return widget;
      },
      change(cb) {
        handlers.push(cb);
        return widget;
      },
      cell(ri, ci) {
        return data?.rows?.[ri]?.cells?.[ci] ?? null;
      },
      deleteSheet: () => undefined,
      __emit: () => handlers.slice().forEach((h) => h({})),
    } as FakeWidget;
    return widget;
  }
  return { state, make };
});

vi.mock("x-data-spreadsheet/dist/xspreadsheet.js", () => ({
  default: (_el: unknown, opts: unknown) => {
    xs.state.opts = (opts ?? {}) as Record<string, unknown>;
    const w = xs.make();
    xs.state.widget = w;
    return w;
  },
}));

const mockedGet = vi.mocked(api.GET);
const mockedUseSync = vi.mocked(useSync);

const SE_A = "00000000-0000-7000-8000-0000000000a1";
const ASSESSMENT_ID = "00000000-0000-7000-8000-0000000000b1";

const CACHED_SHEET = {
  assessment_id: ASSESSMENT_ID,
  workflow_state: "draft",
  template_definition: {
    components: [
      { key: "CA1", label: "First CA", max_score: "10" },
      { key: "Exam", label: "Exam", max_score: "60" },
    ],
  },
  rows: [
    {
      subject_enrolment_id: SE_A,
      student_id: "00000000-0000-7000-8000-0000000000c1",
      student_name: "Ada Obi",
      admission_no: null,
      scores: {
        CA1: { component_key: "CA1", status: "entered", value: "8.00", version: 3 },
      },
    },
  ],
};

function fakeEngine(overrides: Partial<SyncEngine> = {}) {
  return {
    cachedAssessments: vi.fn(async () => [CACHED_SHEET]),
    queueEdit: vi.fn(async (edit: unknown) => edit),
    syncNow: vi.fn(async () => ({
      pushed: 0,
      applied: 0,
      duplicates: 0,
      conflicts: [],
      rejected: [],
      pulled: 0,
      wiped: false,
    })),
    ...overrides,
  } as unknown as SyncEngine;
}

function renderOffline(engine: SyncEngine) {
  const sync: SyncState = {
    engine,
    online: false,
    lastReport: null,
    version: 0,
    syncNow: async () => {},
  };
  mockedUseSync.mockReturnValue(sync);
  const auth: AuthState = {
    profile: {
      user_id: "00000000-0000-7000-8000-0000000000aa",
      school_id: "00000000-0000-7000-8000-0000000000aa",
      email: "t@x.local",
      username: "teacher",
      is_super_admin: false,
      roles: [],
      effective_permissions: [
        { code: "assessments.view", scope_type: "school" },
        { code: "scores.enter", scope_type: "assigned" },
        { code: "scores.submit", scope_type: "school" },
      ],
    } as Profile,
    booting: false,
    login: async () => {},
    logout: async () => {},
  };
  render(
    <MemoryRouter initialEntries={[`/assessments/${ASSESSMENT_ID}/sheet`]}>
      <AuthContext.Provider value={auth}>
        <Routes>
          {/* the route MUST be declared for useParams to see the id — the
              online tests never needed it because their GET mock ignores it */}
          <Route path="/assessments/:assessmentId/sheet" element={<ScoreSheetPage />} />
        </Routes>
      </AuthContext.Provider>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  xs.state.widget = null;
  xs.state.opts = null;
  // the API must never be touched in offline mode
  mockedGet.mockRejectedValue(new Error("offline: the API must not be called"));
});

describe("ScoreSheetPage offline", () => {
  it("seeds the widget from the local cache, not the API", async () => {
    renderOffline(fakeEngine());
    await waitFor(() => expect(xs.state.widget).not.toBeNull());
    const d = xs.state.widget!.data!;
    // Ada is row 1; her cached "8.00" rounds to text "8".
    expect(d.rows[1].cells[1].text).toBe("8");
    expect(xs.state.opts!.mode).toBe("edit");
    expect(mockedGet).not.toHaveBeenCalled();
  });

  it("queues edits instead of PUTting, and says so", async () => {
    const engine = fakeEngine();
    renderOffline(engine);
    await waitFor(() => expect(xs.state.widget).not.toBeNull());
    const cell = xs.state.widget!.cell(1, 1, 0)!;
    cell.text = "9";
    xs.state.widget!.__emit();
    await userEvent.click(await screen.findByRole("button", { name: "Queue 1 change" }));
    await waitFor(() => expect(engine.queueEdit).toHaveBeenCalled());
    const edit = vi.mocked(engine.queueEdit).mock.calls[0]![0] as {
      componentKey: string;
      value: string;
      baseVersion: number;
    };
    expect(edit.componentKey).toBe("CA1");
    expect(edit.value).toBe("9");
    expect(edit.baseVersion).toBe(3); // the cache's version is the base
    expect(await screen.findByRole("status")).toHaveTextContent("queued");
  });

  it("disables the workflow transitions offline (online-only, §11)", async () => {
    renderOffline(fakeEngine());
    const submit = await screen.findByRole("button", { name: "Submit for review" });
    expect(submit).toHaveProperty("disabled", true);
  });
});
