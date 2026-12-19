import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CreditCard, TrendingUp } from "lucide-react";
import { api } from "@/lib/api";
import { PageHeader } from "@/components/page-header";
import { SectionCard, StatCard } from "@/components/stat-card";
import { EmptyState } from "@/components/empty-state";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { fmtDate, fmtMoney, fmtPct } from "@/lib/format";
import type { Subscription, SubscriptionOverview } from "@/lib/types";
import { cn } from "@/lib/utils";

const FREQ: Record<string, string> = {
  weekly: "Weekly",
  biweekly: "Every 2 weeks",
  monthly: "Monthly",
  quarterly: "Quarterly",
  annually: "Yearly",
};

function statusBadge(sub: Subscription) {
  if (sub.triage_status === "cancel")
    return <Badge variant="warning">marked cancel</Badge>;
  if (sub.triage_status === "keep")
    return <Badge variant="positive">keeping</Badge>;
  return <Badge variant="outline">undecided</Badge>;
}

export default function SubscriptionsPage() {
  const queryClient = useQueryClient();
  const [notesDraft, setNotesDraft] = useState<Record<string, string>>({});
  const overview = useQuery({
    queryKey: ["subscriptions"],
    queryFn: () => api.get<SubscriptionOverview>("/subscriptions"),
  });

  const patch = useMutation({
    mutationFn: ({ ruleId, body }: { ruleId: string; body: { triage_status?: string; notes?: string } }) =>
      api.patch(`/subscriptions/${ruleId}`, body),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["subscriptions"] });
      void queryClient.invalidateQueries({ queryKey: ["triage"] });
    },
  });

  if (overview.isLoading) return <Skeleton className="h-[500px]" />;
  if (overview.error || !overview.data) {
    return <Alert variant="warning">Could not load subscriptions: {String(overview.error)}</Alert>;
  }
  const { subscriptions, metrics } = overview.data;

  return (
    <>
      <PageHeader
        section="Plan"
        title="Subscriptions"
        description="Recurring charges tracked from your transaction history. Mark what to keep or cancel — nothing is cancelled for you."
      />

      <div className="grid grid-cols-2 gap-3 sm:gap-4 lg:grid-cols-4">
        <StatCard title="Monthly cost" value={fmtMoney(metrics.monthly_total)} hint={`${metrics.count} active subscriptions`} />
        <StatCard title="Yearly cost" value={fmtMoney(metrics.yearly_total)} hint="Monthly × 12" />
        <StatCard
          title="Marked to cancel"
          value={fmtMoney(metrics.marked_cancel_monthly)}
          valueClass={metrics.marked_cancel_monthly > 0 ? "text-positive" : undefined}
          hint={`${metrics.marked_cancel_count} subscription${metrics.marked_cancel_count === 1 ? "" : "s"} · monthly`}
        />
        <StatCard
          title="Price increases"
          value={String(metrics.price_increase_count)}
          valueClass={metrics.price_increase_count > 0 ? "text-warning" : undefined}
          hint={`${metrics.undecided_count} still undecided`}
        />
      </div>

      <SectionCard
        title="Tracked subscriptions"
        subtitle="Price increases compare the latest charge with the previous typical charge."
      >
        {patch.isError && <Alert variant="warning">{(patch.error as Error).message}</Alert>}
        {subscriptions.length === 0 ? (
          <EmptyState
            icon={CreditCard}
            title="No tracked subscriptions yet"
            description="Confirm recurring charges in Cash planning → Recurring expenses, and they will appear here with cost and price-change history."
          />
        ) : (
          <div className="space-y-3">
            {subscriptions.map((sub) => (
              <div
                key={sub.rule_id}
                className={cn(
                  "rounded-lg border p-3.5",
                  sub.is_price_increase && "border-amber-300 dark:border-amber-800",
                  sub.triage_status === "cancel" && "opacity-70",
                )}
              >
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <p className="text-sm font-medium">{sub.name}</p>
                      {statusBadge(sub)}
                      {sub.is_price_increase && (
                        <Badge variant="warning">
                          <TrendingUp className="me-1 h-3 w-3" aria-hidden />
                          price up {fmtPct(sub.price_increase?.change_pct ?? null)}
                        </Badge>
                      )}
                    </div>
                    <p className="mt-1 text-xs text-muted-foreground">
                      {FREQ[sub.frequency] ?? sub.frequency} · {fmtMoney(sub.expected_amount)} ·{" "}
                      {sub.next_expected_date ? `next ${fmtDate(sub.next_expected_date)}` : "no next date"} ·{" "}
                      {sub.charge_count} charge{sub.charge_count === 1 ? "" : "s"}
                      {sub.first_charge_date ? ` since ${fmtDate(sub.first_charge_date)}` : ""}
                    </p>
                    {sub.price_increase && (
                      <p className="mt-1 text-2xs text-amber-800 dark:text-amber-200">
                        {fmtMoney(sub.price_increase.previous_amount)} → {fmtMoney(sub.price_increase.new_amount)} on{" "}
                        {fmtDate(sub.price_increase.date)} (+{fmtMoney(sub.price_increase.change_amount)})
                      </p>
                    )}
                  </div>
                  <div className="text-right">
                    <p data-money className="text-base font-semibold tabular-nums">
                      {fmtMoney(sub.monthly_cost)}
                      <span className="text-2xs font-normal text-muted-foreground">/mo</span>
                    </p>
                    <p className="text-2xs text-muted-foreground">{fmtMoney(sub.yearly_cost)}/yr</p>
                  </div>
                </div>

                <div className="mt-3 flex flex-wrap items-center gap-2">
                  <Button
                    size="sm"
                    variant={sub.triage_status === "keep" ? "default" : "outline"}
                    disabled={patch.isPending}
                    onClick={() => patch.mutate({ ruleId: sub.rule_id, body: { triage_status: "keep" } })}
                  >
                    Keep
                  </Button>
                  <Button
                    size="sm"
                    variant={sub.triage_status === "cancel" ? "destructive" : "outline"}
                    disabled={patch.isPending}
                    onClick={() => patch.mutate({ ruleId: sub.rule_id, body: { triage_status: "cancel" } })}
                  >
                    Mark to cancel
                  </Button>
                  {sub.triage_status !== "undecided" && (
                    <Button
                      size="sm"
                      variant="ghost"
                      disabled={patch.isPending}
                      onClick={() => patch.mutate({ ruleId: sub.rule_id, body: { triage_status: "undecided" } })}
                    >
                      Reset
                    </Button>
                  )}
                  <Input
                    aria-label={`Notes for ${sub.name}`}
                    placeholder="Why keep or cancel?"
                    className="h-8 min-w-40 flex-1 text-xs"
                    value={notesDraft[sub.rule_id] ?? sub.notes ?? ""}
                    onChange={(e) => setNotesDraft((d) => ({ ...d, [sub.rule_id]: e.target.value }))}
                    onBlur={(e) => {
                      const value = e.target.value;
                      if (value !== (sub.notes ?? "")) {
                        patch.mutate({ ruleId: sub.rule_id, body: { notes: value } });
                      }
                    }}
                  />
                </div>
              </div>
            ))}
          </div>
        )}
      </SectionCard>

      {subscriptions.some((s) => s.price_changes.length > 0) && (
        <SectionCard title="Price history" subtitle="Charges that differed from the prior amount.">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Subscription</TableHead>
                <TableHead>Date</TableHead>
                <TableHead className="text-right">Previous</TableHead>
                <TableHead className="text-right">New</TableHead>
                <TableHead className="text-right">Change</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {subscriptions.flatMap((sub) =>
                sub.price_changes.map((change, index) => (
                  <TableRow key={`${sub.rule_id}-${change.date}-${index}`}>
                    <TableCell>{sub.name}</TableCell>
                    <TableCell>{fmtDate(change.date)}</TableCell>
                    <TableCell data-money className="text-right tabular-nums">{fmtMoney(change.previous_amount)}</TableCell>
                    <TableCell data-money className="text-right tabular-nums">{fmtMoney(change.new_amount)}</TableCell>
                    <TableCell data-money className="text-right tabular-nums text-negative">
                      {change.change_amount > 0 ? "+" : ""}{fmtMoney(change.change_amount)}
                    </TableCell>
                  </TableRow>
                )),
              )}
            </TableBody>
          </Table>
        </SectionCard>
      )}
    </>
  );
}
