import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ArrowRight, ArrowUpRight, CheckCircle2, Circle } from "lucide-react";
import { api } from "@/lib/api";
import { fmtDate, fmtMoney, fmtPct, fmtSigned, signClass } from "@/lib/format";
import { useDateRange } from "@/components/date-range-picker";
import { StatCard, SectionCard } from "@/components/stat-card";
import { SimpleLine } from "@/components/charts";
import { Sparkline, trendPct } from "@/components/sparkline";
import { AlertsCard } from "@/components/alerts-card";
import { IncomeAllocationSection } from "@/components/income-allocation-sankey";
import { summarizeCoverage } from "@/lib/coverage";
import { PageHeader } from "@/components/page-header";
import { Alert, CaveatList } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useAccounts, visibleAccounts } from "@/lib/queries";
import { accountIcon } from "@/lib/nav";
import type { Budget, OverviewResponse } from "@/lib/types";
import { cn } from "@/lib/utils";

const SETUP_KEY = "pecunia.setup.dismissed";

export default function OverviewPage() {
  const { start, end } = useDateRange();
  const [brief, setBrief] = useState<string | null>(null);
  const [briefLoading, setBriefLoading] = useState(false);

  const { data, isLoading, error } = useQuery({
    queryKey: ["overview", start, end],
    queryFn: () => api.get<OverviewResponse>(`/dashboard/overview?start=${start}&end=${end}`),
  });

  const history = useQuery({
    queryKey: ["nw-history", start, end],
    queryFn: () =>
      api.get<{
        metrics: { series: { date: string; total_assets: number | null; net_worth: number | null }[] };
        methodology: string;
        caveats: string[];
      }>(`/analytics/net-worth/history?start=${start}&end=${end}&interval=monthly`),
  });

  const accounts = useAccounts();
  const budgets = useQuery({
    queryKey: ["budgets"],
    queryFn: () => api.get<Budget[]>("/budgets"),
    staleTime: 60_000,
  });

  const loadBrief = async () => {
    setBriefLoading(true);
    try {
      const resp = await api.post<{ narrative: string }>("/llm/brief", {
        date_range: { start, end },
      });
      setBrief(resp.narrative);
    } finally {
      setBriefLoading(false);
    }
  };

  // Balances belong to the range end, not to "today": the API returns that date
  // so a past window shows the numbers that were true at its end.
  const balanceAsOf = data?.as_of ?? end;
  const series = (history.data?.metrics.series ?? []).filter((s) => (s.total_assets ?? s.net_worth) !== null);
  const assetSeries = series.map((s) => s.total_assets);
  const chips = useMemo(() => visibleAccounts(accounts.data).slice(0, 4), [accounts.data]);

  if (isLoading) {
    return (
      <>
        <Skeleton className="h-9 w-64" />
        <Skeleton className="h-40" />
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {Array.from({ length: 8 }).map((_, i) => (
            <Skeleton key={i} className="h-28" />
          ))}
        </div>
      </>
    );
  }

  if (error || !data) {
    return <Alert variant="warning">Could not load the overview: {String(error)}</Alert>;
  }

  const cf = data.cash_flow;
  const sr = data.savings_rate;
  // A range wider than the household's history must not read as a full-period total.
  const coverage = summarizeCoverage(cf, cf.income);
  const ta = data.total_assets;
  const nw = data.net_worth;
  const assetTrend = trendPct(assetSeries);

  return (
    <>
      <PageHeader
        section="Household"
        title="Overview"
        description={
          <span className="flex flex-wrap items-center gap-2">
            <span className="tabular-nums">
              {fmtDate(start)} → {fmtDate(end)}
            </span>
            <span aria-hidden>·</span>
            <span>everything the household has, earns, and spends in this window</span>
            {!cf.is_complete_period && <Badge variant="warning">partial period</Badge>}
          </span>
        }
        actions={
          <Button
            onClick={loadBrief}
            disabled={briefLoading}
            variant="outline"
            size="sm"
            className="hidden sm:inline-flex"
          >
            {briefLoading ? "Generating…" : brief ? "Regenerate brief" : "Generate AI brief"}
          </Button>
        }
      />

      {/* Hero: the household's total assets — cash, investments, retirement
          and property equity — with the account breakdown one click away. */}
      <section
        aria-labelledby="total-assets-heading"
        className="rounded-xl border bg-gradient-to-br from-primary/[0.05] via-transparent to-transparent p-5 shadow-soft sm:p-6"
      >
        <div className="flex flex-col gap-6 lg:flex-row lg:items-end lg:justify-between">
          <div className="min-w-0">
            <h2
              id="total-assets-heading"
              className="text-2xs font-medium tracking-wide text-muted-foreground uppercase"
            >
              Total assets
            </h2>
            <div className="mt-1 flex flex-wrap items-end gap-x-3 gap-y-1">
              <span data-money className="text-4xl font-semibold tabular-nums tracking-tight">
                {fmtMoney(ta.total_assets)}
              </span>
              {assetTrend !== null && (
                <span
                  className={cn(
                    "mb-1 flex items-center gap-1 text-sm font-medium tabular-nums",
                    assetTrend >= 0 ? "text-positive" : "text-negative",
                  )}
                >
                  <ArrowUpRight className={cn("h-4 w-4", assetTrend < 0 && "rotate-90")} aria-hidden="true" />
                  {fmtPct(assetTrend)}
                  <span className="font-normal text-muted-foreground">in {series.length} months</span>
                </span>
              )}
            </div>
            <p className="mt-1 flex flex-wrap items-center gap-x-2 text-sm text-muted-foreground">
              <span data-money>{fmtMoney(ta.cash)}</span> cash
              <span aria-hidden="true">·</span>
              <span data-money>{fmtMoney(ta.investments)}</span> investments
              <span aria-hidden="true">·</span>
              <span data-money>{fmtMoney(ta.retirement)}</span> retirement
              <span aria-hidden="true">·</span>
              <span data-money>{fmtMoney(ta.property_equity)}</span> home equity
            </p>
            <p className="mt-1 text-xs text-muted-foreground">
              Net worth is <span data-money>{fmtMoney(nw.net_worth)}</span> after{" "}
              <span data-money className="text-negative">
                {fmtMoney(ta.other_liabilities)}
              </span>{" "}
              other liabilities.
            </p>
            <div className="mt-3 flex flex-wrap gap-2">
              <Button asChild size="sm" variant="outline">
                <Link to="/net-worth">
                  Asset detail <ArrowRight className="h-3.5 w-3.5" />
                </Link>
              </Button>
              <Button asChild size="sm" variant="ghost">
                <Link to="/transactions">All transactions</Link>
              </Button>
            </div>
          </div>

          {chips.length > 0 && (
            <div className="grid w-full shrink-0 grid-cols-2 gap-2 @container sm:max-w-md">
              {chips.map((account) => {
                const Icon = accountIcon(account.type);
                return (
                  <Link
                    key={account.id}
                    to={`/transactions?account_id=${account.id}`}
                    className="group flex items-center gap-2 rounded-lg border bg-background/70 px-2.5 py-2 transition-colors hover:border-primary/40 hover:bg-background"
                  >
                    <Icon className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-2xs text-muted-foreground">{account.name}</span>
                      <span
                        data-money
                        className={cn(
                          "block truncate text-xs font-medium tabular-nums",
                          (account.current_balance ?? 0) < 0 ? "text-negative" : "text-foreground",
                        )}
                      >
                        {fmtMoney(account.current_balance, 0)}
                      </span>
                    </span>
                    <ArrowUpRight
                      className="h-3 w-3 shrink-0 text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100"
                      aria-hidden="true"
                    />
                  </Link>
                );
              })}
            </div>
          )}
        </div>
        {assetSeries.length > 1 && (
          <div className="mt-4 border-t pt-3">
            <div className="flex items-baseline justify-between gap-3">
              <span className="text-2xs text-muted-foreground">Total assets over the window</span>
              <span className="text-2xs text-muted-foreground">{series.length} monthly snapshots</span>
            </div>
            {/* No area fill: at full card width a gradient wash reads as a banner,
                not a trend. A 1.75px line keeps the shape legible. */}
            <Sparkline
              values={assetSeries}
              width={960}
              height={40}
              className="mt-1 h-10 w-full"
              strokeWidth={1.75}
              area={false}
            />
            <details className="mt-1.5">
              <summary className="cursor-pointer text-2xs text-muted-foreground underline-offset-2 hover:text-foreground hover:underline">
                How this is computed
              </summary>
              <p className="mt-1 text-2xs leading-relaxed text-muted-foreground">
                {history.data?.methodology ?? "Monthly total-asset snapshots over the selected window."}
              </p>
            </details>
          </div>
        )}
      </section>

      <IncomeAllocationSection start={start} end={end} />

      <SetupChecklist
        hasAccounts={visibleAccounts(accounts.data).length > 0}
        hasTransactions={cf.transaction_count > 0}
        hasBudgets={(budgets.data?.length ?? 0) > 0}
        hasProperty={ta.property_count > 0}
      />

      <AlertsCard />

      <section aria-labelledby="balance-sheet-heading" className="space-y-3">
        <div className="flex items-end justify-between">
          <div>
            <h2 id="balance-sheet-heading" className="text-sm font-semibold">
              Balance sheet
            </h2>
            <p className="text-xs text-muted-foreground">
              As of {fmtDate(balanceAsOf)} — the end of the selected range.
            </p>
          </div>
          <Link
            to="/net-worth"
            className="text-xs text-muted-foreground underline underline-offset-2 hover:text-foreground"
          >
            Net worth detail
          </Link>
        </div>
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <StatCard
            title="Net worth"
            value={fmtMoney(nw.net_worth)}
            sub={`${fmtMoney(nw.assets)} assets · ${fmtMoney(nw.liabilities)} liabilities`}
            hint={data.methodology.net_worth}
            to="/net-worth"
          />
          <StatCard
            title="Cash available"
            value={fmtMoney(ta.cash)}
            hint="Checking, savings, money market and CD balances"
            to="/cash-planning"
          />
          <StatCard
            title="Investments"
            value={fmtMoney(ta.investments)}
            hint="Brokerage and HSA holdings + cash"
            to="/investments"
          />
          <StatCard
            title="Retirement"
            value={fmtMoney(ta.retirement)}
            hint="Retirement account balances"
            to="/investments"
          />
          <StatCard
            title="Home equity"
            value={fmtMoney(ta.property_equity)}
            sub={
              ta.property_count > 0
                ? `${fmtMoney(ta.property_value)} value − ${fmtMoney(ta.mortgage_balance)} mortgage`
                : "No property added yet"
            }
            hint={ta.property_count === 0 ? "Add your home under Settings → Property" : undefined}
            to="/settings?tab=property"
          />
          <StatCard
            title="Other liabilities"
            value={fmtMoney(ta.other_liabilities)}
            valueClass="text-negative"
            hint="Credit cards and loans not secured by a tracked property"
            to="/net-worth"
          />
        </div>
      </section>

      <section aria-labelledby="cash-flow-heading" className="space-y-3">
        <div className="flex items-end justify-between">
          <div>
            <h2 id="cash-flow-heading" className="text-sm font-semibold">
              Cash flow
            </h2>
            <p className="text-xs text-muted-foreground">
              Transfers between your own accounts are excluded.{" "}
              {!cf.is_complete_period &&
                "This window is partial, so totals are not comparable to a full period."}
            </p>
          </div>
          <Link
            to="/spending"
            className="text-xs text-muted-foreground underline underline-offset-2 hover:text-foreground"
          >
            Spending detail
          </Link>
        </div>
        {coverage.headline && <Alert variant="warning">{coverage.headline}</Alert>}
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <StatCard
            title="Income"
            value={fmtSigned(cf.income)}
            valueClass={signClass(cf.income)}
            sub={
              coverage.incomePerMonthWithIncome !== null
                ? `${fmtMoney(coverage.incomePerMonthWithIncome)}/month over ${cf.months_with_income} month${cf.months_with_income === 1 ? "" : "s"} with income`
                : `${cf.transaction_count} non-transfer transactions`
            }
            to="/transactions"
          />
          <StatCard
            title="Expenses"
            value={fmtSigned(cf.expenses)}
            valueClass={signClass(cf.expenses)}
            hint="Transfers excluded"
            to="/spending"
          />
          <StatCard
            title="Net cash flow"
            value={fmtSigned(cf.net_cash_flow)}
            valueClass={signClass(cf.net_cash_flow)}
            to="/spending"
          />
          <StatCard
            title="Savings rate"
            value={sr.savings_rate !== null ? fmtPct(sr.savings_rate) : "—"}
            sub="(income − expenses) ÷ income"
            hint={data.methodology.savings_rate}
            to="/spending"
          />
        </div>
      </section>

      {ta.breakdown.length > 0 && (
        <SectionCard
          title="What makes up your assets"
          subtitle={`Balances as of ${fmtDate(balanceAsOf)}; property equity uses the latest market value and linked mortgage balance.`}
        >
          <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
            {ta.breakdown.map((row) => (
              <div
                key={row.key}
                className="flex items-center justify-between rounded-md border px-3 py-2 text-sm"
              >
                <span className="text-muted-foreground">{row.label}</span>
                <span data-money className="font-medium tabular-nums">
                  {fmtMoney(row.value)}
                </span>
              </div>
            ))}
          </div>
        </SectionCard>
      )}

      <div className="grid gap-4 lg:grid-cols-3">
        <SectionCard
          title="Assets over time"
          subtitle={history.data?.methodology ?? ""}
          className="lg:col-span-2"
        >
          <SimpleLine data={series} xKey="date" yKey="total_assets" />
          <CaveatList caveats={history.data?.caveats ?? []} />
        </SectionCard>

        <div className="space-y-4">
          <SectionCard title="Data freshness">
            <div className="space-y-2 text-sm">
              <div className="flex items-center justify-between">
                <span className="text-muted-foreground">Overall quality</span>
                <Badge variant={data.data_freshness.overall_quality === "good" ? "positive" : "warning"}>
                  {data.data_freshness.overall_quality}
                </Badge>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-muted-foreground">Latest import</span>
                <span>
                  {data.data_freshness.latest_import_at
                    ? new Date(data.data_freshness.latest_import_at).toLocaleDateString()
                    : "never"}
                </span>
              </div>
              {data.data_freshness.issues.length > 0 && (
                <div className="border-t pt-2">
                  <CaveatList caveats={data.data_freshness.issues} />
                </div>
              )}
            </div>
          </SectionCard>
          {data.caveats.length > 0 && (
            <SectionCard title="Data caveats">
              <CaveatList caveats={data.caveats} />
            </SectionCard>
          )}
        </div>
      </div>

      {brief && (
        <SectionCard
          title="Household financial brief"
          subtitle="AI narrative over deterministic calculations — verify figures against the cards above"
        >
          <div className="prose prose-sm max-w-none whitespace-pre-wrap text-sm leading-relaxed">{brief}</div>
        </SectionCard>
      )}
    </>
  );
}

