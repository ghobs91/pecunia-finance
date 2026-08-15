import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { fmtMoney, fmtPct, fmtSigned, signClass } from "@/lib/format";
import { useDateRange } from "@/components/date-range-picker";
import { StatCard, SectionCard } from "@/components/stat-card";
import { SimpleLine } from "@/components/charts";
import { Alert, CaveatList } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import type { OverviewResponse } from "@/lib/types";
import { useState } from "react";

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
      api.get<{ metrics: { series: { date: string; net_worth: number | null }[] }; methodology: string; caveats: string[] }>(
        `/analytics/net-worth/history?start=${start}&end=${end}&interval=monthly`,
      ),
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

  if (isLoading) {
    return (
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {Array.from({ length: 8 }).map((_, i) => (
          <Skeleton key={i} className="h-28" />
        ))}
      </div>
    );
  }

  if (error || !data) {
    return <Alert variant="warning">Could not load the overview: {String(error)}</Alert>;
  }

  const cf = data.cash_flow;
  const sr = data.savings_rate;
  const nw = data.net_worth;
  const series = (history.data?.metrics.series ?? []).filter((s) => s.net_worth !== null);

  return (
    <>
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Overview</h1>
          <p className="text-sm text-muted-foreground">
            {start} → {end}
            {!cf.is_complete_period && <Badge variant="warning" className="ml-2">partial period</Badge>}
          </p>
        </div>
        <Button onClick={loadBrief} disabled={briefLoading} variant="outline" size="sm">
          {briefLoading ? "Generating…" : brief ? "Regenerate brief" : "Generate AI brief"}
        </Button>
      </div>

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard title="Net worth" value={fmtMoney(nw.net_worth)} sub={`Assets ${fmtMoney(nw.assets)} · Liabilities ${fmtMoney(nw.liabilities)}`} />
        <StatCard title="Cash available" value={fmtMoney(data.cash_available)} hint="Checking, savings, money market and CD balances" />
        <StatCard title="Investment value" value={fmtMoney(data.investment_value)} hint="Brokerage, retirement and HSA holdings + cash" />
        <StatCard title="Total liabilities" value={fmtMoney(data.liabilities)} valueClass="text-negative" hint="Credit cards, loans, mortgages (signed negative)" />
        <StatCard title="Income" value={fmtSigned(cf.income)} valueClass={signClass(cf.income)} sub={`${cf.transaction_count} non-transfer transactions`} />
        <StatCard title="Expenses" value={fmtSigned(cf.expenses)} valueClass={signClass(cf.expenses)} hint="Transfers excluded" />
        <StatCard title="Net cash flow" value={fmtSigned(cf.net_cash_flow)} valueClass={signClass(cf.net_cash_flow)} />
        <StatCard
          title="Savings rate"
          value={sr.savings_rate !== null ? fmtPct(sr.savings_rate) : "—"}
          sub="(income − expenses) ÷ income"
          hint={data.methodology.savings_rate}
        />
      </div>

      <div className="grid gap-4 lg:grid-cols-3">
        <SectionCard title="Net worth over time" subtitle={history.data?.methodology ?? ""} className="lg:col-span-2">
          <SimpleLine data={series} xKey="date" yKey="net_worth" />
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
                <span>{data.data_freshness.latest_import_at ? new Date(data.data_freshness.latest_import_at).toLocaleDateString() : "never"}</span>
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
        <SectionCard title="Household financial brief" subtitle="AI narrative over deterministic calculations — verify figures against the cards above">
          <div className="prose prose-sm max-w-none whitespace-pre-wrap text-sm leading-relaxed">{brief}</div>
        </SectionCard>
      )}
    </>
  );
}
