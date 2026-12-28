import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { components } from "@markbook/api-client";

import { api } from "../api/client";
import type { Profile } from "../api/auth";
import { AuthContext, type AuthState } from "../auth/AuthContext";
import { StudentDetailPage } from "../pages/StudentDetailPage";

type Student = components["schemas"]["StudentResponse"];
type StudentDocument = components["schemas"]["StudentDocumentItem"];

vi.mock("../api/client", () => ({
  api: { GET: vi.fn(), POST: vi.fn(), DELETE: vi.fn() },
  tokens: { access: null, refresh: null, clear: vi.fn() },
  API_BASE_URL: "http://test",
  newIdempotencyKey: () => "test-key",
}));

const mockedGet = vi.mocked(api.GET);
const mockedPost = vi.mocked(api.POST);
const mockedDelete = vi.mocked(api.DELETE);

const S1 = "00000000-0000-7000-8000-0000000000a1";
const D1 = "00000000-0000-7000-8000-0000000000d1";

const okResponse = { error: undefined, response: new Response() };

function profileWith(perms: [string, string][]): Profile {
  return {
    user_id: "00000000-0000-7000-8000-0000000000aa",
    school_id: "00000000-0000-7000-8000-0000000000aa",
    email: "t@x.local",
    username: "admin",
    is_super_admin: false,
    roles: [],
    effective_permissions: perms.map(([code, scope_type]) => ({ code, scope_type })),
  } as Profile;
}

const baseAuth = (profile: Profile | null): AuthState => ({
  profile,
  booting: false,
  login: async () => {},
  logout: async () => {},
});

function renderDetail(perms: [string, string][]) {
  return render(
    <MemoryRouter initialEntries={[`/students/${S1}`]}>
      <AuthContext.Provider value={baseAuth(profileWith(perms))}>
        <Routes>
          <Route path="/students/:studentId" element={<StudentDetailPage />} />
        </Routes>
      </AuthContext.Provider>
    </MemoryRouter>,
  );
}

function mockGets(
  student: Student,
  docs: StudentDocument[] = [],
  getCalls = { student: 0, docs: 0 },
) {
  // openapi-fetch hands api.GET the route TEMPLATE (it resolves the URL
  // internally before calling fetch), so the mocks match on the template.
  mockedGet.mockImplementation((path: never, opts?: never) => {
    const p = path as string;
    if (p === "/api/v1/students/{student_id}") {
      getCalls.student += 1;
      expect(opts).toMatchObject({ params: { path: { student_id: S1 } } });
      return Promise.resolve({ data: student, ...okResponse } as never);
    }
    if (p === "/api/v1/students/{student_id}/documents") {
      getCalls.docs += 1;
      return Promise.resolve({ data: docs, ...okResponse } as never);
    }
    return Promise.reject(new Error(`unexpected GET ${p} ${JSON.stringify(opts)}`));
  });
  return getCalls;
}

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
});