/**
 * First-run checklist. Only renders while something is still missing, and it is
 * dismissible — a checklist that never goes away is a nag.
 */
function SetupChecklist({
  hasAccounts,
  hasTransactions,
  hasBudgets,
  hasProperty,
}: {
  hasAccounts: boolean;
  hasTransactions: boolean;
  hasBudgets: boolean;
  hasProperty: boolean;
}) {
  const [dismissed, setDismissed] = useState(() => localStorage.getItem(SETUP_KEY) === "1");

  const steps = [
    { done: hasAccounts, label: "Add or import your accounts", to: "/settings?tab=accounts" },
    { done: hasTransactions, label: "Import transaction history", to: "/imports" },
    { done: hasBudgets, label: "Set a monthly budget", to: "/settings" },
    { done: hasProperty, label: "Add your home for equity tracking", to: "/settings?tab=property" },
  ];
  const remaining = steps.filter((step) => !step.done);
  if (dismissed || remaining.length === 0) return null;

  return (
    <section aria-labelledby="setup-heading" className="rounded-xl border border-dashed p-4">
      <div className="flex items-start justify-between gap-3">
        <div>
          <h2 id="setup-heading" className="text-sm font-semibold">
            Finish setting up — {steps.length - remaining.length} of {steps.length} done
          </h2>
          <p className="text-xs text-muted-foreground">
            Each step makes an existing page more accurate. Nothing here blocks you.
          </p>
        </div>
        <Button
          variant="ghost"
          size="sm"
          onClick={() => {
            localStorage.setItem(SETUP_KEY, "1");
            setDismissed(true);
          }}
        >
          Dismiss
        </Button>
      </div>
      <ul className="mt-3 grid gap-1.5 sm:grid-cols-2">
        {steps.map((step) => (
          <li key={step.label}>
            <Link
              to={step.to}
              className={cn(
                "flex items-center gap-2 rounded-md px-2 py-1.5 text-sm transition-colors hover:bg-accent",
                step.done && "text-muted-foreground",
              )}
            >
              {step.done ? (
                <CheckCircle2 className="h-4 w-4 shrink-0 text-positive" aria-hidden="true" />
              ) : (
                <Circle className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden="true" />
              )}
              <span className={cn("truncate", step.done && "line-through")}>{step.label}</span>
              {!step.done && (
                <ArrowRight
                  className="ms-auto h-3.5 w-3.5 shrink-0 text-muted-foreground"
                  aria-hidden="true"
                />
              )}
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}
