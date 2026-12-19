import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { AlertTriangle, ArrowRight, RefreshCw, Sparkles } from "lucide-react";
import { api } from "@/lib/api";
import { PageHeader } from "@/components/page-header";
import { SectionCard } from "@/components/stat-card";
import { Money } from "@/components/money";
import { Markdown } from "@/components/markdown";
import { Alert, CaveatList } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { fmtDate, fmtPct } from "@/lib/format";
import type {
  AdvisorProfileFields,
  AdvisorProfileResponse,
  AdvisorReportResponse,
  AllocationPlan,
  RiskTolerance,
  SavingsOpportunity,
  SavingsReview,
  TaxBreakOpportunity,
  TaxBreakPlan,
  TaxBreakReview,
} from "@/lib/types";

const KIND_LABELS: Record<string, string> = {
  subscription_review: "Recurring charge",
  overlapping_subscriptions: "Overlapping services",
  spending_growth: "Category growth",
  fees: "Fees",
  purchase_frequency: "Purchase frequency",
};

const RISK_COPY: Record<RiskTolerance, string> = {
  conservative: "Lower volatility, more bonds",
  moderate: "Middle of the historical range",
  aggressive: "Higher volatility, more equity",
};

export default function AdvisorPage() {
  const qc = useQueryClient();
  const profileQuery = useQuery({
    queryKey: ["advisor-profile"],
    queryFn: () => api.get<AdvisorProfileResponse>("/advisor/profile"),
  });
  const savingsQuery = useQuery({
    queryKey: ["advisor-savings"],
    queryFn: () => api.get<SavingsReview>("/advisor/savings-opportunities"),
  });
  const planQuery = useQuery({
    queryKey: ["advisor-plan"],
    queryFn: () => api.get<AllocationPlan>("/advisor/allocation-plan"),
    retry: false,
  });
  const taxQuery = useQuery({
    queryKey: ["advisor-tax-breaks"],
    queryFn: () => api.get<TaxBreakReview>("/advisor/tax-breaks"),
  });

  const [form, setForm] = useState<AdvisorProfileFields | null>(null);
  const [showForm, setShowForm] = useState(false);

  useEffect(() => {
    if (profileQuery.data && form === null) {
      setForm(
        profileQuery.data.profile ?? {
          birth_year: null,
          partner_birth_year: null,
          retirement_age: 65,
          risk_tolerance: "moderate",
          dependents: 0,
          annual_income_override: null,
          essential_monthly_override: null,
          checking_buffer_months: 1,
          target_emergency_months: 6,
          notes: null,
        },
      );
    }
  }, [profileQuery.data, form]);

  const save = useMutation({
    mutationFn: (payload: AdvisorProfileFields) =>
      api.put<AdvisorProfileResponse>("/advisor/profile", payload),
    onSuccess: () => {
      setShowForm(false);
      void qc.invalidateQueries({ queryKey: ["advisor-profile"] });
      void qc.invalidateQueries({ queryKey: ["advisor-plan"] });
    },
  });

  const derived = profileQuery.data?.derived;
  const needsProfile = derived && (derived.age === null || derived.profile_exists === false);

  return (
    <>
      <PageHeader
        section="Plan"
        title="AI finance advisor"
        description="Find spending that could be freed up, and split cash, taxable investing, and retirement for your age and goals."
        actions={
          derived ? (
            <div className="flex flex-wrap gap-2 text-xs">
              <Badge variant="secondary">{derived.age ? `${derived.age} years old` : "Age missing"}</Badge>
              <Badge variant="secondary">
                {derived.years_to_retirement !== null
                  ? `${derived.years_to_retirement}y to retirement`
                  : "No horizon"}
              </Badge>
              <Badge variant="secondary">{derived.risk_tolerance}</Badge>
              <Badge variant="secondary">
                <Money value={derived.monthly_surplus} digits={0} />
                /mo surplus
              </Badge>
            </div>
          ) : null
        }
      />

      {needsProfile && (
        <Alert variant="warning" className="mb-4">
          The allocation plan needs a year of birth and a retirement age before it can pick a volatility
          target.
          <Button size="sm" variant="link" onClick={() => setShowForm(true)} className="px-1">
            Add your details
          </Button>
        </Alert>
      )}

      {showForm && form && (
        <SectionCard
          title="Assumptions"
          subtitle="Blank fields are measured from the last 12 complete months."
          className="mb-4"
        >
          <form
            className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3"
            onSubmit={(e) => {
              e.preventDefault();
              save.mutate(form);
            }}
          >
            <div className="space-y-1">
              <Label htmlFor="birth_year">Year of birth</Label>
              <Input
                id="birth_year"
                type="number"
                value={form.birth_year ?? ""}
                onChange={(e) =>
                  setForm({ ...form, birth_year: e.target.value === "" ? null : Number(e.target.value) })
                }
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="partner_birth_year">Partner&apos;s year of birth</Label>
              <Input
                id="partner_birth_year"
                type="number"
                value={form.partner_birth_year ?? ""}
                onChange={(e) =>
                  setForm({
                    ...form,
                    partner_birth_year: e.target.value === "" ? null : Number(e.target.value),
                  })
                }
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="retirement_age">Retirement age</Label>
              <Input
                id="retirement_age"
                type="number"
                value={form.retirement_age ?? ""}
                onChange={(e) =>
                  setForm({ ...form, retirement_age: e.target.value === "" ? null : Number(e.target.value) })
                }
              />
            </div>
            <div className="space-y-1">
              <Label>Risk tolerance</Label>
              <Select
                value={form.risk_tolerance}
                onValueChange={(v) => setForm({ ...form, risk_tolerance: v as RiskTolerance })}
              >
                <SelectTrigger aria-label="Risk tolerance">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {(Object.keys(RISK_COPY) as RiskTolerance[]).map((risk) => (
                    <SelectItem key={risk} value={risk}>
                      {risk} — {RISK_COPY[risk]}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1">
              <Label htmlFor="dependents">Dependents</Label>
              <Input
                id="dependents"
                type="number"
                value={form.dependents ?? 0}
                onChange={(e) => setForm({ ...form, dependents: Number(e.target.value) })}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="annual_income_override">Annual income override</Label>
              <Input
                id="annual_income_override"
                type="number"
                placeholder="measured from transactions"
                value={form.annual_income_override ?? ""}
                onChange={(e) =>
                  setForm({
                    ...form,
                    annual_income_override: e.target.value === "" ? null : Number(e.target.value),
                  })
                }
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="essential_monthly_override">Essential monthly override</Label>
              <Input
                id="essential_monthly_override"
                type="number"
                placeholder="measured from transactions"
                value={form.essential_monthly_override ?? ""}
                onChange={(e) =>
                  setForm({
                    ...form,
                    essential_monthly_override: e.target.value === "" ? null : Number(e.target.value),
                  })
                }
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="checking_buffer_months">Checking buffer (months of bills)</Label>
              <Input
                id="checking_buffer_months"
                type="number"
                step="0.5"
                value={form.checking_buffer_months}
                onChange={(e) => setForm({ ...form, checking_buffer_months: Number(e.target.value) })}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="target_emergency_months">Emergency fund (months)</Label>
              <Input
                id="target_emergency_months"
                type="number"
                step="0.5"
                value={form.target_emergency_months}
                onChange={(e) => setForm({ ...form, target_emergency_months: Number(e.target.value) })}
              />
            </div>
            <div className="col-span-full flex items-center gap-2">
              <Button type="submit" disabled={save.isPending}>
                Save assumptions
              </Button>
              <Button type="button" variant="ghost" onClick={() => setShowForm(false)}>
                Cancel
              </Button>
              {save.isError && <span className="text-xs text-negative">{String(save.error)}</span>}
            </div>
          </form>
        </SectionCard>
      )}

      <Tabs defaultValue="spending">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <TabsList>
            <TabsTrigger value="spending">Spending review</TabsTrigger>
            <TabsTrigger value="allocation">Allocation plan</TabsTrigger>
            <TabsTrigger value="tax">Tax breaks</TabsTrigger>
            <TabsTrigger value="review">Written review</TabsTrigger>
          </TabsList>
          {!showForm && (
            <Button size="sm" variant="outline" onClick={() => setShowForm(true)}>
              Edit assumptions
            </Button>
          )}
        </div>

        <TabsContent value="spending">
          {savingsQuery.isLoading ? (
            <Skeleton className="h-48 w-full" />
          ) : savingsQuery.data ? (
            <SpendingTab data={savingsQuery.data} />
          ) : (
            <Alert variant="warning">Could not load spending opportunities.</Alert>
          )}
        </TabsContent>

        <TabsContent value="allocation">
          {planQuery.isLoading ? (
            <Skeleton className="h-64 w-full" />
          ) : planQuery.data ? (
            <AllocationTab plan={planQuery.data} onEdit={() => setShowForm(true)} />
          ) : (
            <Alert variant="warning">
              The allocation plan needs a year of birth, a retirement age, measured income and measured
              essential spending.{" "}
              <Button size="sm" variant="link" onClick={() => setShowForm(true)} className="px-1">
                Add the missing assumptions
              </Button>
            </Alert>
          )}
        </TabsContent>

        <TabsContent value="tax">
          {taxQuery.isLoading ? (
            <Skeleton className="h-64 w-full" />
          ) : taxQuery.data ? (
            <TaxTab data={taxQuery.data} />
          ) : (
            <Alert variant="warning">Could not load the tax-break catalog.</Alert>
          )}
        </TabsContent>

        <TabsContent value="review">
          <ReviewTab />
        </TabsContent>
      </Tabs>
    </>
  );
}

function SpendingTab({ data }: { data: SavingsReview }) {
  const m = data.metrics;
  const groups = useMemo(() => {
    const map = new Map<string, SavingsOpportunity[]>();
    for (const row of m.opportunities) {
      const list = map.get(row.kind) ?? [];
      list.push(row);
      map.set(row.kind, list);
    }
    return [...map.entries()];
  }, [m.opportunities]);

  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Stat
          label="Conservative saving"
          value={<Money value={m.potential_annual_conservative} digits={0} />}
          hint="One action per category, no double counting"
        />
        <Stat
          label="Upper bound"
          value={<Money value={m.potential_annual_full} digits={0} />}
          hint="Every row fully realised"
        />
        <Stat
          label="Discretionary share"
          value={fmtPct(m.discretionary_share, 1)}
          hint={`of ${fmtMoneyShort(m.monthly_spending)}/mo spending`}
        />
        <Stat
          label="Savings rate"
          value={fmtPct(m.savings_rate ?? 0, 1)}
          hint={
            m.projected_savings_rate_conservative !== null
              ? `→ ${fmtPct(m.projected_savings_rate_conservative, 1)} if realised`
              : `${m.months_observed} months observed`
          }
        />
      </div>

      {groups.map(([kind, rows]) => (
        <SectionCard
          key={kind}
          title={KIND_LABELS[kind] ?? kind}
          subtitle={`${rows.length} item${rows.length === 1 ? "" : "s"} · ${fmtMoneyShort(rows.reduce((s, r) => s + r.potential_annual, 0))}/yr`}
        >
          <ul className="space-y-3">
            {rows.map((row) => (
              <li key={row.id} className="rounded-lg border p-3">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div>
                    <div className="font-medium">{row.title}</div>
                    <div className="text-xs text-muted-foreground">
                      {row.category}
                      {row.merchant ? ` · ${row.merchant}` : ""} · {row.frequency}
                    </div>
                  </div>
                  <div className="flex items-center gap-2">
                    <Badge variant={row.counted_toward_total ? "positive" : "outline"}>
                      {row.counted_toward_total ? "counted" : "overlaps"}
                    </Badge>
                    <Badge variant={row.confidence === "high" ? "secondary" : "outline"}>
                      {row.confidence} confidence
                    </Badge>
                  </div>
                </div>
                <div className="mt-2 flex flex-wrap gap-x-6 gap-y-1 text-sm">
                  <span>
                    Now <Money value={row.current_monthly} />
                    /mo
                  </span>
                  <span>
                    Recoverable <Money value={row.potential_monthly} />
                    /mo · <Money value={row.potential_annual} digits={0} />
                    /yr
                  </span>
                </div>
                <ul className="mt-2 list-disc space-y-0.5 pl-4 text-xs text-muted-foreground">
                  {row.evidence.map((line, i) => (
                    <li key={i}>{line}</li>
                  ))}
                </ul>
                <p className="mt-2 text-xs italic text-muted-foreground">{row.scenario}</p>
              </li>
            ))}
          </ul>
        </SectionCard>
      ))}

      {data.caveats.length > 0 && (
        <Alert>
          <div className="space-y-1 text-xs">
            {data.caveats.map((c, i) => (
              <div key={i}>{c}</div>
            ))}
          </div>
        </Alert>
      )}
    </div>
  );
}

function AllocationTab({ plan, onEdit }: { plan: AllocationPlan; onEdit: () => void }) {
  const m = plan.metrics;
  const boot = m.projection.bootstrap_real;

  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Stat
          label="Checking target"
          value={<Money value={m.cash.checking_target} digits={0} />}
          hint={`Balance ${fmtMoneyShort(m.cash.checking_balance)}`}
        />
        <Stat
          label="Emergency target"
          value={<Money value={m.cash.savings_target} digits={0} />}
          hint={`${m.cash.months_covered.toFixed(1)} months of essentials covered (target ${m.cash.emergency_months})`}
        />
        <Stat
          label="Deployable now"
          value={<Money value={m.cash.deployable_now} digits={0} />}
          hint="Cash above both targets"
        />
        <Stat
          label="Monthly to invest"
          value={<Money value={m.monthly_investing} digits={0} />}
          hint="After cash floor and dated goals"
        />
      </div>

      {m.warnings.length > 0 && (
        <Alert variant="warning">
          <div className="space-y-1 text-xs">
            {m.warnings.map((w, i) => (
              <div key={i}>{w}</div>
            ))}
          </div>
        </Alert>
      )}

      <div className="grid gap-4 lg:grid-cols-2">
        <SectionCard
          title="Target allocation"
          subtitle={`${m.risk.horizon_band} · ${fmtMoneyShort(m.target_allocation.total_target)} planned`}
          methodology={plan.methodology}
        >
          <div className="space-y-3">
            {m.target_allocation.buckets.map((row) => (
              <div key={row.key}>
                <div className="flex items-center justify-between text-sm">
                  <span>{row.label}</span>
                  <span className="tabular-nums">{fmtPct(row.target_share, 0)}</span>
                </div>
                <div className="mt-1 h-2 rounded bg-muted">
                  <div
                    className="h-2 rounded bg-primary"
                    style={{ width: `${Math.min(row.target_share, 1) * 100}%` }}
                  />
                </div>
                <div className="mt-1 flex items-center justify-between text-xs text-muted-foreground">
                  <span>
                    <Money value={row.target} digits={0} /> target
                  </span>
                  <span>
                    <Money value={row.current} digits={0} /> now
                  </span>
                </div>
              </div>
            ))}
          </div>
          <p className="mt-4 text-xs text-muted-foreground">{m.target_allocation.note}</p>
        </SectionCard>

        <SectionCard
          title="Current vs target"
          subtitle={`${fmtMoneyShort(m.target_allocation.total_current)} now · ${fmtMoneyShort(m.target_allocation.total_target)} planned`}
        >
          <div className="space-y-3">
            {m.target_allocation.buckets.map((row) => (
              <div key={row.key}>
                <div className="flex items-baseline justify-between gap-2 text-sm">
                  <span>{row.label}</span>
                  <span className="tabular-nums text-xs text-muted-foreground">
                    <Money value={row.current} digits={0} /> → <Money value={row.target} digits={0} />
                  </span>
                </div>
                <div className="mt-1 space-y-0.5">
                  <div className="h-1.5 rounded bg-muted">
                    <div
                      className="h-1.5 rounded bg-primary/70"
                      style={{ width: `${Math.min(row.current_share, 1) * 100}%` }}
                    />
                  </div>
                  <div className="h-1.5 rounded bg-muted">
                    <div
                      className="h-1.5 rounded bg-primary/30"
                      style={{ width: `${Math.min(row.target_share, 1) * 100}%` }}
                    />
                  </div>
                </div>
                <div className="mt-1 flex items-center justify-between text-xs text-muted-foreground">
                  <span>
                    {fmtPct(row.current_share, 0)} now → {fmtPct(row.target_share, 0)} target
                  </span>
                  <span>
                    {Math.abs(row.change) < 0.5
                      ? "on target"
                      : row.change > 0
                        ? `add ${fmtMoneyShort(row.change)}`
                        : `move ${fmtMoneyShort(Math.abs(row.change))} out`}
                  </span>
                </div>
              </div>
            ))}
          </div>
          <p className="mt-3 text-xs text-muted-foreground">
            Each bar is a share: the top of current balances, the bottom of target balances. The two totals
            can differ when cash is below target. The dollar change is the amount to move; retirement balances
            are not moved by this plan.
          </p>
        </SectionCard>
      </div>

      <SectionCard
        title="How the monthly surplus is allocated"
        subtitle={`Surplus ${fmtMoneyShort(m.monthly_surplus)}/mo`}
      >
        <ol className="space-y-2">
          {m.waterfall.map((step, i) => (
            <li key={i} className="flex items-start justify-between gap-4 border-b pb-2 last:border-0">
              <div>
                <div className="text-sm font-medium">{step.step}</div>
                <div className="text-xs text-muted-foreground">{step.detail}</div>
              </div>
              <Money value={step.monthly} digits={0} className="text-sm" />
            </li>
          ))}
        </ol>
      </SectionCard>

      <SectionCard
        title="Projection in today's dollars"
        subtitle={`${m.projection.horizon_years} years · ${fmtMoneyShort(m.projection.initial)} today + ${fmtMoneyShort(m.projection.monthly_contribution)}/mo`}
      >
        <div className="grid gap-3 sm:grid-cols-3">
          <Stat
            label="10-year estimate"
            value={<Money value={m.projection.deterministic_real_at_10y} digits={0} />}
            hint="Deterministic, real CAGR"
          />
          <Stat
            label="Median at horizon"
            value={<Money value={boot.p50} digits={0} />}
            hint="Bootstrap, real dollars"
          />
          <Stat
            label="Range at horizon"
            value={`${fmtMoneyShort(boot.p10)} – ${fmtMoneyShort(boot.p90)}`}
            hint="10th–90th percentile"
          />
        </div>
        <p className="mt-3 text-xs text-muted-foreground">
          {boot.note} Staying in cash would land near {fmtMoneyShort(boot.all_cash_p50)} at the median.
        </p>
        <dl className="mt-4 grid grid-cols-2 gap-2 border-t pt-3 text-xs text-muted-foreground">
          <div>
            Expected real return{" "}
            <span className="font-medium text-foreground">{fmtPct(m.risk.expected_return, 1)}</span>{" "}
            (arithmetic)
          </div>
          <div>
            Real CAGR <span className="font-medium text-foreground">{fmtPct(m.risk.cagr, 1)}</span>
          </div>
          <div>
            Worst historical year <span className="text-negative">{fmtPct(m.risk.worst_year, 1)}</span>
          </div>
          <div>
            Max drawdown <span className="text-negative">{fmtPct(m.risk.max_drawdown, 1)}</span>
          </div>
        </dl>
        <p className="mt-2 text-xs text-muted-foreground">
          These statistics come from a historical US stock/bond model used only to project the plan. The
          target above is by account type; it is not a recommendation of which stocks or bonds to hold.
        </p>
      </SectionCard>

      <SectionCard title="Dated goals" subtitle="Funded in deadline order after the cash floor">
        {m.goals.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            No goals yet.{" "}
            <Link to="/cash-planning" className="underline">
              Add a goal
            </Link>{" "}
            to include it in the waterfall.
          </p>
        ) : (
          <ul className="space-y-2">
            {m.goals.map((goal) => (
              <li key={goal.goal_id} className="flex items-center justify-between gap-4 text-sm">
                <span>
                  {goal.name} <Badge variant="outline">{goal.state}</Badge>
                </span>
                <span className="text-xs text-muted-foreground">
                  {goal.required_monthly ? (
                    <>
                      needs <Money value={goal.required_monthly} digits={0} />
                      /mo, funded <Money value={goal.funded_monthly} digits={0} />
                      /mo
                    </>
                  ) : (
                    "no monthly requirement"
                  )}
                </span>
              </li>
            ))}
          </ul>
        )}
      </SectionCard>

      <div className="flex items-center gap-2">
        <Button variant="outline" size="sm" onClick={onEdit}>
          Adjust assumptions
        </Button>
        <span className="text-xs text-muted-foreground">
          Historical data: 1928–2025 US series. Not a forecast.
        </span>
      </div>
    </div>
  );
}

