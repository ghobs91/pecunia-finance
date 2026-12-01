import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { SectionCard } from "@/components/stat-card";
import { Alert, CaveatList } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { fmtDate, fmtMoney, fmtPct } from "@/lib/format";
import type { Account, GoalProgress, GoalProgressResponse } from "@/lib/types";

const UNLINKED = "__none__";

const STATE_LABEL: Record<string, string> = {
  reached: "reached",
  on_track: "on track",
  behind: "behind",
  overdue: "overdue",
  no_deadline: "no deadline",
  no_target: "no target",
  not_linked: "no account linked",
  achieved: "achieved",
  archived: "archived",
  paused: "paused",
};

function stateTone(state: string): "positive" | "warning" | "secondary" {
  if (state === "reached" || state === "achieved" || state === "on_track") return "positive";
  if (state === "behind" || state === "overdue") return "warning";
  return "secondary";
}

export function GoalsPanel() {
  const queryClient = useQueryClient();
  const [draft, setDraft] = useState({ name: "", target: "", date: "", account: UNLINKED });
  const [note, setNote] = useState<string | null>(null);

  const accounts = useQuery({ queryKey: ["accounts"], queryFn: () => api.get<Account[]>("/accounts") });
  const progress = useQuery({
    queryKey: ["goal-progress"],
    queryFn: () => api.get<GoalProgressResponse>("/goals/progress"),
  });

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ["goal-progress"] });
    void queryClient.invalidateQueries({ queryKey: ["goals"] });
  };

  const create = useMutation({
    mutationFn: () =>
      api.post("/goals", {
        name: draft.name,
        target_amount: draft.target ? Number(draft.target) : null,
        target_date: draft.date || null,
        account_id: draft.account === UNLINKED ? null : draft.account,
      }),
    onSuccess: () => {
      setDraft({ name: "", target: "", date: "", account: UNLINKED });
      setNote(null);
      invalidate();
    },
    onError: (err) => setNote((err as Error).message),
  });

  const link = useMutation({
    mutationFn: (args: { id: string; accountId: string | null }) =>
      api.patch(`/goals/${args.id}`, { account_id: args.accountId }),
    onSuccess: invalidate,
    onError: (err) => setNote((err as Error).message),
  });

  const remove = useMutation({
    mutationFn: (id: string) => api.del(`/goals/${id}`),
    onSuccess: invalidate,
    onError: (err) => setNote((err as Error).message),
  });

  const metrics = progress.data?.metrics;
  const rows: GoalProgress[] = metrics?.goals ?? [];
  const accountList = accounts.data ?? [];

  return (
    <SectionCard
      title="Financial goals"
      subtitle="Progress is the balance of the account you link to each goal — nothing is inferred from transactions."
    >
      {progress.isLoading && <p className="text-sm text-muted-foreground">Loading goals…</p>}
      {progress.error && <Alert variant="warning">Could not load goals: {String(progress.error)}</Alert>}

      {metrics && (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center gap-3 text-sm text-muted-foreground">
            <span>{metrics.goal_count} goals</span>
            {metrics.reached_count > 0 && <Badge variant="positive">{metrics.reached_count} reached</Badge>}
            {metrics.behind_count > 0 && <Badge variant="warning">{metrics.behind_count} behind</Badge>}
            {metrics.overdue_count > 0 && <Badge variant="warning">{metrics.overdue_count} overdue</Badge>}
            {metrics.unlinked_count > 0 && (
              <Badge variant="secondary">{metrics.unlinked_count} without an account</Badge>
            )}
          </div>

          {rows.length === 0 ? (
            <p className="text-sm text-muted-foreground">No goals yet — add one below.</p>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Goal</TableHead>
                  <TableHead>Progress</TableHead>
                  <TableHead className="text-right">Saved</TableHead>
                  <TableHead className="text-right">Target</TableHead>
                  <TableHead className="text-right">Needed / month</TableHead>
                  <TableHead className="text-right">Saving now</TableHead>
                  <TableHead>Projected</TableHead>
                  <TableHead>State</TableHead>
                  <TableHead>Account</TableHead>
                  <TableHead />
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((goal) => {
                  const percent = goal.progress === null ? 0 : Math.min(goal.progress, 1) * 100;
                  return (
                    <TableRow key={goal.goal_id}>
                      <TableCell>
                        <div className="font-medium">{goal.name}</div>
                        <div className="text-xs capitalize text-muted-foreground">
                          {goal.goal_type.replaceAll("_", " ")}
                        </div>
                      </TableCell>
                      <TableCell className="w-32">
                        <div className="h-2 w-full overflow-hidden rounded-full bg-muted">
                          <div
                            className={goal.state === "reached" ? "h-full bg-emerald-500" : "h-full bg-primary"}
                            style={{ width: `${percent}%` }}
                          />
                        </div>
                        <div className="mt-1 text-xs text-muted-foreground">{fmtPct(goal.progress, 0)}</div>
                      </TableCell>
                      <TableCell data-money className="text-right tabular-nums">{fmtMoney(goal.current_amount)}</TableCell>
                      <TableCell data-money className="text-right tabular-nums">{fmtMoney(goal.target_amount)}</TableCell>
                      <TableCell data-money className="text-right tabular-nums">{fmtMoney(goal.required_monthly)}</TableCell>
                      <TableCell data-money className="text-right tabular-nums">{fmtMoney(goal.average_monthly_saving)}</TableCell>
                      <TableCell className="whitespace-nowrap text-sm">
                        {goal.projected_completion ? fmtDate(goal.projected_completion) : "—"}
                        {goal.target_date && (
                          <span className="block text-xs text-muted-foreground">
                            due {fmtDate(goal.target_date)}
                          </span>
                        )}
                      </TableCell>
                      <TableCell>
                        <Badge variant={stateTone(goal.state)}>
                          {STATE_LABEL[goal.state] ?? goal.state}
                        </Badge>
                      </TableCell>
                      <TableCell>
                        <Select
                          value={goal.account_id ?? UNLINKED}
                          onValueChange={(value) =>
                            link.mutate({ id: goal.goal_id, accountId: value === UNLINKED ? null : value })
                          }
                        >
                          <SelectTrigger className="h-8 w-40" aria-label={`Account for ${goal.name}`}>
                            <SelectValue />
                          </SelectTrigger>
                          <SelectContent>
                            <SelectItem value={UNLINKED}>No account</SelectItem>
                            {accountList.map((account) => (
                              <SelectItem key={account.id} value={account.id}>
                                {account.name}
                              </SelectItem>
                            ))}
                          </SelectContent>
                        </Select>
                      </TableCell>
                      <TableCell>
                        <Button
                          variant="ghost"
                          size="sm"
                          className="h-7 px-2 text-xs"
                          onClick={() => remove.mutate(goal.goal_id)}
                        >
                          Remove
                        </Button>
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          )}

          <div className="grid items-end gap-2 border-t pt-3 sm:grid-cols-[1.2fr_9rem_11rem_12rem_auto]">
            <div className="space-y-1">
              <Label htmlFor="goal-name" className="text-xs">
                Goal name
              </Label>
              <Input
                id="goal-name"
                placeholder="Japan trip"
                value={draft.name}
                onChange={(event) => setDraft((d) => ({ ...d, name: event.target.value }))}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="goal-target" className="text-xs">
                Target
              </Label>
              <Input
                id="goal-target"
                inputMode="decimal"
                placeholder="6000"
                value={draft.target}
                onChange={(event) => setDraft((d) => ({ ...d, target: event.target.value }))}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="goal-date" className="text-xs">
                Target date
              </Label>
              <Input
                id="goal-date"
                type="date"
                value={draft.date}
                onChange={(event) => setDraft((d) => ({ ...d, date: event.target.value }))}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="goal-account" className="text-xs">
                Funded by
              </Label>
              <Select
                value={draft.account}
                onValueChange={(value) => setDraft((d) => ({ ...d, account: value }))}
              >
                <SelectTrigger id="goal-account" className="h-9" aria-label="Account funding the goal">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={UNLINKED}>No account</SelectItem>
                  {accountList.map((account) => (
                    <SelectItem key={account.id} value={account.id}>
                      {account.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <Button className="h-9" disabled={!draft.name.trim() || create.isPending} onClick={() => create.mutate()}>
              Add goal
            </Button>
          </div>
          {note && <p className="text-xs text-destructive">{note}</p>}

          <CaveatList caveats={progress.data?.caveats ?? []} />
        </div>
      )}
    </SectionCard>
  );
}
