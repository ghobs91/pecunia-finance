import { describe, expect, it } from "vitest";
import { importConfigSchema, validateImportConfig, validateScenario } from "@/lib/validation";

describe("importConfigSchema", () => {
  const valid = {
    account_id: "6f3a1c10-7c0b-4e5f-9f3b-2c8d4e1f0a1b",
    columns: { date: "Date", amount: "Amount", description: "Description" },
    date_format: "mdy",
    amount_mode: "signed",
    debit_negative: true,
    invert_amounts: false,
  };

  it("accepts a valid signed-amount config", () => {
    expect(validateImportConfig(valid).columns.date).toBe("Date");
  });

  it("accepts debit/credit mode", () => {
    const cfg = validateImportConfig({
      ...valid,
      columns: { date: "Posted", debit: "Debit", credit: "Credit" },
      amount_mode: "debit_credit",
    });
    expect(cfg.amount_mode).toBe("debit_credit");
  });

  it("rejects a config without a date column", () => {
    expect(() =>
      validateImportConfig({ ...valid, columns: { amount: "Amount" } }),
    ).toThrowError(/Date column is required/);
  });

  it("rejects unknown amount modes", () => {
    expect(() => importConfigSchema.parse({ ...valid, amount_mode: "weird" })).toThrow();
  });

  it("defaults optional flags", () => {
    const cfg = validateImportConfig({
      account_id: valid.account_id,
      columns: { date: "Date", amount: "Amount" },
      amount_mode: "signed",
    });
    expect(cfg.date_format).toBe("auto");
    expect(cfg.debit_negative).toBe(true);
    expect(cfg.skip_rows).toBe(0);
  });
});

describe("scenarioSchema", () => {
  it("validates scenario assumptions", () => {
    expect(validateScenario({ emergency_fund_months: 9, planned_large_expense: 5000 })).toEqual({
      emergency_fund_months: 9,
      planned_large_expense: 5000,
    });
  });

  it("rejects negative months", () => {
    expect(() => validateScenario({ emergency_fund_months: -1 })).toThrow();
  });
});
