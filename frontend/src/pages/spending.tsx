import { Fragment, useCallback, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { api } from "@/lib/api";
import { CHART_COLORS, Donut, TimeSeriesBar } from "@/components/charts";
import { Sankey, type SankeyDrilldown } from "@/components/sankey";
import { CategorizerWizard } from "@/components/categorizer-wizard";
import { MerchantDetailDialog } from "@/components/merchant-detail-dialog";
import {
  ESSENTIAL_COLOR,
  ESSENTIAL_GROUP_NAME,
  NON_ESSENTIAL_COLOR,
  NON_ESSENTIAL_GROUP_NAME,
  buildCategoriesToMerchants,
  buildIncomeToCategories,
  buildMerchantBreakdown,
  focusSankey,
  type SankeyNode,
} from "@/lib/sankey";
import { summarizeCoverage } from "@/lib/coverage";
import { useCategories } from "@/lib/queries";
import { categoryColor } from "@/lib/ask";
import { useDateRange } from "@/components/date-range-picker";
import { BudgetsPanel } from "@/components/budgets-panel";
import { SectionCard } from "@/components/stat-card";
import { Alert, CaveatList } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { fmtDate, fmtMoney, fmtMonthShort, fmtPct, signClass } from "@/lib/format";
import type { SpendingResponse, Transaction } from "@/lib/types";
import { PageHeader } from "@/components/page-header";

interface MonthlySeries {
  metrics: {
    categories: { id: string; name: string }[];
    series: { month: string; is_partial: boolean; total: number; other: number; [key: string]: unknown }[];
  };
  methodology: string;
  caveats: string[];
}

interface CashFlowResult {
  metrics: {
    income: number | null;
    expenses: number | null;
    net_cash_flow: number | null;
    coverage_start?: string | null;
    coverage_end?: string | null;
    months_in_range?: number;
    months_with_data?: number;
    months_with_income?: number;
    income_starts?: string | null;
    missing_months?: string[];
  };
}

interface CategoryMerchantFlowsResult {
  metrics: {
    total_spending: number;
    flows: {
      category_name: string;
      merchant_name: string;
      merchant_id: string | null;
      total: number;
    }[];
    truncated: boolean;
  };
  caveats: string[];
  methodology: string;
}

export default function SpendingPage() {
  const { start, end } = useDateRange();
  const allCategories = useCategories();
  const categoryById = useMemo(() => new Map((allCategories.data ?? []).map((c) => [c.id, c])), [allCategories.data]);
  const navigate = useNavigate();
  const [drillCategory, setDrillCategory] = useState<{ id: string; name: string } | null>(null);
  const [merchantDetail, setMerchantDetail] = useState<{ id: string; name: string } | null>(null);
  // Category whose folded merchants are being triaged in the wizard.
  const [categorizeFor, setCategorizeFor] = useState<string | null>(null);

  const { data, isLoading, error } = useQuery({
    queryKey: ["spending", start, end],
    queryFn: () => api.get<SpendingResponse>(`/dashboard/spending?start=${start}&end=${end}`),
  });

  const monthly = useQuery({
    queryKey: ["monthly-cats", start, end],
    queryFn: () =>
      api.get<MonthlySeries>(`/analytics/spending/monthly-by-category?start=${start}&end=${end}`),
  });

  const cashFlow = useQuery({
    queryKey: ["sankey-cashflow", start, end],
    queryFn: () => api.get<CashFlowResult>(`/analytics/cash-flow?start=${start}&end=${end}`),
  });

  const flows = useQuery({
    queryKey: ["sankey-flows", start, end],
    // The endpoint returns the largest flows, and a busy category can push a
    // whole other category out of the first 200 — the drill-through then has no
    // merchant rows for a band that is plainly on screen (Uncategorized is
    // usually the deepest one). Ask for the full set instead.
    queryFn: () =>
      api.get<CategoryMerchantFlowsResult>(
        `/analytics/spending/category-merchant-flows?start=${start}&end=${end}&limit=2000`,
      ),
  });

  const incomeSankey = useMemo(
    () => buildIncomeToCategories(cashFlow.data?.metrics.income, data?.by_category.metrics.categories ?? []),
    [cashFlow.data, data],
  );
  const merchantSankey = useMemo(
    () => buildCategoriesToMerchants(flows.data?.metrics.flows ?? []),
    [flows.data],
  );

  // Clicking a category band focuses it and lists every merchant behind it —
  // the overview graphs only have room for a few, this view has them all.
  // Clicking an essential / non-essential group keeps the income graph and
  // focuses that half so its categories are easier to read.
  const sankeyDrilldown = useMemo<SankeyDrilldown | undefined>(() => {
    const flowRows = flows.data?.metrics.flows ?? [];
    return (node) => {
      if (node.drillKey !== undefined) {
        if (flowRows.length === 0) return null;
        return buildMerchantBreakdown(node.drillKey, flowRows, { displayName: node.name });
      }
      if (
        node.name === ESSENTIAL_GROUP_NAME ||
        node.name === NON_ESSENTIAL_GROUP_NAME
      ) {
        return focusSankey(incomeSankey, node.name)?.graph ?? null;
      }
      return null;
    };
  }, [flows.data, incomeSankey]);

  // Merchant bands are entities, not categories: tapping one opens its
  // transactions and default category instead of drilling into a new graph.
  // A folded band stands for the long tail, so it opens the queue instead.
  const selectNode = useCallback((node: SankeyNode) => {
    if (node.foldedCount !== undefined) {
      setCategorizeFor(node.foldedOf ?? "Uncategorized");
      return true;
    }
    if (!node.merchantId) return false;
    setMerchantDetail({ id: node.merchantId, name: node.name });
    return true;
  }, []);

  const describeAction = useCallback((node: SankeyNode) => {
    if (node.foldedCount !== undefined) {
      return `Click to categorize the ${node.foldedCount} merchants behind this band`;
    }
    return node.merchantId ? "Click to see transactions and edit the category" : null;
  }, []);

  const drillTxns = useQuery({
    queryKey: ["drill", drillCategory?.id, start, end],
    queryFn: () =>
      api.get<Transaction[]>(
        `/transactions?category_id=${drillCategory?.id}&start_date=${start}&end_date=${end}&limit=200`,
      ),
    enabled: drillCategory !== null,
  });

  const trendSeries = useMemo(() => {
    const cats = monthly.data?.metrics.categories ?? [];
    const series = monthly.data?.metrics.series ?? [];
    return {
      cats,
      series: series.map((s) => ({
        ...s,
        label: s.is_partial ? `${fmtMonthShort(s.month)} (partial)` : fmtMonthShort(s.month),
      })),
    };
  }, [monthly.data]);

  if (isLoading) return <Skeleton className="h-[600px]" />;
  if (error || !data) return <Alert variant="warning">Could not load spending data: {String(error)}</Alert>;

  const cats = data.by_category.metrics.categories;
  const merchants = data.by_merchant.metrics.merchants;
  const growth =
    (data.growth.metrics.growth_by_category as {
      category_id: string;
      category_name: string;
      current: number;
      comparison: number;
      delta: number;
      pct_change: number | null;
    }[]) ?? [];
  const coverage = summarizeCoverage(cashFlow.data?.metrics, cashFlow.data?.metrics.income ?? null);
  const total = data.by_category.metrics.total_spending;
  const essential =
    data.by_category.metrics.essential_spending ??
    cats.filter((c) => c.is_essential).reduce((s, c) => s + c.total, 0);
  const nonEssential = Math.max(
    0,
    data.by_category.metrics.non_essential_spending ?? total - essential,
  );
  const categoryGroups = [
    {
      key: "essential",
      label: "Essential",
      color: ESSENTIAL_COLOR,
      total: essential,
      rows: cats
        .filter((c) => c.is_essential)
        .sort((a, b) => b.total - a.total),
    },
    {
      key: "non_essential",
      label: "Non-essential",
      color: NON_ESSENTIAL_COLOR,
      total: nonEssential,
      rows: cats
        .filter((c) => !c.is_essential)
        .sort((a, b) => b.total - a.total),
    },
  ].filter((group) => group.rows.length > 0);

  const donutData = [
    { name: "Essential", value: essential, color: ESSENTIAL_COLOR },
    { name: "Non-essential", value: nonEssential, color: NON_ESSENTIAL_COLOR },
  ].filter((slice) => slice.value > 0);

  const chartSeries = trendSeries.cats.map((c, i) => ({
    key: `cat:${c.id}`,
    label: c.name,
    color: CHART_COLORS[i % CHART_COLORS.length],
  }));

  const fastestGrowing = [...growth]
    .filter((g) => g.comparison > 0 && g.pct_change !== null)
    .sort((a, b) => (b.pct_change ?? 0) - (a.pct_change ?? 0))
    .slice(0, 3);

  return (
    <>
      <PageHeader
        section="Plan"
        title="Spending"
        description={
          <>
            {start} → {end} · Total <span data-money>{fmtMoney(total)}</span> · Essential{" "}
            <span data-money>{fmtMoney(essential)}</span> ({fmtPct(total ? essential / total : null, 0)}) ·
            Non-essential <span data-money>{fmtMoney(nonEssential)}</span> (
            {fmtPct(total ? nonEssential / total : null, 0)})
          </>
        }
      />

      <BudgetsPanel />

      {coverage.headline && <Alert variant="warning">{coverage.headline}</Alert>}

      <SectionCard
        title="Spending flows"
        subtitle="Drag to rearrange."
        className="col-span-full"
      >
        <Tabs defaultValue="income-categories">
          <TabsList>
            {/* Full flow names need ~340px; a phone gets the short forms. */}
            <TabsTrigger value="income-categories">
              <span className="sm:hidden">By group</span>
              <span className="hidden sm:inline">Income → Essential split</span>
            </TabsTrigger>
            <TabsTrigger value="categories-merchants">
              <span className="sm:hidden">By merchant</span>
              <span className="hidden sm:inline">Categories → Merchants</span>
            </TabsTrigger>
          </TabsList>
          <TabsContent value="income-categories">
            {incomeSankey.nodes.length === 0 ? (
              <Alert variant="warning">{incomeSankey.caveats[0]}</Alert>
            ) : (
              <>
                <Sankey
                  graph={incomeSankey}
                  drilldown={sankeyDrilldown}
                  rootLabel="All flows"
                  onSelectNode={selectNode}
                  describeAction={describeAction}
                  resetToken={flows.dataUpdatedAt}
                />
                <CaveatList caveats={incomeSankey.caveats} collapsible />
              </>
            )}
          </TabsContent>
          <TabsContent value="categories-merchants">
            {merchantSankey.nodes.length === 0 ? (
              <Alert variant="warning">{merchantSankey.caveats[0]}</Alert>
            ) : (
              <>
                <Sankey
                  graph={merchantSankey}
                  drilldown={sankeyDrilldown}
                  rootLabel="All flows"
                  onSelectNode={selectNode}
                  describeAction={describeAction}
                  resetToken={flows.dataUpdatedAt}
                />
                <CaveatList caveats={[...merchantSankey.caveats, ...(flows.data?.caveats ?? [])]} collapsible />
              </>
            )}
          </TabsContent>
        </Tabs>
      </SectionCard>

      <SectionCard
        title="Monthly expense trend by category"
        methodology={monthly.data?.methodology}
        className="col-span-full"
      >
        <TimeSeriesBar
          data={trendSeries.series}
          xKey="label"
          series={[...chartSeries, { key: "other", label: "Other", color: "#94a3b8" }]}
          height={320}
        />
        <CaveatList caveats={monthly.data?.caveats ?? []} collapsible />
      </SectionCard>

      <div className="grid gap-4 lg:grid-cols-2">
        <SectionCard
          title="Category breakdown"
          subtitle="Essential vs non-essential first; click a category row to see its transactions"
        >
          <div className="grid gap-4 md:grid-cols-2">
            <Donut data={donutData} height={240} />
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Category</TableHead>
                  <TableHead className="text-right">Total</TableHead>
                  <TableHead className="text-right">Share</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {categoryGroups.map((group) => (
                  <Fragment key={group.key}>
                    <TableRow className="bg-muted/40 hover:bg-muted/40">
                      <TableCell colSpan={3} className="py-1.5">
                        <div className="flex items-center justify-between gap-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                          <span className="flex items-center gap-1.5">
                            <span
                              aria-hidden
                              className="inline-block h-2.5 w-2.5 rounded-full"
                              style={{ backgroundColor: group.color }}
                            />
                            {group.label}
                          </span>
                          <span className="normal-case tabular-nums">
                            <span data-money>{fmtMoney(group.total)}</span> ·{" "}
                            {fmtPct(total ? group.total / total : null)}
                          </span>
                        </div>
                      </TableCell>
                    </TableRow>
                    {group.rows.map((c) => (
                      <TableRow
                        key={c.category_id ?? "uncategorized"}
                        className={c.category_id ? "cursor-pointer" : undefined}
                        onClick={() =>
                          c.category_id &&
                          setDrillCategory({ id: c.category_id, name: c.category_name })
                        }
                      >
                        <TableCell>
                          <span className="flex items-center gap-1.5">
                            <span
                              aria-hidden
                              className="inline-block h-2.5 w-2.5 shrink-0 rounded-full"
                              style={{
                                backgroundColor: categoryColor(
                                  (c.category_id && categoryById.get(c.category_id)) || {
                                    id: c.category_id,
                                    name: c.category_name,
                                  },
                                ),
                              }}
                            />
                            {c.category_name}
                          </span>
                        </TableCell>
                        <TableCell data-money className="text-right tabular-nums">
                          {fmtMoney(c.total)}
                        </TableCell>
                        <TableCell className="text-right tabular-nums">
                          {fmtPct(c.share_of_spending)}
                        </TableCell>
                      </TableRow>
                    ))}
                  </Fragment>
                ))}
              </TableBody>
            </Table>
          </div>
        </SectionCard>

        <div className="space-y-4">
          <SectionCard title="Merchant / payee breakdown" methodology={data.by_merchant.methodology}>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Merchant</TableHead>
                  <TableHead className="text-right">Total</TableHead>
                  <TableHead className="text-right">Share</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {merchants.slice(0, 12).map((m) => (
                  <TableRow
                    key={m.merchant_id ?? m.merchant_name}
                    className={m.merchant_id ? "cursor-pointer" : undefined}
                    onClick={() =>
                      m.merchant_id &&
                      setMerchantDetail({ id: m.merchant_id, name: m.merchant_name })
                    }
                  >
                    <TableCell>{m.merchant_name}</TableCell>
                    <TableCell data-money className="text-right tabular-nums">
                      {fmtMoney(m.total)}
                    </TableCell>
                    <TableCell className="text-right tabular-nums">{fmtPct(m.share_of_spending)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </SectionCard>

          <SectionCard title="Category changes vs previous period" methodology={data.growth.methodology}>
            <div className="space-y-2">
              {growth.slice(0, 8).map((g) => (
                <div key={g.category_id} className="flex items-center justify-between gap-2 text-sm">
                  <span className="truncate">{g.category_name}</span>
                  <div className="flex items-center gap-3 tabular-nums">
                    <span className="text-muted-foreground">{fmtMoney(g.current)}</span>
                    <span className={signClass(g.delta)}>
                      {g.delta > 0 ? "+" : ""}
                      {fmtMoney(g.delta)}
                    </span>
                    <Badge variant={g.delta > 0 ? "negative" : g.delta < 0 ? "positive" : "secondary"}>
                      {g.pct_change !== null
                        ? `${g.pct_change > 0 ? "+" : ""}${(g.pct_change * 100).toFixed(0)}%`
                        : "new"}
                    </Badge>
                  </div>
                </div>
              ))}
              {growth.length === 0 && (
                <p className="text-sm text-muted-foreground">No comparison data available.</p>
              )}
            </div>
          </SectionCard>
        </div>
      </div>

      {fastestGrowing.length > 0 && (
        <SectionCard
          title="Fastest-growing categories"
          subtitle="Versus the same period a year earlier"
        >
          <div className="grid gap-2 sm:grid-cols-3">
            {fastestGrowing.map((g) => (
              <div key={g.category_id} className="rounded-lg border p-3">
                <div className="text-sm font-medium">{g.category_name}</div>
                <div className="mt-1 text-lg font-semibold text-negative tabular-nums">
                  {g.pct_change !== null && g.pct_change > 0 ? "+" : ""}
                  {fmtPct(g.pct_change, 0)}
                </div>
                <div className="text-xs text-muted-foreground">
                  {fmtMoney(g.comparison)} → {fmtMoney(g.current)}
                </div>
              </div>
            ))}
          </div>
        </SectionCard>
      )}

      {data.caveats.length > 0 && (
        <SectionCard title="Data caveats">
          <CaveatList caveats={data.caveats} collapsible />
        </SectionCard>
      )}

      <Dialog open={drillCategory !== null} onOpenChange={(o) => !o && setDrillCategory(null)}>
        <DialogContent className="max-w-3xl">
          <DialogHeader>
            <DialogTitle>{drillCategory?.name} — transactions</DialogTitle>
            <DialogDescription>
              {start} → {end} · largest expenses first
            </DialogDescription>
          </DialogHeader>
          <div className="max-h-[60vh] overflow-y-auto">
            {drillTxns.isLoading ? (
              <Skeleton className="h-40" />
            ) : (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Date</TableHead>
                    <TableHead>Merchant</TableHead>
                    <TableHead>Description</TableHead>
                    <TableHead className="text-right">Amount</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {drillTxns.data?.map((t) => (
                    <TableRow key={t.id}>
                      <TableCell className="whitespace-nowrap">{fmtDate(t.posted_date)}</TableCell>
                      <TableCell>{t.merchant_name ?? t.payee ?? "—"}</TableCell>
                      <TableCell className="max-w-[300px] truncate text-muted-foreground">
                        {t.original_description ?? "—"}
                      </TableCell>
                      <TableCell data-money className="text-right tabular-nums text-negative">
                        {fmtMoney(t.amount)}
                      </TableCell>
                    </TableRow>
                  ))}
                  {drillTxns.data?.length === 0 && (
                    <TableRow>
                      <TableCell colSpan={4} className="text-center text-muted-foreground">
                        No transactions in this period.
                      </TableCell>
                    </TableRow>
                  )}
                </TableBody>
              </Table>
            )}
          </div>
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => setDrillCategory(null)}>
              Close
            </Button>
            <Button
              onClick={() =>
                drillCategory &&
                navigate(`/transactions?category_id=${drillCategory.id}&start=${start}&end=${end}`)
              }
            >
              Review in Transactions
            </Button>
          </div>
        </DialogContent>
      </Dialog>

      <CategorizerWizard
        open={categorizeFor !== null}
        categoryName={categorizeFor ?? "Uncategorized"}
        start={start}
        end={end}
        onClose={() => setCategorizeFor(null)}
      />

      <MerchantDetailDialog
        merchantId={merchantDetail?.id ?? null}
        name={merchantDetail?.name ?? ""}
        start={start}
        end={end}
        onClose={() => setMerchantDetail(null)}
      />
    </>
  );
}
