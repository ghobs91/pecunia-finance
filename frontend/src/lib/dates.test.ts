import { describe, expect, it } from "vitest";
import { isCompleteMonth, resolvePreset } from "@/lib/dates";

const TODAY = new Date(2026, 7, 15); // Aug 15, 2026

describe("date presets", () => {
  it("resolves this_month", () => {
    expect(resolvePreset("this_month", TODAY)).toEqual({ start: "2026-08-01", end: "2026-08-15" });
  });

  it("resolves last_month as a complete month", () => {
    expect(resolvePreset("last_month", TODAY)).toEqual({ start: "2026-07-01", end: "2026-07-31" });
  });

  it("resolves last_3_months", () => {
    const r = resolvePreset("last_3_months", TODAY);
    expect(r.start).toBe("2026-06-01");
    expect(r.end).toBe("2026-08-15");
  });

  it("resolves ytd", () => {
    expect(resolvePreset("ytd", TODAY)).toEqual({ start: "2026-01-01", end: "2026-08-15" });
  });

  it("resolves last_12_months spanning a year boundary", () => {
    const r = resolvePreset("last_12_months", new Date(2026, 1, 10));
    expect(r.start).toBe("2025-03-01");
    expect(r.end).toBe("2026-02-10");
  });
});

describe("isCompleteMonth", () => {
  it("detects complete months", () => {
    expect(isCompleteMonth({ start: "2026-01-01", end: "2026-01-31" })).toBe(true);
    expect(isCompleteMonth({ start: "2026-01-01", end: "2026-01-15" })).toBe(false);
    expect(isCompleteMonth({ start: "2026-01-15", end: "2026-02-15" })).toBe(false);
  });
});
