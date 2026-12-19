import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { ArrowLeft, ArrowRight, ArrowRightLeft, MessageCircle, Sparkles } from "lucide-react";
import { api } from "@/lib/api";
import { SectionCard } from "@/components/stat-card";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { fmtMoney, fmtPct } from "@/lib/format";
import { askAbout, categoryColor } from "@/lib/ask";
import type {
  AnalyticResult,
  BudgetStatus,
  BudgetStatusRow,
  BudgetTemplate,
  BudgetTemplateApplyResponse,
  Category,
} from "@/lib/types";

const ALL_SPENDING = "__all__";

function monthStart(value: string): string {
  return `${value.slice(0, 7)}-01`;
}

function shiftMonth(month: string, delta: number): string {
  const d = new Date(`${month}T00:00:00`);
  d.setMonth(d.getMonth() + delta, 1);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-01`;
}

function monthLabel(month: string): string {
  return new Date(`${month}T00:00:00`).toLocaleDateString("en-US", {
    month: "long",
    year: "numeric",
  });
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

function BudgetCard({
  row,
  category,
  rows,
  onDelete,
  onRebalance,
  rebalancing,
}: {
  row: BudgetStatusRow;
  category?: Category;
  rows: BudgetStatusRow[];
  onDelete: () => void;
  onRebalance: (fromBudgetId: string, amount: number) => void;
  rebalancing: boolean;
}) {
  const navigate = useNavigate();
  const [rebalanceOpen, setRebalanceOpen] = useState(false);
  const others = rows.filter((r) => r.budget_id !== row.budget_id && r.amount > 5);
  const [fromId, setFromId] = useState<string>(others[0]?.budget_id ?? "");
  const [moveAmount, setMoveAmount] = useState("");
  const source = rows.find((r) => r.budget_id === fromId);
  const parsedAmount = Number.parseFloat(moveAmount) || 0;
  const maxMove = source ? Math.max(0, source.amount - 1) : 0;

  const percent = row.percent_used === null ? 0 : row.percent_used;
  // percent_used is a fraction (0.63 = 63%), so the bar needs it scaled.
  const barWidth = Math.max(0, Math.min(percent * 100, 100));
  const barClass = row.status === "over" ? "bg-destructive" : percent >= 80 ? "bg-amber-500" : "bg-primary";

  const ask = () =>
    askAbout(navigate, {
      type: "budget",
      id: row.budget_id,
      title: row.name,
      prompt: `Why is my ${row.name} budget ${statusLabel(row)}? Explain pace, projection, and what to do next.`,
      facts: {
        name: row.name,
        amount: row.amount,
        spent: row.spent,
        remaining: row.remaining,
        percent_used: row.percent_used,
        pace: row.pace,
        pace_delta: row.pace_delta,
        projected_spend: row.projected_spend,
        status: row.status,
      },
    });

  return (
    <div className="rounded-md border p-3">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="flex items-center gap-1.5 text-sm font-medium">
            <span
              aria-hidden
              className="inline-block h-2.5 w-2.5 shrink-0 rounded-full"
              style={{ backgroundColor: categoryColor(category ?? { name: row.name }) }}
            />
            <span className="truncate">{row.name}</span>
          </p>
          <p className="text-xs text-muted-foreground">
            {fmtMoney(row.spent)} of {fmtMoney(row.amount)} · {fmtPct(percent, 0)} used
          </p>
        </div>
        <Badge variant={statusTone(row.status)}>{statusLabel(row)}</Badge>
      </div>
      <div className="mt-2 h-2 w-full overflow-hidden rounded-full bg-muted">
        <div className={`h-full ${barClass}`} style={{ width: `${barWidth}%` }} />
      </div>
      <div className="mt-2 flex flex-wrap items-center justify-between gap-1 text-xs text-muted-foreground">
        <span>
          {row.remaining >= 0 ? `${fmtMoney(row.remaining)} left` : `${fmtMoney(Math.abs(row.remaining))} over`}
          {row.is_overall ? " · all spending" : ""}
        </span>
        <span className="tabular-nums" title="Linear projection to month end based on days elapsed">
          projects {fmtMoney(row.projected_spend)}
        </span>
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-1">
        <Button variant="ghost" size="sm" className="h-7 px-2 text-xs" onClick={ask}>
          <MessageCircle className="me-1 h-3 w-3" aria-hidden />
          Ask about this
        </Button>
        {row.status !== "on_track" && others.length > 0 && (
          <Button
            variant="outline"
            size="sm"
            className="h-7 px-2 text-xs"
            onClick={() => setRebalanceOpen((v) => !v)}
          >
            <ArrowRightLeft className="me-1 h-3 w-3" aria-hidden />
            Rebalance
          </Button>
        )}
        <Button variant="ghost" size="sm" className="ms-auto h-7 px-2 text-xs" onClick={onDelete}>
          Remove
        </Button>
      </div>

      {rebalanceOpen && source && (
        <div className="mt-2 space-y-2 rounded-md border border-dashed p-2 text-xs">
          <div className="flex flex-wrap items-end gap-2">
            <div className="min-w-32 flex-1 space-y-1">
              <Label className="text-2xs text-muted-foreground">Move money from</Label>
              <Select value={fromId} onValueChange={(v) => setFromId(v)}>
                <SelectTrigger className="h-8 text-xs" aria-label="Source budget">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {others.map((other) => (
                    <SelectItem key={other.budget_id} value={other.budget_id}>
                      {other.name} ({fmtMoney(other.remaining)} left)
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="w-24 space-y-1">
              <Label className="text-2xs text-muted-foreground">Amount</Label>
              <Input
                type="number"
                step="5"
                min={1}
                max={maxMove}
                aria-label="Amount to move"
                className="h-8 text-xs"
                placeholder={String(Math.min(maxMove, Math.max(5, Math.ceil(Math.max(0, -row.remaining) / 5) * 5)))}
                value={moveAmount}
                onChange={(e) => setMoveAmount(e.target.value)}
              />
            </div>
          </div>
          {parsedAmount > 0 && (
            <p className="text-muted-foreground">
              After moving {fmtMoney(parsedAmount)}: <span className="text-foreground">{row.name}</span>{" "}
              {fmtMoney(row.amount + parsedAmount)} ceiling · <span className="text-foreground">{source.name}</span>{" "}
              {fmtMoney(source.amount - parsedAmount)} ceiling.
            </p>
          )}
          {parsedAmount > maxMove && (
            <p className="text-destructive">Leave at least {fmtMoney(1)} in {source.name}; move less than {fmtMoney(source.amount)}.</p>
          )}
          <Button
            size="sm"
            className="h-7 text-xs"
            disabled={
              rebalancing ||
              !parsedAmount ||
              parsedAmount < 0 ||
              parsedAmount > maxMove ||
              !source
            }
            onClick={() => {
              onRebalance(fromId, parsedAmount);
              setRebalanceOpen(false);
              setMoveAmount("");
            }}
          >
            Move {parsedAmount > 0 ? fmtMoney(parsedAmount) : "money"}
          </Button>
        </div>
      )}
    </div>
  );
}

export function BudgetsPanel() {
  const queryClient = useQueryClient();
  const today = new Date().toISOString().slice(0, 10);
  const [month, setMonth] = useState(monthStart(today));
  const [categoryId, setCategoryId] = useState(ALL_SPENDING);
  const [amount, setAmount] = useState("");
  const [rollover, setRollover] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [templateNotice, setTemplateNotice] = useState<string | null>(null);

  const categoriesQuery = useQuery({
    queryKey: ["categories"],
    queryFn: () => api.get<Category[]>("/categories"),
  });

  const status = useQuery({
    queryKey: ["budgets", month],
    queryFn: () => api.get<AnalyticResult & { metrics: BudgetStatus }>(`/budgets/status?month=${month}`),
  });

  const templates = useQuery({
    queryKey: ["budget-templates"],
    queryFn: () => api.get<BudgetTemplate[]>("/budgets/templates"),
  });

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ["budgets"] });
    void queryClient.invalidateQueries({ queryKey: ["budget-templates"] });
    void queryClient.invalidateQueries({ queryKey: ["spending-page"] });
    void queryClient.invalidateQueries({ queryKey: ["overview"] });
  };

  const create = useMutation({
    mutationFn: () =>
      api.post("/budgets", {
        category_id: categoryId === ALL_SPENDING ? null : categoryId,
        amount: Number(amount),
        rollover,
      }),
    onSuccess: () => {
      setAmount("");
      setCategoryId(ALL_SPENDING);
      setRollover(false);
      setNote(null);
      invalidate();
    },
    onError: (err) => setNote((err as Error).message),
  });

  const applyTemplate = useMutation({
    mutationFn: (templateId: string) =>
      api.post<BudgetTemplateApplyResponse>(`/budgets/templates/${templateId}/apply`, {}),
    onSuccess: (resp) => {
      setNote(null);
      setTemplateNotice(
        `Applied template: ${resp.created.length} budget${resp.created.length === 1 ? "" : "s"} created` +
          (resp.skipped.length > 0 ? `, ${resp.skipped.length} already existed and were kept.` : "."),
      );
      invalidate();
    },
    onError: (err) => setTemplateNotice((err as Error).message),
  });

  const remove = useMutation({
    mutationFn: (id: string) => api.del(`/budgets/${id}`),
    onSuccess: invalidate,
    onError: (err) => setNote((err as Error).message),
  });

  const rebalance = useMutation({
    mutationFn: ({ toBudgetId, fromBudgetId, amount }: { toBudgetId: string; fromBudgetId: string; amount: number }) =>
      api.post(`/budgets/${toBudgetId}/rebalance`, { from_budget_id: fromBudgetId, amount }),
    onSuccess: () => {
      setNote(null);
      setTemplateNotice("Budgets rebalanced.");
      invalidate();
    },
    onError: (err) => setNote((err as Error).message),
  });

  const metrics = status.data?.metrics;
  const rows = useMemo(() => metrics?.budgets ?? [], [metrics]);
  const categoryById = useMemo(() => {
    const map = new Map<string, Category>();
    for (const c of categoriesQuery.data ?? []) map.set(c.id, c);
    return map;
  }, [categoriesQuery.data]);
  const expenseCategories = useMemo(
    () => (categoriesQuery.data ?? []).filter((c) => c.kind === "expense"),
    [categoriesQuery.data],
  );

  const leftToSpend = metrics ? metrics.budgeted_amount - metrics.spent_against_budgets : 0;
  const projected =
    metrics?.is_current_month
      ? rows.reduce((sum, row) => sum + (row.projected_spend || 0), 0)
      : rows.reduce((sum, row) => sum + row.spent, 0);

  return (
    <SectionCard
      title="Budgets"
      subtitle="Left to spend, pace, projections and one-click rebalancing."
      action={
        <div className="flex items-center gap-1">
          <Button
            variant="ghost"
            size="icon"
            className="h-8 w-8"
            aria-label="Previous month"
            onClick={() => setMonth((m) => shiftMonth(m, -1))}
          >
            <ArrowLeft className="h-4 w-4" />
          </Button>
          <span className="min-w-28 text-center text-xs font-medium tabular-nums">{monthLabel(month)}</span>
          <Button
            variant="ghost"
            size="icon"
            className="h-8 w-8"
            aria-label="Next month"
            onClick={() => setMonth((m) => shiftMonth(m, 1))}
          >
            <ArrowRight className="h-4 w-4" />
          </Button>
        </div>
      }
    >
      {status.isLoading && <p className="text-sm text-muted-foreground">Loading budgets…</p>}
      {status.error && <Alert variant="warning">Could not load budgets: {String(status.error)}</Alert>}

      {metrics && (
        <div className="space-y-4">
          <div className="rounded-lg border bg-muted/30 p-3">
            <div className="flex flex-wrap items-end justify-between gap-3">
              <div>
                <p className="text-2xs font-medium uppercase tracking-wide text-muted-foreground">
                  Left to spend · {monthLabel(month)}
                </p>
                <p
                  data-money
                  className={`text-2xl font-semibold tabular-nums ${
                    leftToSpend < 0 ? "text-negative" : "text-foreground"
                  }`}
                >
                  {fmtMoney(leftToSpend)}
                </p>
                <p className="text-xs text-muted-foreground">
                  {fmtMoney(metrics.spent_against_budgets)} spent of {fmtMoney(metrics.budgeted_amount)} budgeted
                  {metrics.is_current_month
                    ? ` · ${metrics.days_elapsed} of ${metrics.days_in_month} days elapsed`
                    : ` · closed month ${metrics.month}`}
                </p>
              </div>
              <div className="text-right text-xs text-muted-foreground">
                <p>
                  Projected at month end:{" "}
                  <span
                    data-money
                    className={`font-medium tabular-nums ${
                      projected > metrics.budgeted_amount && metrics.budgeted_amount > 0
                        ? "text-negative"
                        : "text-foreground"
                    }`}
                  >
                    {fmtMoney(projected)}
                  </span>
                </p>
                <p>
                  {metrics.over_count > 0 && `${metrics.over_count} over`}
                  {metrics.over_count > 0 && metrics.watch_count > 0 && " · "}
                  {metrics.watch_count > 0 && `${metrics.watch_count} ahead of pace`}
                  {metrics.over_count === 0 && metrics.watch_count === 0 && "Everything on track"}
                </p>
              </div>
            </div>
          </div>

          {rows.length === 0 && (
            <p className="text-sm text-muted-foreground">
              No budgets yet. Add one below, or apply a suggested template from your spending history.
            </p>
          )}

          {rows.length > 0 && (
            <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
              {rows.map((row) => (
                <BudgetCard
                  key={row.budget_id}
                  row={row}
                  category={row.category_id ? categoryById.get(row.category_id) : undefined}
                  rows={rows}
                  onDelete={() => remove.mutate(row.budget_id)}
                  onRebalance={(fromBudgetId, moveAmount) =>
                    rebalance.mutate({ toBudgetId: row.budget_id, fromBudgetId, amount: moveAmount })
                  }
                  rebalancing={rebalance.isPending}
                />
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
            <div className="min-w-0 flex-1 space-y-1 sm:flex-none">
              <Label htmlFor="budget-category" className="sr-only text-xs sm:not-sr-only">
                Category
              </Label>
              <Select value={categoryId} onValueChange={setCategoryId}>
                <SelectTrigger id="budget-category" className="h-9 w-full sm:w-48" aria-label="Budget category">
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
              <Label htmlFor="budget-amount" className="sr-only text-xs sm:not-sr-only">
                Monthly amount
              </Label>
              <Input
                id="budget-amount"
                inputMode="decimal"
                placeholder="400"
                className="h-9 w-24 sm:w-32"
                value={amount}
                onChange={(event) => setAmount(event.target.value)}
              />
            </div>
            <label className="flex h-9 items-center gap-1.5 text-xs text-muted-foreground">
              <input
                type="checkbox"
                checked={rollover}
                onChange={(e) => setRollover(e.target.checked)}
                aria-label="Roll over unused budget"
              />
              Roll over
            </label>
            <Button
              className="h-9"
              disabled={!amount || Number(amount) <= 0 || create.isPending}
              onClick={() => create.mutate()}
            >
              <span className="hidden sm:inline">Add budget</span>
              <span className="sm:hidden">Add</span>
            </Button>
            {note && <span className="text-xs text-destructive">{note}</span>}
          </div>
          {templateNotice && <Alert>{templateNotice}</Alert>}

          <div className="space-y-2 border-t pt-3">
            <div className="flex items-center gap-1.5 text-sm font-medium">
              <Sparkles className="h-4 w-4 text-primary" aria-hidden />
              Suggested from your spending history
            </div>
            {templates.isLoading && <p className="text-xs text-muted-foreground">Loading suggestions…</p>}
            {templates.error && (
              <Alert variant="warning">Could not load suggestions: {String(templates.error)}</Alert>
            )}
            <div className="grid gap-2 sm:grid-cols-3">
              {(templates.data ?? []).map((template) => (
                <div key={template.id} className="flex flex-col rounded-md border p-3">
                  <p className="text-sm font-medium">{template.name}</p>
                  <p className="mt-0.5 text-xs text-muted-foreground">{template.description}</p>
                  <p data-money className="mt-2 text-lg font-semibold tabular-nums">
                    {fmtMoney(template.total)}
                    <span className="text-2xs font-normal text-muted-foreground">/mo total</span>
                  </p>
                  {template.items.length > 0 && (
                    <ul className="mt-1.5 space-y-0.5 text-2xs text-muted-foreground">
                      {template.items.slice(0, 5).map((item) => (
                        <li key={item.category_id} className="flex justify-between gap-2">
                          <span className="truncate">{item.category_name}</span>
                          <span className="shrink-0 tabular-nums">{fmtMoney(item.amount)}</span>
                        </li>
                      ))}
                      {template.items.length > 5 && <li>+{template.items.length - 5} more categories</li>}
                    </ul>
                  )}
                  <Button
                    size="sm"
                    variant="outline"
                    className="mt-2 w-full"
                    disabled={template.items.length === 0 || applyTemplate.isPending}
                    onClick={() => applyTemplate.mutate(template.id)}
                  >
                    {template.items.length === 0 ? "Needs spending history" : `Apply ${template.name}`}
                  </Button>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}
    </SectionCard>
  );
}