const TIER_VARIANT: Record<TaxBreakOpportunity["tier"], "positive" | "warning" | "secondary"> = {
  high: "positive",
  medium: "warning",
  review: "secondary",
};

function TaxTab({ data }: { data: TaxBreakReview }) {
  const m = data.metrics;
  const qc = useQueryClient();
  const [tier, setTier] = useState<"all" | "high" | "medium" | "review">("all");
  const [showDismissed, setShowDismissed] = useState(false);
  const [selected, setSelected] = useState<string[]>([]);

  const planQuery = useQuery({
    queryKey: ["advisor-tax-plan", selected.join(",")],
    queryFn: () => api.post<TaxBreakPlan>("/advisor/tax-breaks/plan", { selected, tax_year: m.tax_year }),
    placeholderData: (previous) => previous,
  });
  const plan = planQuery.data;

  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ["advisor-tax-breaks"] });
    void qc.invalidateQueries({ predicate: (q) => q.queryKey[0] === "advisor-tax-plan" });
  };
  const dismiss = useMutation({
    mutationFn: (slug: string) => api.post<void>(`/advisor/tax-breaks/${encodeURIComponent(slug)}/dismiss`),
    onSuccess: (_result, slug) => {
      setSelected((prev) => prev.filter((id) => id !== slug));
      refresh();
    },
  });
  const restore = useMutation({
    mutationFn: (slug: string) => api.del<void>(`/advisor/tax-breaks/${encodeURIComponent(slug)}/dismiss`),
    onSuccess: refresh,
  });

  const sections = useMemo(() => {
    const bySection = new Map<string, TaxBreakOpportunity[]>();
    for (const o of m.opportunities) {
      if (!showDismissed && o.dismissed) continue;
      if (tier !== "all" && o.tier !== tier) continue;
      const list = bySection.get(o.section) ?? [];
      list.push(o);
      bySection.set(o.section, list);
    }
    return [...bySection.entries()].map(([section, opportunities]) => ({ section, opportunities }));
  }, [m.opportunities, tier, showDismissed]);

  const toggle = (slug: string) => {
    setSelected((prev) => (prev.includes(slug) ? prev.filter((id) => id !== slug) : [...prev, slug]));
  };

  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Stat
          label={m.tier_labels.high}
          value={m.counts.high}
          hint="Your recorded facts already support it"
        />
        <Stat label={m.tier_labels.medium} value={m.counts.medium} hint="One missing fact decides it" />
        <Stat
          label={m.tier_labels.review}
          value={m.counts.review}
          hint="We cannot confirm from Pecunia's data"
        />
        <Stat
          label="Catalog"
          value={m.catalog.count}
          hint={`Tax year ${m.tax_year ?? "—"}${m.catalog.updated ? ` · catalog updated ${m.catalog.updated}` : ""}`}
        />
      </div>

      <Alert>
        Amounts in the catalog are “up to” estimates at the top tax rate, not savings calculated for you. This
        is educational, not tax advice — confirm anything material with a CPA.
      </Alert>

      <SectionCard
        title="Your live federal estimate"
        subtitle={
          plan
            ? `${plan.filing_label} · ${fmtPct(plan.marginal_rate, 0)} marginal rate · tax year ${plan.tax_year}`
            : "Estimating the effect of your selections…"
        }
        action={
          selected.length > 0 ? (
            <Button size="sm" variant="outline" onClick={() => setSelected([])}>
              Clear selection
            </Button>
          ) : undefined
        }
      >
        <div className="grid gap-4 sm:grid-cols-3">
          <div>
            <div className="text-xs text-muted-foreground">Estimated federal tax saved</div>
            <div className="mt-1 text-3xl font-semibold tabular-nums">
              {plan ? <Money value={plan.total_savings} digits={0} /> : "—"}
            </div>
            <div className="mt-1 text-xs text-muted-foreground">
              {plan?.selected.length ?? selected.length} break
              {(plan?.selected.length ?? selected.length) === 1 ? "" : "s"} included
            </div>
          </div>
          <div>
            <div className="text-xs text-muted-foreground">Federal tax before → after</div>
            <div className="mt-1 text-sm font-medium tabular-nums">
              {plan ? (
                <>
                  <Money value={plan.tax_before} digits={0} /> → <Money value={plan.tax_after} digits={0} />
                </>
              ) : (
                "—"
              )}
            </div>
            <div className="mt-1 text-xs text-muted-foreground">
              Taxable income {plan ? <Money value={plan.taxable_income} digits={0} /> : "—"}
            </div>
          </div>
          <div>
            <div className="text-xs text-muted-foreground">How this is modeled</div>
            <p className="mt-1 text-xs text-muted-foreground">
              2026 federal brackets and standard deduction. No state, local, or FICA tax. Deferrals move tax
              to a later year; credits stop at the tax otherwise due.
            </p>
          </div>
        </div>
        {plan && plan.assumptions.length > 0 && (
          <ul className="mt-3 list-disc space-y-0.5 pl-5 text-2xs text-muted-foreground">
            {plan.assumptions.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
        )}
        {(dismiss.isError || restore.isError) && (
          <Alert variant="warning" className="mt-3">
            <AlertTriangle className="mr-1 inline h-4 w-4" /> {String(dismiss.error ?? restore.error)}
          </Alert>
        )}
      </SectionCard>

      <div className="flex flex-wrap items-center gap-2">
        {(["all", "high", "medium", "review"] as const).map((value) => (
          <Button
            key={value}
            size="sm"
            variant={tier === value ? "default" : "outline"}
            onClick={() => setTier(value)}
          >
            {value === "all" ? "All matches" : m.tier_labels[value]}
          </Button>
        ))}
        <Button
          size="sm"
          variant={showDismissed ? "default" : "outline"}
          onClick={() => setShowDismissed((value) => !value)}
        >
          {showDismissed ? "Hide dismissed" : `Not applicable (${m.counts.dismissed})`}
        </Button>
        <span className="text-xs text-muted-foreground">
          {sections.reduce((sum, group) => sum + group.opportunities.length, 0)} of{" "}
          {m.counts.total + (showDismissed ? m.counts.dismissed : 0)} shown
        </span>
      </div>

      {sections.length === 0 ? (
        <Alert variant="warning">No catalog item matches this filter.</Alert>
      ) : (
        sections.map((group) => (
          <SectionCard
            key={group.section}
            title={group.section}
            subtitle={`${group.opportunities.length} match${group.opportunities.length === 1 ? "" : "es"}`}
          >
            <ul className="space-y-3">
              {group.opportunities.map((o) => {
                const item = plan?.items[o.id] ?? o.benefit;
                const checked = plan?.selected.includes(o.id) ?? selected.includes(o.id);
                const busy = dismiss.isPending && dismiss.variables === o.id;
                return (
                  <li
                    key={o.id}
                    className={
                      "rounded-lg border p-3 " +
                      (checked ? "border-primary/60 bg-primary/5 " : "") +
                      (o.dismissed ? "opacity-60 " : "")
                    }
                  >
                    <div className="flex items-start gap-3">
                      <div className="mt-0.5">
                        {item?.selectable && !o.dismissed ? (
                          <input
                            type="checkbox"
                            className="h-4 w-4 accent-primary"
                            aria-label={`Include ${o.title} in the estimate`}
                            checked={checked}
                            disabled={item.disabled && !checked}
                            onChange={() => toggle(o.id)}
                          />
                        ) : (
                          <span className="block h-4 w-4" aria-hidden />
                        )}
                      </div>
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="text-sm font-medium">{o.title}</span>
                          <Badge variant={TIER_VARIANT[o.tier]}>{o.tier_label}</Badge>
                          {o.deadline && <Badge variant="outline">Deadline: {o.deadline}</Badge>}
                          {checked && <Badge>In estimate</Badge>}
                          {o.dismissed && <Badge variant="outline">Not applicable</Badge>}
                        </div>
                        <p className="mt-1 text-sm text-muted-foreground">{o.summary}</p>
                        {item && (
                          <p className="mt-1 text-xs">
                            <span className="font-medium">
                              {item.selected ? "Saves about " : "Could save about "}
                              <Money value={item.estimated_savings} digits={0} />
                            </span>
                            <span className="text-muted-foreground">
                              {" "}
                              · {item.label}
                              {item.kind === "deferral" ? " (deferred)" : ""}
                            </span>
                          </p>
                        )}
                        {item?.note && <p className="mt-1 text-xs text-muted-foreground">{item.note}</p>}
                        {item?.disabled && item.disabled_reason && (
                          <p className="mt-1 text-xs text-amber-600 dark:text-amber-400">
                            {item.disabled_reason}
                          </p>
                        )}
                        {o.why.length > 0 && (
                          <ul className="mt-2 list-disc space-y-0.5 pl-5 text-xs text-muted-foreground">
                            {o.why.map((reason, i) => (
                              <li key={i}>{reason}</li>
                            ))}
                          </ul>
                        )}
                        <div className="mt-2 flex flex-wrap items-center gap-3 text-2xs text-muted-foreground">
                          {o.irc && <span>{o.irc}</span>}
                          {o.catalog_max_savings !== null && (
                            <span>Up to {fmtMoneyShort(o.catalog_max_savings)} at the top rate</span>
                          )}
                          <a
                            href={o.url}
                            target="_blank"
                            rel="noreferrer"
                            className="underline underline-offset-2"
                          >
                            Catalog entry
                          </a>
                        </div>
                      </div>
                      <div className="shrink-0">
                        {o.dismissed ? (
                          <Button
                            size="sm"
                            variant="outline"
                            disabled={restore.isPending}
                            onClick={() => restore.mutate(o.id)}
                          >
                            Restore
                          </Button>
                        ) : (
                          <Button
                            size="sm"
                            variant="ghost"
                            disabled={busy}
                            onClick={() => dismiss.mutate(o.id)}
                          >
                            {busy ? "Hiding…" : "Not applicable"}
                          </Button>
                        )}
                      </div>
                    </div>
                  </li>
                );
              })}
            </ul>
          </SectionCard>
        ))
      )}

      <CaveatList caveats={data.caveats} collapsible />
      <p className="text-xs text-muted-foreground">
        Source: {m.catalog.title} — {m.catalog.source_url} ({m.catalog.license}). Matched against your
        accounts, properties, profile and categorized spending; amount rules are not computer-resolved.
      </p>
    </div>
  );
}

