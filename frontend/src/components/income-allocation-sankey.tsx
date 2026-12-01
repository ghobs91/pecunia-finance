import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { fmtMoney } from "@/lib/format";
import { Alert, CaveatList } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Sankey, type SankeyDrilldown } from "@/components/sankey";
import {
  buildCategoryGroupBreakdown,
  buildIncomeAllocationSankey,
  buildMerchantBreakdown,
  focusSankey,
  TOP_ALLOCATION_CATEGORIES,
  type CategoryMerchantFlow,
  type IncomeAllocationPeriod,
} from "@/lib/sankey";
import { cn } from "@/lib/utils";

type View = "month" | "year";

interface IncomeAllocationResponse {
  metrics: {
    months: IncomeAllocationPeriod[];
    years: IncomeAllocationPeriod[];
  };
  caveats: string[];
  methodology: string[];
}

interface CategoryMerchantFlowsResponse {
  metrics: {
    flows: CategoryMerchantFlow[];
  };
}

const SAVING_COLOR = "#22c55e";
const WEALTH_COLOR = "#10b981";
const SPENDING_COLOR = "#f59e0b";
const CASH_COLOR = "#94a3b8";

/**
 * A range that covers several months inside one calendar year is read as a
 * year, not as one arbitrary month inside it — otherwise picking "Year to
 * date" in the header would still show a single October. Multi-year windows
 * fall back to months because a calendar year would slice them in two.
 */
function defaultView(start: string, end: string): View {
  const sameYear = start.slice(0, 4) === end.slice(0, 4);
  const spansMonths = start.slice(0, 7) !== end.slice(0, 7);
  return sameYear && spansMonths ? "year" : "month";
}

function defaultPeriod(periods: IncomeAllocationPeriod[]): string {
  if (periods.length === 0) return "";
  const withIncome = periods.filter((period) => period.income > 0);
  const complete = withIncome.filter((period) => !period.is_partial);
  const preferred = complete.length > 0 ? complete : withIncome.length > 0 ? withIncome : periods;
  return preferred[preferred.length - 1].period;
}

function Stat({
  label,
  value,
  color,
  hint,
}: {
  label: string;
  value: string;
  color: string;
  hint?: string;
}) {
  return (
    <div className="rounded-lg border bg-background/60 px-3 py-2">
      <div className="flex items-center gap-1.5 text-2xs uppercase tracking-wide text-muted-foreground">
        <span className="h-2 w-2 rounded-full" style={{ backgroundColor: color }} aria-hidden="true" />
        {label}
      </div>
      <div className="mt-0.5 text-base font-semibold tabular-nums">{value}</div>
      {hint ? <div className="text-2xs text-muted-foreground">{hint}</div> : null}
    </div>
  );
}

