import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { SectionCard } from "@/components/stat-card";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { fmtMoney, fmtPct } from "@/lib/format";
import type { AnalyticResult, BudgetStatus, BudgetStatusRow, Category } from "@/lib/types";

const ALL_SPENDING = "__all__";

function monthStart(value: string): string {
  return `${value.slice(0, 7)}-01`;
}

function statusTone(status: BudgetStatusRow["status"]): "positive" | "warning" | "secondary" {
  if (status === "over") return "warning";
  if (status === "watch") return "warning";
  return "positive";
}

function statusLabel(row: BudgetStatusRow): string {
  if (row.status === "over") return "over budget";
  if (row.status === "watch") return "ahead of pace";
  return "on track";
}

function BudgetCard({ row, onDelete }: { row: BudgetStatusRow; onDelete: () => void }) {
  const percent = row.percent_used === null ? 0 : row.percent_used;
  // percent_used is a fraction (0.63 = 63%), so the bar needs it scaled.
  const barWidth = Math.max(0, Math.min(percent * 100, 100));
  const barClass = row.status === "over" ? "bg-destructive" : percent >= 80 ? "bg-amber-500" : "bg-primary";
  return (
    <div className="rounded-md border p-3">
      <div className="flex items-start justify-between gap-2">
        <div>
          <p className="text-sm font-medium">{row.name}</p>
          <p className="text-xs text-muted-foreground">
            {fmtMoney(row.spent)} of {fmtMoney(row.amount)} · {fmtPct(percent, 0)} used
          </p>
        </div>
        <Badge variant={statusTone(row.status)}>{statusLabel(row)}</Badge>
      </div>
      <div className="mt-2 h-2 w-full overflow-hidden rounded-full bg-muted">
        <div className={`h-full ${barClass}`} style={{ width: `${barWidth}%` }} />
      </div>
      <div className="mt-2 flex items-center justify-between text-xs text-muted-foreground">
        <span>
          {row.remaining >= 0 ? `${fmtMoney(row.remaining)} left` : `${fmtMoney(Math.abs(row.remaining))} over`}
          {row.is_overall ? " · all spending" : ""}
        </span>
        <Button variant="ghost" size="sm" className="h-6 px-2 text-xs" onClick={onDelete}>
          Remove
        </Button>
      </div>
    </div>
  );
}

export function BudgetsPanel() {
  const queryClient = useQueryClient();
  const today = new Date().toISOString().slice(0, 10);
  const [month, setMonth] = useState(monthStart(today));
  const [categoryId, setCategoryId] = useState(ALL_SPENDING);
  const [amount, setAmount] = useState("");
  const [note, setNote] = useState<string | null>(null);

  const categoriesQuery = useQuery({
    queryKey: ["categories"],
    queryFn: () => api.get<Category[]>("/categories"),
  });

  const status = useQuery({
    queryKey: ["budgets", month],
    queryFn: () => api.get<AnalyticResult & { metrics: BudgetStatus }>(`/budgets/status?month=${month}`),
  });

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ["budgets"] });
    void queryClient.invalidateQueries({ queryKey: ["spending-page"] });
    void queryClient.invalidateQueries({ queryKey: ["overview"] });
  };

  const create = useMutation({
    mutationFn: () =>
      api.post("/budgets", {
        category_id: categoryId === ALL_SPENDING ? null : categoryId,
        amount: Number(amount),
      }),
    onSuccess: () => {
      setAmount("");
      setCategoryId(ALL_SPENDING);
      setNote(null);
      invalidate();
    },
    onError: (err) => setNote((err as Error).message),
  });

  const remove = useMutation({
    mutationFn: (id: string) => api.del(`/budgets/${id}`),
    onSuccess: invalidate,
    onError: (err) => setNote((err as Error).message),
  });

  const metrics = status.data?.metrics;
  const rows = useMemo(() => metrics?.budgets ?? [], [metrics]);
  const expenseCategories = useMemo(
    () => (categoriesQuery.data ?? []).filter((c) => c.kind === "expense"),
    [categoriesQuery.data],
  );

  return (
    <SectionCard
      title="Budgets"
      subtitle="Monthly ceilings compared with what was actually spent. Nothing rolls over."
      action={
        <Input
          type="date"
          aria-label="Budget month"
          className="h-9 w-40"
          value={month}
          onChange={(event) => setMonth(monthStart(event.target.value || today))}
        />
      }
    >
      {status.isLoading && <p className="text-sm text-muted-foreground">Loading budgets…</p>}
      {status.error && <Alert variant="warning">Could not load budgets: {String(status.error)}</Alert>}

      {metrics && (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center gap-3 text-sm">
            <span className="text-muted-foreground">
              {metrics.is_current_month
                ? `${metrics.days_elapsed} of ${metrics.days_in_month} days into ${metrics.month}`
                : `closed month ${metrics.month}`}
            </span>
            {metrics.over_count > 0 && <Badge variant="warning">{metrics.over_count} over budget</Badge>}
            {metrics.watch_count > 0 && <Badge variant="secondary">{metrics.watch_count} ahead of pace</Badge>}
            {metrics.budgets.length === 0 && (
              <span className="text-muted-foreground">No budgets yet — add one below.</span>
            )}
          </div>

          {rows.length > 0 && (
            <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
              {rows.map((row) => (
                <BudgetCard key={row.budget_id} row={row} onDelete={() => remove.mutate(row.budget_id)} />
              ))}
            </div>
          )}

          {metrics.unbudgeted.length > 0 && (
            <p className="text-xs text-muted-foreground">
              Not covered by any budget:{" "}
              {metrics.unbudgeted
                .slice(0, 6)
                .map((u) => `${u.name} ${fmtMoney(u.spent)}`)
                .join(" · ")}
              {metrics.unbudgeted.length > 6 ? ` · +${metrics.unbudgeted.length - 6} more` : ""} (
              {fmtMoney(metrics.unbudgeted_spending)} total)
            </p>
          )}

          <div className="flex flex-wrap items-end gap-2 border-t pt-3">
            <div className="space-y-1">
              <Label htmlFor="budget-category" className="text-xs">
                Category
              </Label>
              <Select value={categoryId} onValueChange={setCategoryId}>
                <SelectTrigger id="budget-category" className="h-9 w-48" aria-label="Budget category">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={ALL_SPENDING}>All spending</SelectItem>
                  {expenseCategories.map((c) => (
                    <SelectItem key={c.id} value={c.id}>
                      {c.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1">
              <Label htmlFor="budget-amount" className="text-xs">
                Monthly amount
              </Label>
              <Input
                id="budget-amount"
                inputMode="decimal"
                placeholder="400"
                className="h-9 w-32"
                value={amount}
                onChange={(event) => setAmount(event.target.value)}
              />
            </div>
            <Button
              className="h-9"
              disabled={!amount || Number(amount) <= 0 || create.isPending}
              onClick={() => create.mutate()}
            >
              Add budget
            </Button>
            {note && <span className="text-xs text-destructive">{note}</span>}
          </div>
        </div>
      )}
    </SectionCard>
  );
}
