import { describe, expect, it } from "vitest";

import { fmtDate, fmtDateTime } from "./date";

describe("fmtDate / fmtDateTime (dd/mm/yyyy everywhere)", () => {
  it("formats date-only strings as local calendar dates, never shifting a day", () => {
    expect(fmtDate("2026-01-05")).toBe("05/01/2026");
    expect(fmtDate("2026-12-21")).toBe("21/12/2026");
  });

  it("formats Date objects without a timezone dependency", () => {
    expect(fmtDate(new Date(2026, 0, 5))).toBe("05/01/2026");
    expect(fmtDate(new Date(2000, 11, 31))).toBe("31/12/2000");
  });

  it("returns '' for missing and unparseable input", () => {
    expect(fmtDate(null)).toBe("");
    expect(fmtDate(undefined)).toBe("");
    expect(fmtDate("")).toBe("");
    expect(fmtDate("not a date")).toBe("");
  });

  it("formats date+time as dd/mm/yyyy hh:mm (24h)", () => {
    expect(fmtDateTime(new Date(2026, 0, 5, 14, 30))).toBe("05/01/2026 14:30");
    expect(fmtDateTime("2026-01-05")).toBe("05/01/2026 00:00");
    expect(fmtDateTime(null)).toBe("");
  });
});
