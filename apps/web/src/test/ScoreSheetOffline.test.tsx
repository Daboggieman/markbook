/**
 * The score sheet's OFFLINE branch (Phase 7, §11 from the client side):
 * with the sync engine armed and the network down, the sheet reads the
 * local cache, saves become queued ops (never a PUT), and the workflow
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
  // the API must never be touched in offline mode
  mockedGet.mockRejectedValue(new Error("offline: the API must not be called"));
});

describe("ScoreSheetPage offline", () => {
  it("renders the sheet from the local cache, not the API", async () => {
    renderOffline(fakeEngine());
    expect(await screen.findByRole("cell", { name: "Ada Obi" })).toBeTruthy();
    const adaCA1 = screen.getByLabelText("Ada Obi First CA") as HTMLInputElement;
    expect(adaCA1.value).toBe("8"); // from the cache's 8.00
    expect(mockedGet).not.toHaveBeenCalled();
  });

  it("queues edits instead of PUTting, and says so", async () => {
    const engine = fakeEngine();
    renderOffline(engine);
    const ca1 = await screen.findByLabelText("Ada Obi First CA");
    const user = userEvent.setup();
    await user.clear(ca1);
    await user.type(ca1, "9");

    await user.click(screen.getByRole("button", { name: "Queue 1 change" }));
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
