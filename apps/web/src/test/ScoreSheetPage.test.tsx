import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router";

import type { components } from "@markbook/api-client";

import { api } from "../api/client";
import { AuthContext, type AuthState } from "../auth/AuthContext";
import { ScoreSheetPage } from "../pages/ScoreSheetPage";

type Sheet = components["schemas"]["ScoreSheetResponse"];
type Profile = components["schemas"]["UserProfileResponse"];

interface FakeCell {
  text?: string;
  style?: number;
}
interface FakeWidget {
  data: Record<string, any> | null;
  loadData: (d: unknown) => FakeWidget;
  change: (cb: (json: unknown) => void) => FakeWidget;
  cell: (ri: number, ci: number, sheetIndex?: number) => FakeCell | null;
  cellText: (...args: unknown[]) => FakeWidget;
  getData: () => unknown[];
  reRender: () => FakeWidget;
  deleteSheet: () => void;
  __emit: () => void;
}

vi.mock("../api/client", () => ({
  api: { GET: vi.fn(), PUT: vi.fn(), POST: vi.fn() },
}));

// The x-data-spreadsheet UMD is stubbed (jsdom has no canvas; the widget
// itself is not under test). The fake records mount opts + seeded data and
// lets tests drive the page through the library's `change` event.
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
        const rows = data?.rows;
        return (rows?.[ri]?.cells?.[ci] as FakeCell | undefined) ?? null;
      },
      cellText: () => widget,
      getData: () => (data ? [data] : []),
      reRender: () => widget,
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
const mockedPut = vi.mocked(api.PUT);

const SE_A = "00000000-0000-7000-8000-0000000000a1";
const SE_B = "00000000-0000-7000-8000-0000000000a2";

function sheet(overrides: Partial<Sheet> = {}): Sheet {
  return {
    assessment_id: "00000000-0000-7000-8000-0000000000b1",
    workflow_state: "draft",
    components: [
      { key: "CA1", label: "First CA", max_score: "10", weight: "10", required: true },
      { key: "Exam", label: "Exam", max_score: "60", weight: "60", required: true },
    ],
    rows: [
      {
        subject_enrolment_id: SE_A,
        student_id: "00000000-0000-7000-8000-0000000000c1",
        student_name: "Ada Obi",
        admission_no: null,
        scores: {},
      },
      {
        subject_enrolment_id: SE_B,
        student_id: "00000000-0000-7000-8000-0000000000c2",
        student_name: "Bayo Musa",
        admission_no: null,
        scores: {
          CA1: { id: "00000000-0000-7000-8000-0000000000d1", status: "entered", value: "8", version: 3 },
        },
      },
    ],
    ...overrides,
  } as Sheet;
}

function renderSheet(perms: [string, string][] = [["assessments.view", "school"], ["scores.enter", "school"]]) {
  const auth: AuthState = {
    profile: {
      user_id: "00000000-0000-7000-8000-0000000000aa",
      school_id: "00000000-0000-7000-8000-0000000000aa",
      email: "t@x.local",
      username: "teacher",
      is_super_admin: false,
      roles: [],
      effective_permissions: perms.map(([code, scope_type]) => ({ code, scope_type })),
    } as Profile,
    booting: false,
    login: async () => {},
    logout: async () => {},
  };
  return render(
    <MemoryRouter initialEntries={["/assessments/x/sheet"]}>
      <AuthContext.Provider value={auth}>
        <ScoreSheetPage />
      </AuthContext.Provider>
    </MemoryRouter>,
  );
}

function getReturns(s: Sheet, error?: unknown) {
  mockedGet.mockResolvedValue({
    data: error ? undefined : s,
    error,
    response: new Response(),
  } as never);
}

const okPut = () =>
  mockedPut.mockResolvedValue({ data: { updated: 1 }, error: undefined, response: new Response() } as never);

/** Drive one cell edit as the widget would: mutate the cell's text, fire change. */
async function editCell(ri: number, ci: number, text: string) {
  await waitFor(() => expect(xs.state.widget).not.toBeNull());
  const cell = xs.state.widget!.cell(ri, ci, 0)!;
  cell.text = text;
  xs.state.widget!.__emit();
  await waitFor(() => expect(screen.getByRole("button", { name: /Save 1 change/ })).toBeTruthy());
}

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  xs.state.widget = null;
  xs.state.opts = null;
});

