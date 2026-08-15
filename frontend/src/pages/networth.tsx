import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { CHART_COLORS, Donut, SimpleLine } from "@/components/charts";
import { useDateRange } from "@/components/date-range-picker";
import { SectionCard } from "@/components/stat-card";
import { Alert, CaveatList } from "@/components/ui/alert";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { fmtMoney, fmtPct } from "@/lib/format";

interface NetWorthResponse {
  history: {
    metrics: { series: { date: string; net_worth: number | null; coverage_fraction: number | null }[] };
    methodology: string;
    caveats: string[];
  };
  current: { metrics: { net_worth: number | null; assets: number | null; liabilities: number | null } };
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
  const { data, isLoading, error } = useQuery({
    queryKey: ["networth-page", start, end],
    queryFn: () => api.get<NetWorthResponse>(`/dashboard/net-worth?start=${start}&end=${end}`),
  });

  if (isLoading) return <Skeleton className="h-[600px]" />;
  if (error || !data) return <Alert variant="warning">Could not load net worth: {String(error)}</Alert>;

  const series = data.history.metrics.series;
  const byType = data.cash_allocation.metrics.by_type ?? [];
  const alloc = data.asset_allocation.metrics.allocation ?? [];
  const donut = alloc.map((a, i) => ({
    name: a.asset_class,
    value: a.market_value,
    color: CHART_COLORS[i % CHART_COLORS.length],
  }));

  return (
    <>
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Assets & net worth</h1>
        <p className="text-sm text-muted-foreground">
          Current net worth {fmtMoney(data.current.metrics.net_worth)} · {start} → {end}
        </p>
      </div>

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

      <SectionCard title="Net worth time series" subtitle={data.history.methodology}>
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
                  <TableCell className="text-right tabular-nums">{fmtMoney(t.total)}</TableCell>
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
                  <TableCell className="text-right tabular-nums">{fmtMoney(a.market_value)}</TableCell>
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
                <TableCell className="text-right tabular-nums">{fmtMoney(s.market_value)}</TableCell>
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