describe("StudentDetailPage", () => {
  it("refuses without the view_details capability and never calls the API", () => {
    renderDetail([["students.view", "school"]]);
    expect(screen.getByRole("alert")).toHaveTextContent("do not have permission");
    expect(mockedGet).not.toHaveBeenCalled();
  });

  it("renders the record and the document list with a download link", async () => {
    const getCalls = mockGets(
      {
        id: S1,
        school_id: "00000000-0000-7000-8000-0000000000aa",
        admission_no: "ADM-1",
        first_name: "Adaeze",
        last_name: "Okafor",
        sex: "f",
        dob: "2026-01-05",
        status: "active",
        version: 1,
        created_at: "2026-01-01T00:00:00Z",
        updated_at: "2026-01-01T00:00:00Z",
      } as Student,
      [
        {
          id: D1,
          kind: "document",
          file_name: "report.pdf",
          description: "Term 1 report",
          mime_type: "application/pdf",
          size_bytes: 2048,
          checksum: "abc",
          created_at: "2026-01-01T00:00:00Z",
          download_url: "https://example.invalid/report.pdf?sig=1",
        } as StudentDocument,
      ],
    );
    renderDetail([
      ["students.view", "school"],
      ["students.view_details", "school"],
      ["students.edit", "school"],
    ]);

    expect(await screen.findByText("Adaeze Okafor")).toBeTruthy();
    expect(screen.getByText("ADM-1")).toBeTruthy();
    expect(await screen.findByRole("link", { name: "Download" })).toHaveAttribute(
      "href",
      "https://example.invalid/report.pdf?sig=1",
    );
    expect(screen.getByText("report.pdf")).toBeTruthy();
    expect(screen.getByRole("link", { name: "← Students" })).toBeTruthy();
    expect(getCalls.student).toBe(1);
    expect(getCalls.docs).toBe(1);
  });

  it("uploads a selected file as multipart with kind and description", async () => {
    mockGets(
      {
        id: S1,
        school_id: "00000000-0000-7000-8000-0000000000aa",
        admission_no: "ADM-1",
        first_name: "Adaeze",
        last_name: "Okafor",
        sex: "f",
        dob: "2026-01-05",
        status: "active",
        version: 1,
        created_at: "2026-01-01T00:00:00Z",
        updated_at: "2026-01-01T00:00:00Z",
      } as Student,
    );
    mockedPost.mockResolvedValue({
      data: { document_id: D1, checksum: "abc", size_bytes: 100 },
      ...okResponse,
    } as never);

    renderDetail([
      ["students.view", "school"],
      ["students.view_details", "school"],
      ["students.edit", "school"],
    ]);
    await screen.findByText("Adaeze Okafor");

    const file = new File(["%PDF-1.4"], "report.pdf", { type: "application/pdf" });
    await userEvent.upload(screen.getByLabelText("File"), file);
    await userEvent.selectOptions(screen.getByLabelText("Kind"), "passport");
    await userEvent.type(screen.getByLabelText("Description"), "Passport photo");

    await userEvent.click(screen.getByRole("button", { name: "Upload" }));

    await waitFor(() => {
      expect(mockedPost).toHaveBeenCalledWith(
        "/api/v1/students/{student_id}/documents",
        expect.objectContaining({
          params: {
            header: { "Idempotency-Key": "test-key" },
            path: { student_id: S1 },
          },
        }),
      );
    });
    const [, { body }] = mockedPost.mock.calls[0] as unknown as [
      string,
      { params: unknown; body: FormData },
    ];
    expect(body.get("kind")).toBe("passport");
    expect(body.get("description")).toBe("Passport photo");
    // The handler's own file object carries the name — jsdom's FormData(form)
    // does not serialise file inputs to the body, so the name is asserted here
    // through the success line the handler renders from it.
    expect(await screen.findByText("Uploaded report.pdf")).toBeTruthy();
  });

  it("deletes a document and reloads the list", async () => {
    const getCalls = mockGets(
      {
        id: S1,
        school_id: "00000000-0000-7000-8000-0000000000aa",
        admission_no: "ADM-1",
        first_name: "Adaeze",
        last_name: "Okafor",
        sex: "f",
        dob: "2026-01-05",
        status: "active",
        version: 1,
        created_at: "2026-01-01T00:00:00Z",
        updated_at: "2026-01-01T00:00:00Z",
      } as Student,
      [
        {
          id: D1,
          kind: "document",
          file_name: "report.pdf",
          description: null,
          mime_type: "application/pdf",
          size_bytes: 100,
          checksum: "abc",
          created_at: "2026-01-01T00:00:00Z",
          download_url: "https://example.invalid/report.pdf?sig=1",
        } as StudentDocument,
      ],
    );
    mockedDelete.mockResolvedValue({ data: undefined, ...okResponse } as never);

    renderDetail([
      ["students.view", "school"],
      ["students.view_details", "school"],
      ["students.edit", "school"],
    ]);
    await screen.findByRole("button", { name: "Delete" });
    await userEvent.click(screen.getByRole("button", { name: "Delete" }));

    await waitFor(() => {
      expect(mockedDelete).toHaveBeenCalledWith(
        "/api/v1/students/{student_id}/documents/{document_id}",
        expect.objectContaining({
          params: { path: { student_id: S1, document_id: D1 } },
        }),
      );
    });
    await waitFor(() => expect(getCalls.docs).toBeGreaterThanOrEqual(2));
  });

  it("offers Unarchive on an archived record and POSTs the version", async () => {
    mockGets(
      {
        id: S1,
        school_id: "00000000-0000-7000-8000-0000000000aa",
        admission_no: "ADM-1",
        first_name: "Adaeze",
        last_name: "Okafor",
        sex: "f",
        dob: "2026-01-05",
        status: "archived",
        version: 2,
        created_at: "2026-01-01T00:00:00Z",
        updated_at: "2026-01-01T00:00:00Z",
      } as Student,
    );
    mockedPost.mockResolvedValue({
      data: { id: S1, status: "active" },
      ...okResponse,
    } as never);

    renderDetail([
      ["students.view", "school"],
      ["students.view_details", "school"],
      ["students.edit", "school"],
    ]);
    const unarchive = await screen.findByRole("button", { name: "Unarchive" });
    await userEvent.click(unarchive);

    await waitFor(() => {
      expect(mockedPost).toHaveBeenCalledWith(
        "/api/v1/students/{student_id}/unarchive",
        expect.objectContaining({
          body: { version: 2 },
        }),
      );
    });
  });

  it("shows the latest passport photo top-right (owner brief A1)", async () => {
    mockGets(
      {
        id: S1,
        school_id: "00000000-0000-7000-8000-0000000000aa",
        admission_no: "ADM-1",
        first_name: "Adaeze",
        last_name: "Okafor",
        sex: "f",
        dob: "2026-01-05",
        status: "active",
        version: 1,
        created_at: "2026-01-01T00:00:00Z",
        updated_at: "2026-01-01T00:00:00Z",
      } as Student,
      [
        {
          id: D1,
          kind: "document",
          file_name: "report.pdf",
          description: null,
          mime_type: "application/pdf",
          size_bytes: 100,
          checksum: "abc",
          created_at: "2026-01-01T00:00:00Z",
          download_url: "https://example.invalid/report.pdf?sig=1",
        } as StudentDocument,
        {
          id: "00000000-0000-7000-8000-0000000000d2",
          kind: "passport",
          file_name: "passport.jpg",
          description: null,
          mime_type: "image/jpeg",
          size_bytes: 2048,
          checksum: "def",
          created_at: "2026-02-01T00:00:00Z",
          download_url: "https://example.invalid/passport.jpg?sig=2",
        } as StudentDocument,
        {
          id: "00000000-0000-7000-8000-0000000000d3",
          kind: "passport",
          file_name: "old-passport.jpg",
          description: null,
          mime_type: "image/jpeg",
          size_bytes: 1024,
          checksum: "ghi",
          created_at: "2025-12-01T00:00:00Z",
          download_url: "https://example.invalid/old.jpg?sig=3",
        } as StudentDocument,
      ],
    );
    renderDetail([
      ["students.view", "school"],
      ["students.view_details", "school"],
      ["students.edit", "school"],
    ]);

    await screen.findByText("Adaeze Okafor");
    const photo = (await screen.findByAltText(
      "Adaeze Okafor passport photo",
    )) as HTMLImageElement;
    expect(photo.className).toContain("passport-photo");
    // Latest passport wins over the older one.
    expect(photo.src).toBe("https://example.invalid/passport.jpg?sig=2");
    expect(screen.queryByText(/No passport yet/)).toBeNull();
  });

  it("hints to add a passport when none exists and the user can edit (A1)", async () => {
    mockGets(
      {
        id: S1,
        school_id: "00000000-0000-7000-8000-0000000000aa",
        admission_no: "ADM-1",
        first_name: "Adaeze",
        last_name: "Okafor",
        sex: "f",
        dob: "2026-01-05",
        status: "active",
        version: 1,
        created_at: "2026-01-01T00:00:00Z",
        updated_at: "2026-01-01T00:00:00Z",
      } as Student,
    );
    renderDetail([
      ["students.view", "school"],
      ["students.view_details", "school"],
      ["students.edit", "school"],
    ]);

    expect(
      await screen.findByText(/No passport yet — add one below/),
    ).toBeTruthy();
    expect(screen.queryByAltText(/passport photo/)).toBeNull();
  });
});
