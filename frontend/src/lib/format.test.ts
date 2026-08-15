import { describe, expect, it } from "vitest";
import { fmtMoney, fmtMonthShort, fmtPct, fmtPctPoints, fmtSigned, signClass } from "@/lib/format";

describe("format", () => {
  it("formats money", () => {
    expect(fmtMoney(1234.5)).toBe("$1,234.50");
    expect(fmtMoney(-42)).toBe("-$42.00");
    expect(fmtMoney(null)).toBe("—");
    expect(fmtMoney(undefined)).toBe("—");
    expect(fmtMoney(NaN)).toBe("—");
  });

  it("formats signed values", () => {
    expect(fmtSigned(-3200)).toBe("-$3,200.00");
    expect(fmtSigned(3200)).toBe("$3,200.00");
  });

  it("formats percentages", () => {
    expect(fmtPct(0.253)).toBe("25.3%");
    expect(fmtPct(null)).toBe("—");
    expect(fmtPctPoints(0.07)).toBe("+7.0 pp");
    expect(fmtPctPoints(-0.02)).toBe("-2.0 pp");
  });

  it("formats month keys", () => {
    expect(fmtMonthShort("2026-03")).toBe("Mar 26");
  });

  it("classifies signs", () => {
    expect(signClass(10)).toBe("text-positive");
    expect(signClass(-10)).toBe("text-negative");
    expect(signClass(0)).toBe("text-muted-foreground");
    expect(signClass(null)).toBe("text-muted-foreground");
  });
});
