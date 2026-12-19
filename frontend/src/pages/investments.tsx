import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { CHART_COLORS, Donut } from "@/components/charts";
import { useDateRange } from "@/components/date-range-picker";
import { SectionCard, StatCard } from "@/components/stat-card";
import { Alert, CaveatList } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { fmtDate, fmtMoney, fmtPct, fmtPctPoints } from "@/lib/format";
import type { InvestmentsResponse } from "@/lib/types";
import { PageHeader } from "@/components/page-header";

type AccountRow = {
  account_id: string;
  name: string;
  type: string;
  start_date: string | null;
  end_date: string | null;
  start_value: number | null;
  end_value: number | null;
  net_contributions: number | null;
  gain: number | null;
  simple_return: number | null;
  time_weighted_return: number | null;
  annualized_return: number | null;
  money_weighted_return?: number | null;
  sub_periods: number;
};

type PositionRow = {
  security_id: string;
  name: string;
  ticker: string | null;
  asset_class: string;
  quantity: number | null;
  cost_basis: number | null;
  market_value: number | null;
  unrealized_gain: number | null;
  unrealized_return: number | null;
  realized_gain: number | null;
  income: number | null;
  fees: number | null;
};

const signedClass = (value: number | null | undefined) =>
  (value ?? 0) > 0 ? "text-positive" : (value ?? 0) < 0 ? "text-negative" : "";

