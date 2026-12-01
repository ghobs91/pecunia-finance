/** Honesty helpers for period totals measured against actual data coverage. */

export interface PeriodCoverage {
  coverage_start?: string | null;
  coverage_end?: string | null;
  /** Both are absent when an endpoint does not report coverage at all. */
  months_in_range?: number;
  months_with_data?: number;
  months_with_income?: number;
  income_starts?: string | null;
  missing_months?: string[];
}

export interface CoverageSummary {
  /** True when the range asks for months the household has no data for. */
  partial: boolean;
  monthsMissing: number;
  /** Income per month that actually contains income, or null when covered. */
  incomePerMonthWithIncome: number | null;
  headline: string | null;
}

/**
 * Turn raw coverage figures into what the UI should say.
 *
 * An "this year" range over four months of history must never read as annual
 * income: the number is real, the period is not (m00536 reported exactly that).
 */
export function summarizeCoverage(
  coverage: PeriodCoverage | undefined,
  income: number | null,
): CoverageSummary {
  const inRange = coverage?.months_in_range ?? 0;
  const withData = coverage?.months_with_data ?? inRange;
  const monthsMissing = Math.max(0, inRange - withData);
  const withIncome = coverage?.months_with_income ?? withData;
  const partial = inRange > 0 && withData < inRange;

  if (!partial) {
    return { partial: false, monthsMissing: 0, incomePerMonthWithIncome: null, headline: null };
  }

  const incomePerMonthWithIncome =
    income !== null && income > 0 && withIncome > 0 ? income / withIncome : null;

  const start = coverage?.coverage_start
    ? `history starts ${coverage.coverage_start}`
    : "history is incomplete";
  const incomeNote =
    withIncome > 0
      ? `income appears in ${withIncome} month${withIncome === 1 ? "" : "s"}`
      : "no income recorded";

  return {
    partial: true,
    monthsMissing,
    incomePerMonthWithIncome,
    headline: `Data covers ${withData} of ${inRange} months (${start}, ${incomeNote}). Totals for this range are undercounted, not full-period figures.`,
  };
}