export function IncomeAllocationSection({ start, end }: { start: string; end: string }) {
  const [view, setView] = useState<View>(() => defaultView(start, end));
  const [selected, setSelected] = useState<string | null>(null);

  // The date-range control in the header governs the whole page, this panel
  // included: the view switch only changes how that range is bucketed (months
  // vs years). A year bucket cut short by the window is labelled with its
  // actual dates by the API (`window_label`), so a 12-month window spanning two
  // calendar years cannot masquerade as a full year.
  const { data, isLoading, error } = useQuery({
    queryKey: ["income-allocation", start, end],
    queryFn: () =>
      api.get<IncomeAllocationResponse>(`/analytics/income-allocation?start=${start}&end=${end}`),
  });

  const periods = view === "month" ? data?.metrics.months ?? [] : data?.metrics.years ?? [];
  const fallback = defaultPeriod(periods);
  const activeKey =
    selected && periods.some((period) => period.period === selected) ? selected : fallback;
  const period = periods.find((item) => item.period === activeKey) ?? periods[periods.length - 1];

  const merchantFlows = useQuery({
    // Merchant detail must cover exactly the period the chart is showing: on a
    // multi-month page range the monthly view is a slice of it, and querying the
    // page range would mix three months of merchants into one month's bars.
    queryKey: ["sankey-flows", period?.start, period?.end],
    enabled: Boolean(period),
    queryFn: () =>
      api.get<CategoryMerchantFlowsResponse>(
        `/analytics/spending/category-merchant-flows?start=${period!.start}&end=${period!.end}`,
      ),
  });

  const graph = useMemo(
    () =>
      period
        ? buildIncomeAllocationSankey(period)
        : { nodes: [], links: [], caveats: [] as string[] },
    [period],
  );

  // Drilling into Spending shows every category, not just the top eight drawn
  // in the overview, so the focused graph is built uncapped.
  const expandedGraph = useMemo(
    () =>
      period
        ? buildIncomeAllocationSankey(period, { maxCategories: Infinity })
        : null,
    [period],
  );

  const drilldown = useMemo<SankeyDrilldown | undefined>(() => {
    if (!period || !expandedGraph) return undefined;
    const flows = merchantFlows.data?.metrics.flows ?? [];
    const foldedCategories = period.spending_categories.slice(TOP_ALLOCATION_CATEGORIES);
    return (node) => {
      if (node.drillKey !== undefined) {
        return buildMerchantBreakdown(node.drillKey, flows, {
          displayName: node.name,
          expectedTotal: node.value,
        });
      }
      switch (node.name) {
        case "Spending":
        case "Saving":
        case "Builds wealth":
        case "Cash reserves used":
          return focusSankey(expandedGraph, node.name)?.graph ?? null;
        case "Other categories":
          return buildCategoryGroupBreakdown("Other categories", foldedCategories);
        default:
          return null;
      }
    };
  }, [period, expandedGraph, merchantFlows.data]);

  const summary = period
    ? [
        `Sankey diagram for ${period.label}.`,
        `Income ${fmtMoney(period.income)}.`,
        `Saving ${fmtMoney(period.wealth_total + Math.max(0, period.unallocated))}: builds wealth ${fmtMoney(period.wealth_total)} (investments ${fmtMoney(period.investments)}, mortgage principal ${fmtMoney(period.mortgage_principal)}) and cash retained ${fmtMoney(Math.max(0, period.unallocated))}.`,
        `Spending ${fmtMoney(period.spending_total)}${
          period.spending_categories.length > 0
            ? `, led by ${period.spending_categories
                .slice(0, 5)
                .map((category) => `${category.name} ${fmtMoney(category.total)}`)
                .join(", ")}`
            : ""
        }.`,
        period.unallocated >= 0
          ? `Cash retained ${fmtMoney(period.unallocated)}.`
          : `Cash reserves used ${fmtMoney(Math.abs(period.unallocated))}.`,
      ].join(" ")
    : "Income allocation Sankey diagram.";

  const caveats = Array.from(
    new Set([
      ...(period?.caveats ?? []),
      ...graph.caveats,
      ...(data?.caveats ?? []),
    ]),
  );

  return (
    <section aria-labelledby="income-allocation-heading" className="space-y-3">
      <div className="flex flex-col gap-2 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <h2 id="income-allocation-heading" className="text-sm font-semibold">
            Where your income goes
          </h2>
          <p className="text-xs text-muted-foreground">
            Wealth building stays with you; spending leaves. Paying down mortgage principal counts
            as wealth building.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <div
            role="group"
            aria-label="Income allocation granularity"
            className="inline-flex rounded-md border p-0.5"
          >
            <Button
              type="button"
              size="sm"
              variant={view === "month" ? "secondary" : "ghost"}
              aria-pressed={view === "month"}
              onClick={() => setView("month")}
            >
              Monthly
            </Button>
            <Button
              type="button"
              size="sm"
              variant={view === "year" ? "secondary" : "ghost"}
              aria-pressed={view === "year"}
              onClick={() => setView("year")}
            >
              Yearly
            </Button>
          </div>
          {periods.length > 0 ? (
            <Select value={activeKey} onValueChange={setSelected}>
              <SelectTrigger className="h-8 w-[160px]" aria-label="Income allocation period">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {periods.map((item) => (
                  <SelectItem key={item.period} value={item.period}>
                    {item.label}
                    {item.is_partial ? " (partial)" : ""}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          ) : null}
        </div>
      </div>

      <div className="rounded-xl border bg-card p-4 shadow-soft sm:p-5">
        {isLoading ? (
          <div className="space-y-3">
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              {[0, 1, 2, 3].map((index) => (
                <Skeleton key={index} className="h-16 w-full" />
              ))}
            </div>
            <Skeleton className="h-[420px] w-full" />
          </div>
        ) : error ? (
          <Alert variant="warning">
            Could not load the income allocation. {error instanceof Error ? error.message : ""}
          </Alert>
        ) : !period ? (
          <Alert variant="warning">
            No income allocation data for the selected range. Add transactions with income and
            spending to see this view.
          </Alert>
        ) : (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2">
                <div className="text-sm font-medium">{period.label}</div>
                {period.is_partial ? <Badge variant="secondary">Partial period</Badge> : null}
                {period.window_label ? (
                  <span className="text-2xs text-muted-foreground tabular-nums">
                    {period.window_label}
                  </span>
                ) : null}
              </div>
              <div className="flex flex-wrap items-center gap-3 text-2xs text-muted-foreground">
                <span className="inline-flex items-center gap-1.5">
                  <span
                    className="h-2 w-2 rounded-full"
                    style={{ backgroundColor: SAVING_COLOR }}
                    aria-hidden="true"
                  />
                  Saving
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span
                    className="h-2 w-2 rounded-full"
                    style={{ backgroundColor: WEALTH_COLOR }}
                    aria-hidden="true"
                  />
                  Builds wealth
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span
                    className="h-2 w-2 rounded-full"
                    style={{ backgroundColor: SPENDING_COLOR }}
                    aria-hidden="true"
                  />
                  Spending
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span
                    className="h-2 w-2 rounded-full"
                    style={{ backgroundColor: CASH_COLOR }}
                    aria-hidden="true"
                  />
                  Cash retained
                </span>
              </div>
            </div>

            <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-5">
              <Stat label="Income" value={fmtMoney(period.income)} color="#0ea5e9" />
              <Stat
                label="Saving"
                value={fmtMoney(period.wealth_total + Math.max(0, period.unallocated))}
                color={SAVING_COLOR}
                hint={
                  period.income > 0
                    ? `${Math.round(
                        ((period.wealth_total + Math.max(0, period.unallocated)) / period.income) * 100,
                      )}% of income`
                    : undefined
                }
              />
              <Stat
                label="Builds wealth"
                value={fmtMoney(period.wealth_total)}
                color={WEALTH_COLOR}
                hint={[
                  period.investments > 0 ? `Investments ${fmtMoney(period.investments)}` : "",
                  period.mortgage_principal > 0
                    ? `Mortgage principal ${fmtMoney(period.mortgage_principal)}`
                    : "",
                ]
                  .filter(Boolean)
                  .join(" · ")}
              />
              <Stat
                label="Spending"
                value={fmtMoney(period.spending_total)}
                color={SPENDING_COLOR}
                hint={
                  period.income > 0
                    ? `${Math.round((period.spending_total / period.income) * 100)}% of income`
                    : undefined
                }
              />
              <Stat
                label={period.unallocated >= 0 ? "Cash retained" : "Cash reserves used"}
                value={fmtMoney(Math.abs(period.unallocated))}
                color={CASH_COLOR}
                hint={period.unallocated >= 0 ? "Not spent or invested" : "Outflows above income"}
              />
            </div>

            <div
              className={cn(
                "rounded-lg border bg-background/40 p-1",
                graph.nodes.length === 0 && "hidden",
              )}
            >
              <Sankey
                graph={graph}
                height={440}
                drilldown={drilldown}
                rootLabel="All income"
              />
            </div>
            {graph.nodes.length === 0 ? (
              <Alert variant="warning">{graph.caveats[0] ?? "No flows to draw for this period."}</Alert>
            ) : null}
            <p className="sr-only">{summary}</p>

            {caveats.length > 0 ? <CaveatList caveats={[...new Set(caveats)]} collapsible /> : null}

            {data?.methodology?.length ? (
              <details>
                <summary className="cursor-pointer text-2xs text-muted-foreground underline-offset-2 hover:text-foreground hover:underline">
                  How this is computed
                </summary>
                <ul className="mt-1 list-disc space-y-0.5 pl-4 text-2xs leading-relaxed text-muted-foreground">
                  {data.methodology.map((line) => (
                    <li key={line}>{line}</li>
                  ))}
                </ul>
              </details>
            ) : null}
          </div>
        )}
      </div>
    </section>
  );
}
