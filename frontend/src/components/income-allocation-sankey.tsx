import { useCallback, useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { fmtMoney, fmtPct } from "@/lib/format";
import { CategorizerWizard } from "@/components/categorizer-wizard";
import { MerchantDetailDialog } from "@/components/merchant-detail-dialog";
import {
  SankeySegmentTransactions,
  type SankeySegmentSelection,
} from "@/components/sankey-segment-transactions";
import { Alert, CaveatList } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Sankey, type SankeyDrilldown } from "@/components/sankey";
import {
  ESSENTIAL_GROUP_NAME,
  NON_ESSENTIAL_GROUP_NAME,
  OTHER_ESSENTIAL_NAME,
  OTHER_NON_ESSENTIAL_NAME,
  buildCategoryGroupBreakdown,
  buildIncomeAllocationSankey,
  buildMerchantBreakdown,
  focusSankey,
  TOP_ALLOCATION_CATEGORIES,
  type CategoryMerchantFlow,
  type IncomeAllocationPeriod,
  type SankeyNode,
} from "@/lib/sankey";
import { cn } from "@/lib/utils";
import { useIsPhone } from "@/lib/use-media-query";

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
const INVESTING_COLOR = "#14b8a6";
const SPENDING_COLOR = "#f59e0b";
const CASH_COLOR = "#b45309";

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
  const [segmentSelection, setSegmentSelection] = useState<{
    selection: SankeySegmentSelection;
    periodStart: string;
    periodEnd: string;
  } | null>(null);
  const [merchantDetail, setMerchantDetail] = useState<{ id: string; name: string } | null>(null);
  // Category whose folded merchants are being triaged in the wizard.
  const [categorizeFor, setCategorizeFor] = useState<string | null>(null);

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

  // A selection belongs to the period that was drawn when the user clicked it.
  useEffect(() => {
    setSegmentSelection(null);
  }, [period?.start, period?.end]);

  const merchantFlows = useQuery({
    // Merchant detail must cover exactly the period the chart is showing: on a
    // multi-month page range the monthly view is a slice of it, and querying the
    // page range would mix three months of merchants into one month's bars.
    queryKey: ["sankey-flows", period?.start, period?.end],
    enabled: Boolean(period),
    queryFn: () =>
      api.get<CategoryMerchantFlowsResponse>(
        `/analytics/spending/category-merchant-flows?start=${period!.start}&end=${period!.end}&limit=2000`,
      ),
  });

  const isPhone = useIsPhone();

  // A phone draws two levels (Income → Saving/Spending) and expands each branch
  // on tap; four levels of bands in 390px overlap into unreadable labels.
  const graph = useMemo(
    () =>
      period
        ? buildIncomeAllocationSankey(period, isPhone ? { maxDepth: 1 } : {})
        : { nodes: [], links: [], caveats: [] as string[] },
    [period, isPhone],
  );

  // Drilling into Spending shows every category, not just the top eight drawn
  // in the overview, so the focused graph is built uncapped. On a phone the cap
  // stays: an uncapped branch is the same unreadable wall one level down.
  const expandedGraph = useMemo(
    () =>
      period
        ? buildIncomeAllocationSankey(
            period,
            isPhone ? {} : { maxCategories: Infinity },
          )
        : null,
    [period, isPhone],
  );

  const drilldown = useMemo<SankeyDrilldown | undefined>(() => {
    if (!period || !expandedGraph) return undefined;
    const flows = merchantFlows.data?.metrics.flows ?? [];
    const sortedCategories = [...period.spending_categories]
      .filter((category) => category.total > 0.005)
      .sort((a, b) => b.total - a.total);
    const foldedCategories = {
      essential: sortedCategories
        .filter((category) => category.is_essential === true)
        .slice(TOP_ALLOCATION_CATEGORIES),
      nonEssential: sortedCategories
        .filter((category) => category.is_essential !== true)
        .slice(TOP_ALLOCATION_CATEGORIES),
    };
    return (node) => {
      if (node.drillKey !== undefined) {
        return buildMerchantBreakdown(node.drillKey, flows, {
          displayName: node.name,
          expectedTotal: node.value,
        });
      }
      switch (node.name) {
        case "Spending":
        case "Investing":
        case "Saving":
        case ESSENTIAL_GROUP_NAME:
        case NON_ESSENTIAL_GROUP_NAME:
          return focusSankey(expandedGraph, node.name)?.graph ?? null;
        case OTHER_ESSENTIAL_NAME:
          return buildCategoryGroupBreakdown(node.name, foldedCategories.essential);
        case OTHER_NON_ESSENTIAL_NAME:
          return buildCategoryGroupBreakdown(node.name, foldedCategories.nonEssential);
        default:
          return null;
      }
    };
  }, [period, expandedGraph, merchantFlows.data]);

  // Selecting any band loads the transactions behind it into the table under
  // the chart. Folded merchant bands stay leaves (they have no drill graph),
  // while ordinary bands continue to drill down as before.
  const selectNode = useCallback(
    (node: SankeyNode) => {
      if (!period) return false;
      const segment =
        node.segment ??
        (node.drillKey
          ? ({ type: "category", category: node.drillKey } as const)
          : undefined);
      if (segment) {
        setSegmentSelection({
          selection: { label: node.name, segment },
          periodStart: period.start,
          periodEnd: period.end,
        });
      }
      if (node.foldedCount !== undefined || node.merchantId) return true;
      return false;
    },
    [period],
  );

  const describeAction = useCallback(
    (node: SankeyNode) => {
      if (node.foldedCount !== undefined) {
        return `${isPhone ? "Tap" : "Click"} to see the transactions behind this band`;
      }
      if (node.merchantId) {
        return `${isPhone ? "Tap" : "Click"} to see this merchant's transactions`;
      }
      return node.segment
        ? `${isPhone ? "Tap" : "Click"} to see transactions for this segment`
        : null;
    },
    [isPhone],
  );

  const spendingEssential = period
    ? Math.max(
        0,
        period.spending_essential ??
          period.spending_categories
            .filter((category) => category.is_essential === true)
            .reduce((sum, category) => sum + category.total, 0),
      )
    : 0;
  const spendingNonEssential = period
    ? Math.max(0, period.spending_non_essential ?? period.spending_total - spendingEssential)
    : 0;

  const outflows = period ? period.investing_total + period.spending_total : 0;
  const outflowsPct = period && period.income > 0 ? outflows / period.income : null;

  const summary = period
    ? [
        `Sankey diagram for ${period.label}.`,
        `Income ${fmtMoney(period.income)}.`,
        outflowsPct !== null
          ? `Outflows ${fmtMoney(outflows)} (${fmtPct(outflowsPct)} of income).`
          : "",
        `Investing ${fmtMoney(period.investing_total)}: investment contributions ${fmtMoney(period.investment_contributions)}, mortgage payments ${fmtMoney(period.mortgage_payments)}.`,
        `Saving ${fmtMoney(period.saving_total)} left in checking and savings.`,
        `Spending ${fmtMoney(period.spending_total)} (essential ${fmtMoney(spendingEssential)}, non-essential ${fmtMoney(spendingNonEssential)})${
          period.spending_categories.length > 0
            ? `, led by ${period.spending_categories
                .slice(0, 5)
                .map((category) => `${category.name} ${fmtMoney(category.total)}`)
                .join(", ")}`
            : ""
        }.`,
        period.cash_reserves_used > 0
          ? `Cash reserves used ${fmtMoney(period.cash_reserves_used)}.`
          : "",
      ]
        .filter(Boolean)
        .join(" ")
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
            Percentages are of income — mortgage payments count as investing.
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
                    style={{ backgroundColor: INVESTING_COLOR }}
                    aria-hidden="true"
                  />
                  Investing
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span
                    className="h-2 w-2 rounded-full"
                    style={{ backgroundColor: SPENDING_COLOR }}
                    aria-hidden="true"
                  />
                  Spending
                </span>
              </div>
            </div>

            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              <Stat
                label="Income"
                value={fmtMoney(period.income)}
                color="#0ea5e9"
                hint={
                  outflowsPct !== null
                    ? `Outflows ${fmtMoney(outflows)} · ${fmtPct(outflowsPct)} of income`
                    : undefined
                }
              />
              <Stat
                label="Investing"
                value={fmtMoney(period.investing_total)}
                color={INVESTING_COLOR}
                hint={[
                  period.investment_contributions > 0
                    ? `Investments ${fmtMoney(period.investment_contributions)}`
                    : "",
                  period.mortgage_payments > 0
                    ? `Mortgage ${fmtMoney(period.mortgage_payments)}`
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
                  period.spending_total > 0
                    ? `Essential ${fmtMoney(spendingEssential)} · Non-essential ${fmtMoney(spendingNonEssential)}${
                        period.income > 0
                          ? ` · ${Math.round((period.spending_total / period.income) * 100)}% of income`
                          : ""
                      }`
                    : period.income > 0
                      ? "0% of income"
                      : undefined
                }
              />
              <Stat
                label="Saving"
                value={fmtMoney(period.saving_total)}
                color={SAVING_COLOR}
                hint={
                  period.income > 0
                    ? `${Math.round((period.saving_total / period.income) * 100)}% of income · left in checking/savings`
                    : "Left in checking/savings"
                }
              />
              {period.cash_reserves_used > 0.005 ? (
                <Stat
                  label="Cash reserves used"
                  value={fmtMoney(period.cash_reserves_used)}
                  color={CASH_COLOR}
                  hint="Outflows above income"
                />
              ) : null}
            </div>

            <div
              className={cn(
                "rounded-lg border bg-background/40 p-1",
                graph.nodes.length === 0 && "hidden",
              )}
            >
              <Sankey
                graph={graph}
                height={isPhone ? 300 : 440}
                drilldown={drilldown}
                onSelectNode={selectNode}
                describeAction={describeAction}
                resetToken={merchantFlows.dataUpdatedAt}
                rootLabel="All income"
              />
            </div>
            {graph.nodes.length === 0 ? (
              <Alert variant="warning">{graph.caveats[0] ?? "No flows to draw for this period."}</Alert>
            ) : null}
            {period &&
            segmentSelection &&
            segmentSelection.periodStart === period.start &&
            segmentSelection.periodEnd === period.end ? (
              <SankeySegmentTransactions
                start={period.start}
                end={period.end}
                selection={segmentSelection.selection}
                onClear={() => setSegmentSelection(null)}
                onEditMerchant={
                  segmentSelection.selection.segment.type === "merchant" &&
                  segmentSelection.selection.segment.merchantId
                    ? () =>
                        setMerchantDetail({
                          id: segmentSelection.selection.segment.merchantId!,
                          name: segmentSelection.selection.label,
                        })
                    : undefined
                }
                onCategorizeMerchants={
                  segmentSelection.selection.segment.type === "other_merchants"
                    ? () =>
                        setCategorizeFor(
                          segmentSelection.selection.segment.category ?? "Uncategorized",
                        )
                    : undefined
                }
              />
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
      <CategorizerWizard
        open={categorizeFor !== null}
        categoryName={categorizeFor ?? "Uncategorized"}
        start={period?.start ?? start}
        end={period?.end ?? end}
        onClose={() => setCategorizeFor(null)}
      />

      {merchantDetail && period ? (
        <MerchantDetailDialog
          merchantId={merchantDetail.id}
          name={merchantDetail.name}
          start={period.start}
          end={period.end}
          onClose={() => setMerchantDetail(null)}
        />
      ) : null}
    </section>
  );
}
