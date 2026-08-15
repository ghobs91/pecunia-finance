import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { useDateRange } from "@/components/date-range-picker";
import { SectionCard, StatCard } from "@/components/stat-card";
import { Alert, CaveatList } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { fmtMoney, signClass } from "@/lib/format";
import type { CashPlanningResponse } from "@/lib/types";

export default function CashPlanningPage() {
  const { start, end } = useDateRange();
  const [months, setMonths] = useState<string>("");
  const [expectedIncome, setExpectedIncome] = useState<string>("");
  const [largeExpense, setLargeExpense] = useState<string>("");

  const scenarioMonths = months ? Number(months) : undefined;

  const { data, isLoading, error } = useQuery({
    queryKey: ["cash-planning", start, end],
    queryFn: () => api.get<CashPlanningResponse>(`/dashboard/cash-planning`),
  });

  const scenario = useQuery({
    queryKey: ["scenario", scenarioMonths],
    queryFn: () =>
      api.get<{ metrics: Record<string, unknown> }>(`/analytics/emergency-fund${scenarioMonths ? `?target_months=${scenarioMonths}` : ""}`),
    enabled: scenarioMonths !== undefined,
  });

  if (isLoading) return <Skeleton className="h-[600px]" />;
  if (error || !data) return <Alert variant="warning">Could not load cash planning: {String(error)}</Alert>;

  const reserve = data.reserve_position.metrics as {
    cash_reserve: number;
    essential_monthly_spend: number;
    target_months: number;
    emergency_fund_target: number;
    surplus_vs_target: number;
    months_covered: number | null;
  };
  const projection = data.projection.metrics as {
    current_cash: number;
    projected_month_end_cash: number;
    days_remaining_in_month: number;
    upcoming_obligations: { rule_id: string; name: string | null; next_expected_date: string | null; expected_amount: number }[];
    upcoming_obligations_total: number;
    expected_income_remaining: number;
    expected_expenses_remaining: number;
  };
  const recurringCandidates = (data.recurring.metrics.candidates as { name: string; average_amount: number; distinct_months: number }[]) ?? [];
  const scenarioReserve = scenario.data?.metrics as Partial<typeof reserve> | undefined;

  const displayed = scenarioReserve?.surplus_vs_target !== undefined ? scenarioReserve : reserve;

  return (
    <>
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Cash planning</h1>
        <p className="text-sm text-muted-foreground">
          Emergency-fund position, upcoming obligations, and a month-end projection. Estimates, not guarantees.
        </p>
      </div>

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard
          title="Cash reserve"
          value={fmtMoney(displayed.cash_reserve)}
          hint="Balances in configured reserve account types"
        />
        <StatCard
          title="Essential monthly spend"
          value={fmtMoney(displayed.essential_monthly_spend)}
          hint={data.reserve_position.methodology}
        />
        <StatCard title="Emergency-fund target" value={fmtMoney(displayed.emergency_fund_target)} sub={`${displayed.target_months} months × essential spend`} />
        <StatCard
          title="Above / below target"
          value={fmtMoney(displayed.surplus_vs_target)}
          valueClass={signClass(displayed.surplus_vs_target)}
          sub={`≈ ${displayed.months_covered !== null && displayed.months_covered !== undefined ? displayed.months_covered.toFixed(1) : "—"} months covered`}
        />
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <SectionCard title="Projected end-of-month cash" subtitle={data.projection.methodology}>
          <div className="grid grid-cols-2 gap-4 text-sm">
            <div>
              <div className="text-muted-foreground">Current cash</div>
              <div className="text-lg font-semibold tabular-nums">{fmtMoney(projection.current_cash)}</div>
            </div>
            <div>
              <div className="text-muted-foreground">Projected month-end</div>
              <div className={`text-lg font-semibold tabular-nums ${signClass(projection.projected_month_end_cash)}`}>
                {fmtMoney(projection.projected_month_end_cash)}
              </div>
            </div>
            <div>
              <div className="text-muted-foreground">Expected income remaining</div>
              <div className="tabular-nums">{fmtMoney(projection.expected_income_remaining)}</div>
            </div>
            <div>
              <div className="text-muted-foreground">Expected expenses remaining</div>
              <div className="tabular-nums">{fmtMoney(projection.expected_expenses_remaining)}</div>
            </div>
          </div>
          <div className="mt-4">
            <div className="mb-1 text-sm font-medium">Upcoming recurring obligations</div>
            {projection.upcoming_obligations.length === 0 ? (
              <p className="text-sm text-muted-foreground">None scheduled through month end.</p>
            ) : (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Name</TableHead>
                    <TableHead>Due</TableHead>
                    <TableHead className="text-right">Amount</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {projection.upcoming_obligations.map((o) => (
                    <TableRow key={o.rule_id}>
                      <TableCell>{o.name ?? "—"}</TableCell>
                      <TableCell>{o.next_expected_date ?? "—"}</TableCell>
                      <TableCell className="text-right tabular-nums text-negative">{fmtMoney(o.expected_amount)}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </div>
          <CaveatList caveats={data.projection.caveats} />
        </SectionCard>

        <div className="space-y-4">
          <SectionCard title="Scenario planner" subtitle="Adjust assumptions to explore outcomes. These are estimates only.">
            <div className="space-y-3">
              <div className="space-y-1">
                <Label>Emergency-fund target (months)</Label>
                <Input type="number" min={0} max={60} step={0.5} placeholder={String(reserve.target_months)} value={months} onChange={(e) => setMonths(e.target.value)} />
              </div>
              <div className="space-y-1">
                <Label>Expected monthly income (not yet wired to projection)</Label>
                <Input type="number" min={0} placeholder="e.g. 6000" value={expectedIncome} onChange={(e) => setExpectedIncome(e.target.value)} />
              </div>
              <div className="space-y-1">
                <Label>Planned large expense (not yet wired to projection)</Label>
                <Input type="number" min={0} placeholder="e.g. 4000" value={largeExpense} onChange={(e) => setLargeExpense(e.target.value)} />
              </div>
              {scenarioMonths !== undefined && scenario.data && (
                <Alert>
                  At {scenarioMonths} months, the target is {fmtMoney(scenarioReserve?.emergency_fund_target)} —{" "}
                  {fmtMoney(scenarioReserve?.surplus_vs_target)} vs target.
                </Alert>
              )}
              <Button variant="outline" size="sm" onClick={() => { setMonths(""); setExpectedIncome(""); setLargeExpense(""); }}>
                Reset
              </Button>
            </div>
          </SectionCard>

          <SectionCard title="Detected recurring expenses" subtitle={data.recurring.methodology}>
            {recurringCandidates.length === 0 ? (
              <p className="text-sm text-muted-foreground">No candidates detected yet.</p>
            ) : (
              <ul className="space-y-1 text-sm">
                {recurringCandidates.slice(0, 10).map((c, i) => (
                  <li key={i} className="flex justify-between">
                    <span>{c.name}</span>
                    <span className="tabular-nums text-muted-foreground">
                      {fmtMoney(c.average_amount)}/mo × {c.distinct_months} mo
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </SectionCard>
        </div>
      </div>

      {data.caveats.length > 0 && (
        <SectionCard title="Data caveats">
          <CaveatList caveats={data.caveats} />
        </SectionCard>
      )}
    </>
  );
}