describe("ScoreSheetPage (Excel widget, E4)", () => {
  it("seeds the widget data: frozen header, roster, values and style table", async () => {
    getReturns(sheet());
    renderSheet();
    await waitFor(() => expect(xs.state.widget).not.toBeNull());

    const d = xs.state.widget!.data!;
    expect(d.freeze).toBe("B2");
    // styles: header, missing, absent, exempt, over-max
    expect(d.styles.length).toBe(5);
    expect(d.rows[0].cells[0].text).toBe("Student");
    expect(d.rows[0].cells[1].text).toBe("First CA /10");
    expect(d.rows[0].cells[2].text).toBe("Exam /60");
    // Ada is row 1 (both empty), Bayo row 2 with the committed "8".
    expect(d.rows[1].cells[1].text).toBe("");
    expect(d.rows[2].cells[1].text).toBe("8");
    expect(d.rows[2].cells[1].style).toBeUndefined();
    expect(xs.state.opts!.mode).toBe("edit");
  });

  it("maps m/a/e status cells to letters with their style at seed", async () => {
    getReturns(
      sheet({
        rows: [
          {
            subject_enrolment_id: SE_A,
            student_id: "00000000-0000-7000-8000-0000000000c1",
            student_name: "Ada Obi",
            admission_no: null,
            scores: {
              CA1: { id: "00000000-0000-7000-8000-0000000000d1", status: "missing", value: null, version: 1 },
              Exam: { id: "00000000-0000-7000-8000-0000000000d2", status: "exempt", value: null, version: 1 },
            },
          },
        ],
      }),
    );
    renderSheet();
    await waitFor(() => expect(xs.state.widget).not.toBeNull());
    const d = xs.state.widget!.data!;
    expect(d.rows[1].cells[1].text).toBe("m");
    expect(d.rows[1].cells[1].style).toBe(1); // STYLE_MISSING
    expect(d.rows[1].cells[2].text).toBe("e");
    expect(d.rows[1].cells[2].style).toBe(3); // STYLE_EXEMPT
  });

  it("sends an edited cell with the sheet's base_version and skips no-ops", async () => {
    getReturns(sheet());
    okPut();
    renderSheet();
    // Ada Exam = row 1, col 2.
    await editCell(1, 2, "48");
    await userEvent.click(screen.getByRole("button", { name: /Save 1 change/ }));
    await waitFor(() =>
      expect(mockedPut).toHaveBeenCalledWith("/api/v1/assessments/{assessment_id}/scores", {
        params: { path: { assessment_id: sheet().assessment_id } },
        body: {
          rows: [
            {
              subject_enrolment_id: SE_A,
              component_key: "Exam",
              status: "entered",
              value: 48,
              base_version: null,
            },
          ],
        },
      }),
    );
  });

  it("a letter sets the status with a null value (m → missing)", async () => {
    getReturns(sheet());
    okPut();
    renderSheet();
    await editCell(1, 1, "m"); // Ada CA1
    await userEvent.click(screen.getByRole("button", { name: /Save 1 change/ }));
    await waitFor(() =>
      expect(mockedPut).toHaveBeenCalledWith(
        "/api/v1/assessments/{assessment_id}/scores",
        expect.objectContaining({
          body: {
            rows: [
              { subject_enrolment_id: SE_A, component_key: "CA1", status: "missing", value: null, base_version: null },
            ],
          },
        }),
      ),
    );
  });

  it("a VERSION_CONFLICT opens the conflict dialog instead of erroring away", async () => {
    getReturns(sheet());
    mockedPut.mockResolvedValue({
      data: undefined,
      error: {
        type: "about:blank",
        title: "Conflict",
        status: 409,
        code: "VERSION_CONFLICT",
        detail: "Cell was changed by someone else",
      },
      response: new Response(),
    } as never);
    renderSheet();
    await editCell(1, 2, "48");
    await userEvent.click(screen.getByRole("button", { name: /Save 1 change/ }));
    const dialog = await screen.findByRole("alertdialog", { name: "Sheet changed" });
    expect(dialog.textContent).toContain("changed after you loaded it");
  });

  it("frozen states mount the widget read-only and hide save", async () => {
    getReturns(sheet({ workflow_state: "submitted" }));
    renderSheet();
    await waitFor(() => expect(xs.state.widget).not.toBeNull());
    expect(xs.state.opts!.mode).toBe("read");
    expect(screen.queryByRole("button", { name: /Save/ })).toBeNull();
  });

  it("flags an over-max value and refuses to save it", async () => {
    getReturns(sheet());
    renderSheet();
    const save = (await screen.findByRole("button", { name: /Save 0 changes/ })) as HTMLButtonElement;
    const cell = xs.state.widget!.cell(1, 2, 0)!;
    cell.text = "70"; // Exam max 60
    xs.state.widget!.__emit();
    await waitFor(() => expect((screen.getByRole("button", { name: /Save 1 change/ }) as HTMLButtonElement).disabled).toBe(true));
    expect(mockedPut).not.toHaveBeenCalled();
  });
});