function ReviewTab() {
  const [focus, setFocus] = useState<"spending" | "allocation" | "tax" | "both" | "all">("both");
  const [report, setReport] = useState<AdvisorReportResponse | null>(null);
  const run = useMutation({
    mutationFn: () => api.post<AdvisorReportResponse>("/advisor/report", { focus }),
    onSuccess: setReport,
  });

  return (
    <div className="space-y-4">
      <SectionCard
        title="Written review"
        subtitle="The model narrates the figures above; it cannot change data."
        action={
          <div className="flex items-center gap-2">
            <Select value={focus} onValueChange={(v) => setFocus(v as typeof focus)}>
              <SelectTrigger className="w-40">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="both">Spending + allocation</SelectItem>
                <SelectItem value="tax">Tax breaks</SelectItem>
                <SelectItem value="all">Everything</SelectItem>
                <SelectItem value="spending">Spending only</SelectItem>
                <SelectItem value="allocation">Allocation only</SelectItem>
              </SelectContent>
            </Select>
            <Button size="sm" onClick={() => run.mutate()} disabled={run.isPending}>
              {run.isPending ? (
                <RefreshCw className="mr-2 h-4 w-4 animate-spin" />
              ) : (
                <Sparkles className="mr-2 h-4 w-4" />
              )}
              {run.isPending ? "Running" : "Run review"}
            </Button>
          </div>
        }
      >
        {run.isError && (
          <Alert variant="warning" className="mb-3">
            <AlertTriangle className="mr-1 inline h-4 w-4" /> {String(run.error)}
          </Alert>
        )}
        {!report && !run.isPending && (
          <p className="text-sm text-muted-foreground">
            The model writes this from the figures on the other tabs; the numbers stand on their own if it is
            offline.
          </p>
        )}
        {report && (
          <>
            <div className="mb-3 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
              <Badge variant={report.llm_available ? "positive" : "warning"}>
                {report.llm_available ? "model responded" : "model offline"}
              </Badge>
              <span>{report.model_name}</span>
              <span>· {fmtDate(new Date().toISOString().slice(0, 10))}</span>
              <ArrowRight className="h-3 w-3" />
              <span>saved to reports</span>
            </div>
            <Markdown text={report.narrative} />
          </>
        )}
      </SectionCard>
    </div>
  );
}

function Stat({ label, value, hint }: { label: string; value: React.ReactNode; hint?: string }) {
  return (
    <div className="rounded-lg border p-3">
      <div className="text-xs text-muted-foreground">{label}</div>
      <div className="mt-1 text-xl font-semibold tabular-nums">{value}</div>
      {hint && <div className="mt-1 text-xs text-muted-foreground">{hint}</div>}
    </div>
  );
}

function fmtMoneyShort(value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: 0,
  }).format(value);
}
