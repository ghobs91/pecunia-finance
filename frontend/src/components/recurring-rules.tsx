import { useState } from "react";
import { Link } from "react-router-dom";
import { CreditCard } from "lucide-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { fmtDate, fmtMoney } from "@/lib/format";
import type { RecurringCandidate, RecurringOverview } from "@/lib/types";

const FREQUENCIES = [
  { value: "weekly", label: "Weekly" },
  { value: "biweekly", label: "Every 2 weeks" },
  { value: "monthly", label: "Monthly" },
  { value: "quarterly", label: "Quarterly" },
  { value: "annually", label: "Yearly" },
];

const STATUS_LABEL: Record<string, string> = {
  overdue: "overdue",
  stale: "no recent charge",
  no_next_date: "no next date",
  paused: "paused",
  dismissed: "ignored",
};

type Draft = {
  name: string;
  account_id: string | null;
  merchant_id: string | null;
  amount: string;
  frequency: string;
  day_of_month: string;
};

/** Detected candidates are proposals only: a rule exists once someone confirms it. */
export function RecurringRules() {
  const queryClient = useQueryClient();
  const [editing, setEditing] = useState<Draft | null>(null);
  const [error, setError] = useState<string | null>(null);

  const { data, isLoading } = useQuery({
    queryKey: ["recurring"],
    queryFn: () => api.get<RecurringOverview>("/recurring"),
  });

  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ["recurring"] });
    void queryClient.invalidateQueries({ queryKey: ["cash-planning"] });
    void queryClient.invalidateQueries({ queryKey: ["overview"] });
  };

  const confirm = useMutation({
    mutationFn: (draft: Draft) =>
      api.post("/recurring/rules", {
        account_id: draft.account_id,
        merchant_id: draft.merchant_id,
        name: draft.name,
        expected_amount: Number(draft.amount || 0),
        frequency: draft.frequency,
        day_of_month: draft.day_of_month ? Number(draft.day_of_month) : null,
      }),
    onSuccess: () => {
      setEditing(null);
      setError(null);
      refresh();
    },
    onError: (e: Error) => setError(e.message),
  });

  const dismiss = useMutation({
    mutationFn: (c: RecurringCandidate) =>
      api.post("/recurring/dismiss", {
        account_id: c.account_id,
        merchant_id: c.merchant_id,
        name: c.name,
      }),
    onSuccess: refresh,
    onError: (e: Error) => setError(e.message),
  });

  const activate = useMutation({
    mutationFn: (id: string) => api.post(`/recurring/rules/${id}/activate`, {}),
    onSuccess: refresh,
    onError: (e: Error) => setError(e.message),
  });

  const pause = useMutation({
    mutationFn: ({ id, is_active }: { id: string; is_active: boolean }) =>
      api.patch(`/recurring/rules/${id}`, { is_active }),
    onSuccess: refresh,
    onError: (e: Error) => setError(e.message),
  });

  const remove = useMutation({
    mutationFn: (id: string) => api.del(`/recurring/rules/${id}`),
    onSuccess: refresh,
    onError: (e: Error) => setError(e.message),
  });

  if (isLoading || !data) return <p className="text-sm text-muted-foreground">Loading recurring rules…</p>;

  const candidates = data.candidates ?? [];
  const activeRules = data.rules.filter((r) => r.is_active);
  const inactiveRules = data.rules.filter((r) => !r.is_active);

  const startEditing = (c: RecurringCandidate) =>
    setEditing({
      name: c.name,
      account_id: c.account_id,
      merchant_id: c.merchant_id,
      amount: c.average_amount !== null ? String(c.average_amount) : "",
      frequency: c.suggested_frequency ?? "monthly",
      day_of_month: c.last_date ? String(Number(c.last_date.slice(8, 10))) : "",
    });

  return (
    <div className="space-y-4">
      <div className="flex justify-end">
        <Link
          to="/subscriptions"
          className="inline-flex items-center gap-1 text-xs underline underline-offset-2 hover:text-foreground"
        >
          <CreditCard className="h-3.5 w-3.5" aria-hidden />
          Review subscriptions, price changes and keep/cancel
        </Link>
      </div>
      {error && <Alert variant="warning">{error}</Alert>}

      <div>
        <div className="mb-1 text-sm font-medium">Detected but not tracked ({candidates.length})</div>
        {candidates.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            Nothing waiting for a decision. Detection needs three charges in different months that agree within 10%.
          </p>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Name</TableHead>
                <TableHead className="text-right">Average</TableHead>
                <TableHead className="text-right">Months</TableHead>
                <TableHead>Last charge</TableHead>
                <TableHead>Cadence</TableHead>
                <TableHead className="text-right">Decision</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {candidates.map((c) => (
                <TableRow key={`${c.account_id}-${c.name}`}>
                  <TableCell className="font-medium">{c.name}</TableCell>
                  <TableCell data-money className="text-right tabular-nums text-negative">{fmtMoney(c.average_amount)}</TableCell>
                  <TableCell className="text-right tabular-nums text-muted-foreground">{c.distinct_months}</TableCell>
                  <TableCell className="text-muted-foreground">{c.last_date ? fmtDate(c.last_date) : "—"}</TableCell>
                  <TableCell className="text-muted-foreground">
                    {FREQUENCIES.find((f) => f.value === c.suggested_frequency)?.label ?? "guess"}
                  </TableCell>
                  <TableCell className="text-right">
                    <div className="flex justify-end gap-2">
                      <Button size="sm" variant="outline" onClick={() => startEditing(c)}>
                        Track
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        disabled={dismiss.isPending}
                        onClick={() => dismiss.mutate(c)}
                      >
                        Ignore
                      </Button>
                    </div>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </div>

      {editing && (
        <div className="rounded-md border p-3">
          <div className="mb-2 text-sm font-medium">Track “{editing.name}”</div>
          <div className="grid items-end gap-2 sm:grid-cols-[1fr_1fr_9rem_7rem_auto_auto]">
            <div className="space-y-1">
              <Label>Expected amount</Label>
              <Input
                aria-label="Expected amount"
                type="number"
                step="0.01"
                value={editing.amount}
                onChange={(e) => setEditing({ ...editing, amount: e.target.value })}
              />
            </div>
            <div className="space-y-1">
              <Label>Cadence</Label>
              <Select
                value={editing.frequency}
                onValueChange={(v) => setEditing({ ...editing, frequency: v })}
              >
                <SelectTrigger aria-label="Cadence">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {FREQUENCIES.map((f) => (
                    <SelectItem key={f.value} value={f.value}>
                      {f.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1">
              <Label>Day of month</Label>
              <Input
                aria-label="Day of month"
                type="number"
                min={1}
                max={31}
                value={editing.day_of_month}
                onChange={(e) => setEditing({ ...editing, day_of_month: e.target.value })}
              />
            </div>
            <Button disabled={confirm.isPending} onClick={() => confirm.mutate(editing)}>
              {confirm.isPending ? "Saving…" : "Confirm"}
            </Button>
            <Button variant="ghost" onClick={() => setEditing(null)}>
              Cancel
            </Button>
          </div>
          <p className="pt-2 text-xs text-muted-foreground">
            Confirming records a rule only; no transactions are created.
          </p>
        </div>
      )}

      <div>
        <div className="mb-1 text-sm font-medium">Tracked rules ({activeRules.length})</div>
        {activeRules.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            No confirmed rules yet. The projection falls back to trailing averages until you confirm one.
          </p>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Name</TableHead>
                <TableHead>Account</TableHead>
                <TableHead className="text-right">Expected</TableHead>
                <TableHead>Cadence</TableHead>
                <TableHead>Next due</TableHead>
                <TableHead>Status</TableHead>
                <TableHead className="text-right">Manage</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {activeRules.map((r) => (
                <TableRow key={r.id}>
                  <TableCell className="font-medium">{r.description_pattern ?? "—"}</TableCell>
                  <TableCell className="text-muted-foreground">{r.account_name ?? "any account"}</TableCell>
                  <TableCell data-money className="text-right tabular-nums">{fmtMoney(r.expected_amount)}</TableCell>
                  <TableCell className="text-muted-foreground">
                    {FREQUENCIES.find((f) => f.value === r.frequency)?.label ?? r.frequency}
                  </TableCell>
                  <TableCell className="text-muted-foreground">
                    {r.next_expected_date ? fmtDate(r.next_expected_date) : "—"}
                  </TableCell>
                  <TableCell>
                    {r.status ? <Badge variant="warning">{STATUS_LABEL[r.status] ?? r.status}</Badge> : <Badge variant="positive">on track</Badge>}
                  </TableCell>
                  <TableCell className="text-right">
                    <div className="flex justify-end gap-2">
                      <Button size="sm" variant="ghost" onClick={() => pause.mutate({ id: r.id, is_active: false })}>
                        Pause
                      </Button>
                      <Button size="sm" variant="ghost" onClick={() => remove.mutate(r.id)}>
                        Delete
                      </Button>
                    </div>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </div>

      {inactiveRules.length > 0 && (
        <div>
          <div className="mb-1 text-sm font-medium">Paused and ignored ({inactiveRules.length})</div>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Name</TableHead>
                <TableHead>Why hidden</TableHead>
                <TableHead className="text-right">Manage</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {inactiveRules.map((r) => (
                <TableRow key={r.id}>
                  <TableCell className="font-medium">{r.description_pattern ?? "—"}</TableCell>
                  <TableCell className="text-muted-foreground">
                    {r.source === "dismissed" ? "ignored by you" : "paused by you"}
                  </TableCell>
                  <TableCell className="text-right">
                    <div className="flex justify-end gap-2">
                      <Button size="sm" variant="outline" onClick={() => activate.mutate(r.id)}>
                        Track again
                      </Button>
                      <Button size="sm" variant="ghost" onClick={() => remove.mutate(r.id)}>
                        Delete
                      </Button>
                    </div>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
    </div>
  );
}
