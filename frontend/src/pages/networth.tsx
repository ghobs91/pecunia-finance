import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { CHART_COLORS, Donut, SimpleLine } from "@/components/charts";
import { useDateRange } from "@/components/date-range-picker";
import { SectionCard } from "@/components/stat-card";
import { Alert, CaveatList } from "@/components/ui/alert";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { fmtMoney, fmtPct } from "@/lib/format";
import { PageHeader } from "@/components/page-header";

interface NetWorthResponse {
  history: {
    metrics: { series: { date: string; net_worth: number | null; coverage_fraction: number | null }[] };
    methodology: string;
    caveats: string[];
  };
  current: {
    metrics: {
      net_worth: number | null;
      assets: number | null;
      liabilities: number | null;
      property_value?: number | null;
      property_equity?: number | null;
      property_count?: number;
    };
  };
  total_assets?: {
    metrics: {
      total_assets: number;
      property_equity: number;
      property_value: number;
      mortgage_balance: number;
      properties: {
        property_id: string;
        name: string;
        market_value: number | null;
        mortgage_balance: number | null;
        equity: number | null;
        market_value_as_of: string | null;
        market_value_source: string | null;
        mortgage_linked: boolean;
      }[];
    };
    caveats: string[];
  };
  cash_allocation: {
    metrics: { total_cash: number | null; by_type: { type: string; total: number; share_of_cash: number | null; accounts: { name: string; balance: number }[] }[] };
    caveats: string[];
  };
  asset_allocation: {
    metrics: { total_investable_value: number | null; allocation: { asset_class: string; market_value: number; share: number | null }[]; securities: { name: string; ticker: string | null; asset_class: string; market_value: number }[] };
    caveats: string[];
  };
  methodology: string;
  caveats: string[];
}

const TYPE_LABELS: Record<string, string> = {
  checking: "Checking",
  savings: "Savings",
  money_market: "Money market",
  certificate_of_deposit: "CDs",
  brokerage: "Brokerage",
  retirement: "Retirement",
  hsa: "HSA",
  credit_card: "Credit cards",
  loan: "Loans",
  mortgage: "Mortgage",
  other_asset: "Other assets",
  other_liability: "Other liabilities",
};

