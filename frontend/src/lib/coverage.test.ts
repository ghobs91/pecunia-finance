import { describe, expect, it } from "vitest";
import { summarizeCoverage } from "./coverage";

const yearRange = {
  coverage_start: "2026-06-01",
  coverage_end: "2026-11-25",
  months_in_range: 12,
  months_with_data: 6,
  months_with_income: 4,
  income_starts: "2026-08-20",
  missing_months: ["2026-01"],
};

describe("summarizeCoverage", () => {
  it("flags a year range over partial history and reports income per earned month", () => {
    const summary = summarizeCoverage(yearRange, 93649.58);
    expect(summary.partial).toBe(true);
    expect(summary.monthsMissing).toBe(6);
    expect(summary.incomePerMonthWithIncome).toBeCloseTo(93649.58 / 4, 2);
    expect(summary.headline).toContain("6 of 12 months");
    expect(summary.headline).toContain("income appears in 4 months");
  });

  it("stays silent when the range is fully covered", () => {
    const summary = summarizeCoverage({ ...yearRange, months_in_range: 6, months_with_data: 6 }, 20000);
    expect(summary.partial).toBe(false);
    expect(summary.headline).toBeNull();
    expect(summary.incomePerMonthWithIncome).toBeNull();
  });

  it("handles a household with no coverage fields at all", () => {
    const summary = summarizeCoverage(undefined, 0);
    expect(summary.partial).toBe(false);
    expect(summary.headline).toBeNull();
  });

  it("does not divide by zero when the range has data but no income", () => {
    const summary = summarizeCoverage({ ...yearRange, months_with_income: 0 }, 0);
    expect(summary.partial).toBe(true);
    expect(summary.incomePerMonthWithIncome).toBeNull();
    expect(summary.headline).toContain("no income recorded");
  });
});