export default function InvestmentsPage() {
  const { start, end } = useDateRange();
  const { data, isLoading, error } = useQuery({
    queryKey: ["investments", start, end],
    queryFn: () => api.get<InvestmentsResponse>(`/dashboard/investments?start=${start}&as_of=${end}`),
  });

  if (isLoading) return <Skeleton className="h-[600px]" />;
  if (error || !data) return <Alert variant="warning">Could not load investments: {String(error)}</Alert>;

  const alloc = data.allocation.metrics as {
    total_investable_value: number;
    allocation: { asset_class: string; market_value: number; share: number | null }[];
    securities: { name: string; ticker: string | null; asset_class: string; market_value: number }[];
    uninvested_cash: number;
    unclassified_value: number;
    unclassified_accounts: { account_id: string; name: string; market_value: number }[];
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

  const perf = data.performance.metrics as {
    totals: {
      start_value: number | null;
      end_value: number | null;
      net_contributions: number | null;
      gain: number | null;
      simple_return: number | null;
      time_weighted_return: number | null;
      annualized_return: number | null;
      money_weighted_return: number | null;
      sub_periods: number;
    };
    accounts: AccountRow[];
    positions: PositionRow[];
    position_totals: {
      cost_basis: number | null;
      market_value: number | null;
      unrealized_gain: number | null;
      realized_gain: number | null;
      income: number | null;
      fees: number | null;
    };
    flow_count: number;
    snapshot_points: number;
  };
  const totals = perf.totals;

  const donut = alloc.allocation.map((a, i) => ({
    name: a.asset_class.replaceAll("_", " "),
    value: a.market_value,
    color: CHART_COLORS[i % CHART_COLORS.length],
  }));

  return (
    <>
      <PageHeader
        section="Plan"
        title="Investments"
        description={
          <>
            <span data-money>{fmtMoney(alloc.total_investable_value)}</span> investable · performance{" "}
            {fmtDate(start)} → {fmtDate(end)}
          </>
        }
      />

      <div className="grid grid-cols-2 gap-3 sm:gap-4 xl:grid-cols-4">
        <StatCard
          title="Portfolio change"
          value={fmtMoney(totals.gain)}
          valueClass={signedClass(totals.gain)}
          sub={`${fmtMoney(totals.start_value)} → ${fmtMoney(totals.end_value)}`}
        />
        <StatCard
          title="Net contributions"
          value={fmtMoney(totals.net_contributions)}
          valueClass={signedClass(totals.net_contributions)}
          sub={`${perf.flow_count} recorded flow${perf.flow_count === 1 ? "" : "s"}`}
          hint="Money moved in from outside the portfolio. It is subtracted from the change in value, so it is never counted as performance."
        />
        <StatCard
          title="Time-weighted return"
          value={totals.time_weighted_return === null ? "—" : fmtPct(totals.time_weighted_return)}
          valueClass={signedClass(totals.time_weighted_return)}
          sub={`annualized ${totals.annualized_return === null ? "—" : fmtPct(totals.annualized_return)}`}
          hint="Chained sub-period returns between balance snapshots. Ignores when money was added, so it measures the portfolio, not your timing."
        />
        <StatCard
          title="Money-weighted return"
          value={totals.money_weighted_return === null ? "—" : fmtPct(totals.money_weighted_return)}
          valueClass={signedClass(totals.money_weighted_return)}
          sub="annualized, includes your deposit timing"
          hint="Internal rate of return on dated contributions, withdrawals and the ending value (XIRR)."
        />
      </div>

      {perf.flow_count === 0 && (
        <p className="text-xs text-muted-foreground">
          No contributions or withdrawals in this window, so both returns measure the same thing. Record
          deposits as contributions and they separate.
        </p>
      )}

      <div className="grid gap-4 lg:grid-cols-2">
        <SectionCard title="Asset allocation" methodology={data.allocation.methodology}>
          <Donut data={donut} height={260} />
          <div className="mt-2 flex flex-wrap gap-2">
            <Badge variant="secondary">Uninvested cash: {fmtMoney(alloc.uninvested_cash)}</Badge>
            {alloc.unclassified_value > 0 && (
              <Badge variant="secondary">
                Unclassified: {fmtMoney(alloc.unclassified_value)} ({alloc.unclassified_accounts.length} account
                {alloc.unclassified_accounts.length === 1 ? "" : "s"} without holdings)
              </Badge>
            )}
            <Badge variant="secondary">{alloc.by_account.length} investment account(s)</Badge>
          </div>
        </SectionCard>

        <SectionCard title="Target vs actual allocation" methodology={data.drift.methodology}>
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
              Classes ≥ 5 points off target are flagged.
            </p>
          )}
        </SectionCard>
      </div>

      <SectionCard
        title="Performance by account"
      >
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Account</TableHead>
              <TableHead>Window</TableHead>
              <TableHead className="text-right">Opening</TableHead>
              <TableHead className="text-right">Ending</TableHead>
              <TableHead className="text-right">Contributions</TableHead>
              <TableHead className="text-right">Change</TableHead>
              <TableHead className="text-right">TWR</TableHead>
              <TableHead className="text-right">Money-weighted</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {perf.accounts.map((a) => (
              <TableRow key={a.account_id}>
                <TableCell className="font-medium">{a.name}</TableCell>
                <TableCell className="text-muted-foreground">
                  {a.start_date ? `${fmtDate(a.start_date)} → ${fmtDate(a.end_date ?? a.start_date)}` : "—"}
                </TableCell>
                <TableCell data-money className="text-right tabular-nums">{fmtMoney(a.start_value)}</TableCell>
                <TableCell data-money className="text-right tabular-nums">{fmtMoney(a.end_value)}</TableCell>
                <TableCell className={`text-right tabular-nums ${signedClass(a.net_contributions)}`}>
                  {fmtMoney(a.net_contributions)}
                </TableCell>
                <TableCell data-money className={`text-right tabular-nums ${signedClass(a.gain)}`}>{fmtMoney(a.gain)}</TableCell>
                <TableCell className="text-right tabular-nums">
                  {a.time_weighted_return === null ? "—" : fmtPct(a.time_weighted_return)}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {a.money_weighted_return === null || a.money_weighted_return === undefined
                    ? "—"
                    : fmtPct(a.money_weighted_return)}
                </TableCell>
              </TableRow>
            ))}
            {perf.accounts.length === 0 && (
              <TableRow>
                <TableCell colSpan={8} className="text-center text-muted-foreground">
                  No investment accounts in scope.
                </TableCell>
              </TableRow>
            )}
          </TableBody>
        </Table>
        <CaveatList caveats={data.performance.caveats} collapsible />
      </SectionCard>

      <SectionCard
        title="Positions, cost basis and realized gains"
      >
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Security</TableHead>
              <TableHead className="text-right">Quantity</TableHead>
              <TableHead className="text-right">Cost basis</TableHead>
              <TableHead className="text-right">Market value</TableHead>
              <TableHead className="text-right">Unrealized</TableHead>
              <TableHead className="text-right">Realized</TableHead>
              <TableHead className="text-right">Income</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {perf.positions.map((p) => (
              <TableRow key={p.security_id}>
                <TableCell>
                  <span className="font-medium">{p.name}</span>
                  {p.ticker && <span className="text-muted-foreground"> ({p.ticker})</span>}
                </TableCell>
                <TableCell className="text-right tabular-nums">{p.quantity ?? "—"}</TableCell>
                <TableCell data-money className="text-right tabular-nums">{fmtMoney(p.cost_basis)}</TableCell>
                <TableCell data-money className="text-right tabular-nums">{fmtMoney(p.market_value)}</TableCell>
                <TableCell className={`text-right tabular-nums ${signedClass(p.unrealized_gain)}`}>
                  {fmtMoney(p.unrealized_gain)}
                  {p.unrealized_return !== null && (
                    <span className="ml-1 text-xs text-muted-foreground">{fmtPct(p.unrealized_return)}</span>
                  )}
                </TableCell>
                <TableCell className={`text-right tabular-nums ${signedClass(p.realized_gain)}`}>
                  {fmtMoney(p.realized_gain)}
                </TableCell>
                <TableCell data-money className="text-right tabular-nums">{fmtMoney(p.income)}</TableCell>
              </TableRow>
            ))}
            {perf.positions.length === 0 && (
              <TableRow>
                <TableCell colSpan={7} className="text-center text-muted-foreground">
                  No investment transactions in this window.
                </TableCell>
              </TableRow>
            )}
            {perf.positions.length > 0 && (
              <TableRow>
                <TableCell className="font-medium">Total</TableCell>
                <TableCell />
                <TableCell data-money className="text-right tabular-nums">{fmtMoney(perf.position_totals.cost_basis)}</TableCell>
                <TableCell data-money className="text-right tabular-nums">{fmtMoney(perf.position_totals.market_value)}</TableCell>
                <TableCell className={`text-right tabular-nums ${signedClass(perf.position_totals.unrealized_gain)}`}>
                  {fmtMoney(perf.position_totals.unrealized_gain)}
                </TableCell>
                <TableCell className={`text-right tabular-nums ${signedClass(perf.position_totals.realized_gain)}`}>
                  {fmtMoney(perf.position_totals.realized_gain)}
                </TableCell>
                <TableCell data-money className="text-right tabular-nums">{fmtMoney(perf.position_totals.income)}</TableCell>
              </TableRow>
            )}
          </TableBody>
        </Table>
      </SectionCard>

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
                <TableCell data-money className="text-right tabular-nums">{fmtMoney(s.market_value)}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </SectionCard>
    </>
  );
}