export default function NetWorthPage() {
  const { start, end } = useDateRange();
  const queryClient = useQueryClient();
  const [backfillNote, setBackfillNote] = useState<string | null>(null);
  const { data, isLoading, error } = useQuery({
    queryKey: ["networth-page", start, end],
    queryFn: () => api.get<NetWorthResponse>(`/dashboard/net-worth?start=${start}&end=${end}`),
  });

  type BackfillResult = {
    created: number;
    accounts: number;
    skipped: number;
    start: string;
    end: string;
    bases?: Record<string, number>;
    warnings?: string[];
  };

  const backfill = useMutation({
    mutationFn: () => api.post<BackfillResult>("/accounts/snapshots/backfill", { days: 365 }),
    onSuccess: (r) => {
      const summary =
        r.created > 0
          ? `Built ${r.created} daily balance snapshots for ${r.accounts} account${r.accounts === 1 ? "" : "s"} (${r.start} → ${r.end}).`
          : "Every day in the window already has a snapshot — nothing to rebuild.";
      setBackfillNote([summary, ...(r.warnings ?? [])].join(" "));
      void queryClient.invalidateQueries({ queryKey: ["networth-page"] });
      void queryClient.invalidateQueries({ queryKey: ["overview"] });
    },
  });

  if (isLoading) return <Skeleton className="h-[600px]" />;
  if (error || !data) return <Alert variant="warning">Could not load net worth: {String(error)}</Alert>;

  const series = data.history.metrics.series;
  const hasHistory = series.some((s) => (s.coverage_fraction ?? 0) > 0);
  const byType = data.cash_allocation.metrics.by_type ?? [];
  const alloc = data.asset_allocation.metrics.allocation ?? [];
  const donut = alloc.map((a, i) => ({
    name: a.asset_class,
    value: a.market_value,
    color: CHART_COLORS[i % CHART_COLORS.length],
  }));

  return (
    <>
      <PageHeader
        section="Plan"
        title="Assets & net worth"
        description={
          <>
            Current net worth <span data-money>{fmtMoney(data.current.metrics.net_worth)}</span> · {start} → {end}
          </>
        }
      />

      <div className="grid gap-4 sm:grid-cols-3">
        <SectionCard title="Net worth">
          <div className="text-2xl font-semibold tabular-nums">{fmtMoney(data.current.metrics.net_worth)}</div>
        </SectionCard>
        <SectionCard title="Assets">
          <div className="text-2xl font-semibold tabular-nums text-positive">{fmtMoney(data.current.metrics.assets)}</div>
        </SectionCard>
        <SectionCard title="Liabilities">
          <div className="text-2xl font-semibold tabular-nums text-negative">{fmtMoney(data.current.metrics.liabilities)}</div>
        </SectionCard>
      </div>

      {(data.total_assets?.metrics.properties.length ?? 0) > 0 && (
        <SectionCard
          title="Property"
          subtitle="Market value from Zillow or Redfin via RealtyAPI, less the balance of the mortgage account linked to each property."
        >
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Property</TableHead>
                <TableHead>Market value</TableHead>
                <TableHead>Mortgage</TableHead>
                <TableHead>Equity</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.total_assets?.metrics.properties.map((p) => (
                <TableRow key={p.property_id}>
                  <TableCell>
                    <div className="font-medium">{p.name}</div>
                    <div className="text-xs text-muted-foreground">
                      {p.market_value_source === "zestimate"
                        ? "Zestimate"
                        : p.market_value_source === "assessor"
                          ? "Assessor record"
                          : p.market_value_source === "manual"
                            ? "Manual value"
                            : "No value yet"}
                      {p.market_value_as_of ? ` · ${p.market_value_as_of}` : ""}
                      {p.mortgage_linked ? "" : " · no mortgage linked"}
                    </div>
                  </TableCell>
                  <TableCell data-money className="tabular-nums">{fmtMoney(p.market_value)}</TableCell>
                  <TableCell data-money className="tabular-nums">{fmtMoney(p.mortgage_balance)}</TableCell>
                  <TableCell data-money className="tabular-nums font-medium">{fmtMoney(p.equity)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          <CaveatList caveats={data.total_assets?.caveats ?? []} />
        </SectionCard>
      )}

      <SectionCard title="Net worth time series" subtitle={data.history.methodology}>
        {backfillNote && <Alert>{backfillNote}</Alert>}
        {!hasHistory && (
          <div className="mb-3 rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm dark:border-amber-800 dark:bg-amber-950">
            <div className="font-medium">No balance history yet</div>
            <p className="mt-1 text-xs text-muted-foreground">
              The series is built from dated balance snapshots. A household fed by CSV imports has none until they are
              derived from transactions — the daily job adds one per day from here on.
            </p>
            <Button size="sm" className="mt-2" disabled={backfill.isPending} onClick={() => backfill.mutate()}>
              {backfill.isPending ? "Building history…" : "Build history from transactions"}
            </Button>
            {backfill.error ? (
              <p className="mt-2 text-xs text-negative">Could not build history: {String(backfill.error)}</p>
            ) : null}
          </div>
        )}
        <SimpleLine data={series} xKey="date" yKey="net_worth" />
        <div className="mt-2 grid gap-1">
          <CaveatList caveats={data.history.caveats} />
          {series.some((s) => (s.coverage_fraction ?? 1) < 1) && (
            <p className="text-xs text-muted-foreground">
              Some points have partial account coverage — see coverage_fraction per point in the API response.
            </p>
          )}
        </div>
      </SectionCard>

      <div className="grid gap-4 lg:grid-cols-2">
        <SectionCard title="Cash distribution" subtitle={data.cash_allocation.caveats.join(" ")}>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Type</TableHead>
                <TableHead className="text-right">Balance</TableHead>
                <TableHead className="text-right">Share of cash</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {byType.map((t) => (
                <TableRow key={t.type}>
                  <TableCell>{TYPE_LABELS[t.type] ?? t.type}</TableCell>
                  <TableCell data-money className="text-right tabular-nums">{fmtMoney(t.total)}</TableCell>
                  <TableCell className="text-right tabular-nums">{fmtPct(t.share_of_cash)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </SectionCard>

        <SectionCard title="Asset allocation" subtitle={data.asset_allocation.caveats.join(" ")}>
          <Donut data={donut} height={240} />
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Asset class</TableHead>
                <TableHead className="text-right">Value</TableHead>
                <TableHead className="text-right">Share</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {alloc.map((a) => (
                <TableRow key={a.asset_class}>
                  <TableCell className="capitalize">{a.asset_class.replaceAll("_", " ")}</TableCell>
                  <TableCell data-money className="text-right tabular-nums">{fmtMoney(a.market_value)}</TableCell>
                  <TableCell className="text-right tabular-nums">{fmtPct(a.share)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </SectionCard>
      </div>

      <SectionCard title="Holdings by security">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Security</TableHead>
              <TableHead>Asset class</TableHead>
              <TableHead className="text-right">Market value</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {data.asset_allocation.metrics.securities.map((s) => (
              <TableRow key={s.name}>
                <TableCell>
                  {s.name} {s.ticker && <span className="text-muted-foreground">({s.ticker})</span>}
                </TableCell>
                <TableCell className="capitalize">{s.asset_class.replaceAll("_", " ")}</TableCell>
                <TableCell data-money className="text-right tabular-nums">{fmtMoney(s.market_value)}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </SectionCard>

      {data.caveats.length > 0 && (
        <SectionCard title="Data caveats">
          <CaveatList caveats={data.caveats} />
        </SectionCard>
      )}
    </>
  );
}
