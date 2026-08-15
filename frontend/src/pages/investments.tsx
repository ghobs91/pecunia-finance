import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { CHART_COLORS, Donut } from "@/components/charts";
import { SectionCard } from "@/components/stat-card";
import { Alert, CaveatList } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { fmtMoney, fmtPct, fmtPctPoints } from "@/lib/format";
import type { InvestmentsResponse } from "@/lib/types";

export default function InvestmentsPage() {
  const { data, isLoading, error } = useQuery({
    queryKey: ["investments"],
    queryFn: () => api.get<InvestmentsResponse>(`/dashboard/investments`),
  });

  if (isLoading) return <Skeleton className="h-[600px]" />;
  if (error || !data) return <Alert variant="warning">Could not load investments: {String(error)}</Alert>;

  const alloc = data.allocation.metrics as {
    total_investable_value: number;
    allocation: { asset_class: string; market_value: number; share: number | null }[];
    securities: { name: string; ticker: string | null; asset_class: string; market_value: number }[];
    uninvested_cash: number;
    by_account: { account_id: string; market_value: number }[];
  };
  const drift = (data.drift.metrics.drift as {
    target_id: string;
    name: string;
    asset_class: string;
    target_percent: number;
    actual_percent: number;
    actual_value: number;
    target_value: number;
    drift_percentage_points: number;
    drift_value: number;
  }[]) ?? [];

  const donut = alloc.allocation.map((a, i) => ({
    name: a.asset_class.replaceAll("_", " "),
    value: a.market_value,
    color: CHART_COLORS[i % CHART_COLORS.length],
  }));

  return (
    <>
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Investments</h1>
        <p className="text-sm text-muted-foreground">
          Total investable value {fmtMoney(alloc.total_investable_value)} · allocation targets vs actuals
        </p>
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <SectionCard title="Asset allocation" subtitle={data.allocation.methodology}>
          <Donut data={donut} height={260} />
          <div className="mt-2 flex flex-wrap gap-2">
            <Badge variant="secondary">Uninvested cash: {fmtMoney(alloc.uninvested_cash)}</Badge>
            <Badge variant="secondary">{alloc.by_account.length} investment account(s)</Badge>
          </div>
        </SectionCard>

        <SectionCard title="Target vs actual allocation" subtitle={data.drift.methodology}>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Target</TableHead>
                <TableHead className="text-right">Target</TableHead>
                <TableHead className="text-right">Actual</TableHead>
                <TableHead className="text-right">Drift</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {drift.map((d) => {
                const beyond = Math.abs(d.drift_percentage_points) >= 0.05;
                return (
                  <TableRow key={d.target_id}>
                    <TableCell>{d.name}</TableCell>
                    <TableCell className="text-right tabular-nums">{fmtPct(d.target_percent)}</TableCell>
                    <TableCell className="text-right tabular-nums">{fmtPct(d.actual_percent)}</TableCell>
                    <TableCell className="text-right tabular-nums">
                      <Badge variant={beyond ? "warning" : "secondary"}>{fmtPctPoints(d.drift_percentage_points)}</Badge>
                    </TableCell>
                  </TableRow>
                );
              })}
              {drift.length === 0 && (
                <TableRow>
                  <TableCell colSpan={4} className="text-center text-muted-foreground">
                    No allocation targets configured. Add some in Settings.
                  </TableCell>
                </TableRow>
              )}
            </TableBody>
          </Table>
          {drift.length > 0 && (
            <p className="mt-2 text-xs text-muted-foreground">
              Classes ≥ 5 percentage points off target are flagged. Rebalancing is a decision for the household — this
              tool does not give prescriptive security-level advice.
            </p>
          )}
          <CaveatList caveats={data.caveats} />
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
            {alloc.securities.map((s) => (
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
    </>
  );
}
