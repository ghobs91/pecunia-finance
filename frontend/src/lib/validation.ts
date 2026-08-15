import { z } from "zod";
import type { ImportConfig } from "@/lib/types";

/** Zod validation mirroring the backend's CsvMappingConfig contract. */
export const importConfigSchema = z.object({
  account_id: z.string().uuid().nullable().optional(),
  institution_id: z.string().uuid().nullable().optional(),
  columns: z.record(z.string(), z.string().nullable()).refine(
    (cols) => Boolean(cols.date),
    { message: "A Date column is required" },
  ),
  date_format: z.enum(["auto", "ymd", "mdy", "dmy", "ymd_dot", "mdy_compact"]).default("auto"),
  amount_mode: z.enum(["signed", "debit_credit"]),
  debit_negative: z.boolean().default(true),
  skip_rows: z.number().int().min(0).max(1000).default(0),
  invert_amounts: z.boolean().default(false),
});

export function validateImportConfig(config: unknown): ImportConfig {
  return importConfigSchema.parse(config) as ImportConfig;
}

export const scenarioSchema = z.object({
  emergency_fund_months: z.number().min(0).max(60).optional(),
  expected_monthly_income: z.number().min(0).optional(),
  planned_large_expense: z.number().min(0).optional(),
  savings_goal: z.number().min(0).optional(),
});

export function validateScenario(input: unknown) {
  return scenarioSchema.parse(input);
}
