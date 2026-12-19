import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Check, Loader2, SkipForward, Sparkles, Square } from "lucide-react";
import { toast } from "sonner";
import { api, postNdjson } from "@/lib/api";
import { useCategories } from "@/lib/queries";
import { fmtDate, fmtMoney } from "@/lib/format";
import { cn } from "@/lib/utils";
import type { Category } from "@/lib/types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectGroup, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";

/** One merchant (or bare payee) waiting for a category. */
interface QueueGroup {
  merchant_id: string | null;
  name: string;
  total: number;
  transaction_count: number;
  first_date: string;
  last_date: string;
  samples: string[];
  suggested_category_id: string | null;
  suggested_category_name: string | null;
  suggested_source: string | null;
}

interface QueueMetrics {
  category_name: string;
  total: number;
  transaction_count: number;
  merchant_count: number;
  groups: QueueGroup[];
  truncated: boolean;
}

interface QueueResult {
  metrics: QueueMetrics;
  caveats: string[];
}

interface BulkResult {
  merchants_updated: number;
  updated_transactions: number;
  skipped_transactions: number;
}

/** One suggestion the household's own model returned for a queued merchant. */
interface AiSuggestion {
  merchant_id: string | null;
  payee: string | null;
  name: string;
  category_id: string;
  category_name: string;
  confidence: string;
  /** Absent since the categorizer switched to one line per merchant. */
  reason?: string;
}

/** Progress of the running batch request, shown in the button row. */
interface AiProgress {
  placed: number;
  considered: number;
  batch: number;
  batches: number;
}

/** One NDJSON line from /analytics/spending/categorizer-suggestions/stream. */
type SuggestionEvent =
  | {
      type: "start";
      available: boolean;
      model: string | null;
      considered: number;
      skipped_for_length: number;
      batches_planned: number;
      budget_seconds: number;
    }
  | {
      type: "batch";
      batch: number;
      batches_planned: number;
      asked: number;
      suggestions: AiSuggestion[];
      placed: number;
      considered: number;
      elapsed_ms: number;
    }
  | {
      type: "error";
      available: false;
      detail: string;
      placed: number;
      batches: number;
      batch?: number;
      considered: number;
      batches_planned: number;
    }
  | {
      type: "done";
      available: boolean;
      placed: number;
      batches: number;
      batches_planned: number;
      considered: number;
      skipped_for_length: number;
      skipped_for_time: number;
      stopped: string;
      elapsed_ms: number;
      detail: string | null;
      model: string | null;
    };

/** The one-line report under the AI button, once the run has ended. */
function describeRun(event: Extract<SuggestionEvent, { type: "done" }>): string {
  const parts = [`${event.placed} of ${event.considered} placed`];
  if (event.batches_planned > 1) parts.push(`${event.batches}/${event.batches_planned} batches`);
  if (event.stopped === "budget") parts.push("stopped at the time budget");
  if (event.stopped === "client") parts.push("stopped");
  if (event.skipped_for_length > 0) parts.push(`only the ${event.considered} largest were asked`);
  return parts.join(" · ");
}

/** A suggestion joined to the live queue row, with the user's own edits on top. */
interface AiRow {
  key: string;
  group: QueueGroup;
  categoryId: string;
  confidence: string;
  reason?: string;
}

const NONE = "__none__";
const RECENT_KEY = "pecunia.categorizer.recent";
/** Categories the wizard offers as one-tap picks before the full list. */
const QUICK_PICKS = 6;

function groupKey(group: QueueGroup): string {
  return group.merchant_id ?? `payee:${group.name}`;
}

function readRecent(): string[] {
  try {
    const raw = window.localStorage.getItem(RECENT_KEY);
    const parsed: unknown = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed.filter((id): id is string => typeof id === "string") : [];
  } catch {
    return [];
  }
}

function rememberCategory(categoryId: string): void {
  try {
    const next = [categoryId, ...readRecent().filter((id) => id !== categoryId)].slice(0, QUICK_PICKS);
    window.localStorage.setItem(RECENT_KEY, JSON.stringify(next));
  } catch {
    // Private mode or a full quota: the shortcut is a convenience, not state.
  }
}

/**
 * The categorizer wizard behind a folded "Other merchants" band.
 *
 * Two speeds for the same job. One-at-a-time walks the queue largest first —
 * each merchant comes with its raw descriptions, its date span and whatever
 * the household's own rules already resolve, and the answer is saved for the
 * whole period in one keystroke. Pick-many is for the tail: tick the shops that
 * share a category and file them together.
 */
export function CategorizerWizard({
  open,
  categoryName,
  start,
  end,
  onClose,
}: {
  open: boolean;
  categoryName: string;
  start: string;
  end: string;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const categories = useCategories();
  const [mode, setMode] = useState<"one" | "many" | "ai">("one");
  const [categoryId, setCategoryId] = useState<string>(NONE);
  const [bulkCategoryId, setBulkCategoryId] = useState<string>(NONE);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [filed, setFiled] = useState({ merchants: 0, total: 0 });
  const [saving, setSaving] = useState(false);
  const [recent, setRecent] = useState<string[]>([]);
  // Suggestions are keyed, not positional: filing a merchant re-ranks the queue,
  // and the rows that are left must keep the category the model picked.
  const [aiSuggestions, setAiSuggestions] = useState<Map<string, AiSuggestion>>(new Map());
  const [aiEdits, setAiEdits] = useState<Map<string, string>>(new Map());
  const [aiPicked, setAiPicked] = useState<Set<string>>(new Set());
  const [aiRunning, setAiRunning] = useState(false);
  const [aiSummary, setAiSummary] = useState<string | null>(null);
  const [aiProgress, setAiProgress] = useState<AiProgress | null>(null);
  // One request at a time, held so Stop and a closing dialog can abort it
  // instead of leaving the model working for a queue nobody is looking at.
  const askAbort = useRef<AbortController | null>(null);

  useEffect(() => {
    if (!open) {
      askAbort.current?.abort();
      return;
    }
    setRecent(readRecent());
    // A new session, a new period or a different bucket: yesterday's answers
    // would point at merchants that are no longer in the queue.
    setAiSuggestions(new Map());
    setAiEdits(new Map());
    setAiPicked(new Set());
    setAiSummary(null);
    setAiProgress(null);
    setMode("one");
  }, [open]);

  useEffect(() => () => askAbort.current?.abort(), []);

  const queue = useQuery({
    queryKey: ["categorizer-queue", categoryName, start, end],
    queryFn: () =>
      api.get<QueueResult>(
        `/analytics/spending/categorizer-queue?start=${start}&end=${end}` +
          `&category_name=${encodeURIComponent(categoryName)}&limit=500`,
      ),
    enabled: open,
  });

  const groups = useMemo(() => queue.data?.metrics.groups ?? [], [queue.data]);
  const remaining = queue.data?.metrics.total ?? 0;
  const current = groups[0];

  useEffect(() => {
    setCategoryId(current?.suggested_category_id ?? NONE);
  }, [current?.merchant_id, current?.name, current?.suggested_category_id]);

  useEffect(() => {
    setPicked(new Set());
  }, [mode]);

  const usableCategories = useMemo(
    () => (categories.data ?? []).filter((category) => category.kind !== "uncategorized"),
    [categories.data],
  );
  const expenseCategories = usableCategories.filter((category) => category.kind === "expense");
  const otherCategories = usableCategories.filter((category) => category.kind !== "expense");
  const categoryById = useMemo(
    () => new Map(usableCategories.map((category) => [category.id, category])),
    [usableCategories],
  );
  const quickPicks = useMemo(() => {
    const picks: Category[] = [];
    const seen = new Set<string>();
    for (const id of [current?.suggested_category_id, ...recent]) {
      const category = id ? categoryById.get(id) : undefined;
      if (category && !seen.has(category.id)) {
        seen.add(category.id);
        picks.push(category);
      }
    }
    for (const category of expenseCategories) {
      if (picks.length >= QUICK_PICKS) break;
      if (!seen.has(category.id)) {
        seen.add(category.id);
        picks.push(category);
      }
    }
    return picks.slice(0, QUICK_PICKS);
  }, [current?.suggested_category_id, recent, categoryById, expenseCategories]);

  const totalAtStart = filed.total + remaining;
  const progress = totalAtStart > 0 ? Math.min(1, filed.total / totalAtStart) : 0;

  const refresh = useCallback(() => {
    for (const key of ["categorizer-queue", "merchant", "merchant-txns", "merchants-manage", "transactions"]) {
      void queryClient.invalidateQueries({ queryKey: [key] });
    }
    for (const key of ["spending", "sankey-flows", "sankey-cashflow", "income-allocation",
        "sankey-segment-transactions", "monthly-cats", "drill", "overview"]) {
      void queryClient.invalidateQueries({ queryKey: [key] });
    }
  }, [queryClient]);

  const save = useCallback(
    async (assignments: { group: QueueGroup; categoryId: string | null }[]) => {
      if (assignments.length === 0) return;
      setSaving(true);
      try {
        const result = await api.post<BulkResult>("/merchants/bulk-categorize", {
          assignments: assignments.map(({ group, categoryId: id }) => ({
            ...(group.merchant_id ? { merchant_id: group.merchant_id } : { payee: group.name }),
            category_id: id,
          })),
          apply_existing: true,
          start_date: start,
          end_date: end,
        });
        const amount = assignments.reduce((sum, item) => sum + item.group.total, 0);
        const decided = assignments.find((item) => item.categoryId)?.categoryId;
        if (decided) {
          rememberCategory(decided);
          setRecent(readRecent());
        }
        setFiled((prev) => ({
          merchants: prev.merchants + assignments.length,
          total: prev.total + amount,
        }));
        setPicked(new Set());
        setAiPicked((prev) => {
          const next = new Set(prev);
          for (const { group } of assignments) next.delete(groupKey(group));
          return next;
        });
        refresh();
        const skipped = result.skipped_transactions;
        toast.success(
          assignments.length === 1
            ? `${assignments[0].group.name} filed`
            : `${assignments.length} merchants filed`,
          {
            description:
              `${result.updated_transactions} transaction${result.updated_transactions === 1 ? "" : "s"} updated` +
              (skipped > 0 ? ` · ${skipped} transfer/split left untouched` : ""),
          },
        );
      } catch (error) {
        toast.error("Could not save those categories", {
          description: error instanceof Error ? error.message : String(error),
        });
      } finally {
        setSaving(false);
      }
    },
    [end, refresh, start],
  );

  const applyCurrent = useCallback(() => {
    if (!current || categoryId === NONE) return;
    void save([{ group: current, categoryId }]);
  }, [categoryId, current, save]);

  const skipCurrent = useCallback(() => {
    if (!current) return;
    // Skipping is local: the merchant moves to the end of this session's queue
    // instead of being written anywhere, so nothing is guessed on the server.
    setCategoryId(NONE);
    void queryClient.setQueryData<QueueResult>(
      ["categorizer-queue", categoryName, start, end],
      (previous) => {
        if (!previous) return previous;
        const rest = previous.metrics.groups.slice(1);
        const tail = previous.metrics.groups[0];
        return { ...previous, metrics: { ...previous.metrics, groups: [...rest, tail] } };
      },
    );
  }, [categoryName, current, end, queryClient, start]);

  const filePicked = useCallback(() => {
    const chosen = groups.filter((group) => picked.has(groupKey(group)));
    if (chosen.length === 0 || bulkCategoryId === NONE) return;
    void save(chosen.map((group) => ({ group, categoryId: bulkCategoryId })));
  }, [bulkCategoryId, groups, picked, save]);

  /** The model's suggestions, joined to the merchants still in the queue. */
  const aiRows = useMemo<AiRow[]>(() => {
    const rows: AiRow[] = [];
    for (const group of groups) {
      const key = groupKey(group);
      const suggestion = aiSuggestions.get(key);
      if (!suggestion) continue;
      const categoryId = aiEdits.get(key) ?? suggestion.category_id;
      // A category can be deleted between asking and filing; drop that row
      // rather than offering a selection the bulk save would reject.
      if (!categoryById.has(categoryId)) continue;
      rows.push({
        key,
        group,
        categoryId,
        confidence: suggestion.confidence,
        reason: suggestion.reason,
      });
    }
    return rows;
  }, [groups, aiSuggestions, aiEdits, categoryById]);

  const aiTickedTotal = useMemo(
    () =>
      aiRows.reduce(
        (sum, row) => (aiPicked.has(row.key) ? sum + row.group.total : sum),
        0,
      ),
    [aiPicked, aiRows],
  );

  const askAi = useCallback(async () => {
    if (aiRunning) return;
    const controller = new AbortController();
    askAbort.current = controller;
    setAiRunning(true);
    setAiProgress(null);
    setAiSummary(null);
    setAiEdits(new Map());
    setAiSuggestions(new Map());
    setAiPicked(new Set());
    let finished: Extract<SuggestionEvent, { type: "done" }> | null = null;
    try {
      // Batches arrive one at a time and are merged as they land, so the rows
      // on screen are fileable while the model works on the rest of the queue.
      await postNdjson<SuggestionEvent>(
        "/analytics/spending/categorizer-suggestions/stream",
        { start, end, category_name: categoryName, limit: 500 },
        (event) => {
          if (event.type === "start") {
            setAiProgress({
              placed: 0,
              considered: event.considered,
              batch: 0,
              batches: event.batches_planned,
            });
            return;
          }
          if (event.type === "batch") {
            const keys = event.suggestions.map(
              (suggestion) => suggestion.merchant_id ?? `payee:${suggestion.name}`,
            );
            setAiSuggestions((previous) => {
              const next = new Map(previous);
              for (const suggestion of event.suggestions) {
                next.set(suggestion.merchant_id ?? `payee:${suggestion.name}`, suggestion);
              }
              return next;
            });
            // Everything the model placed starts ticked: approving the lot is
            // one click, and unticking a row is the correction.
            setAiPicked((previous) => {
              const next = new Set(previous);
              for (const key of keys) next.add(key);
              return next;
            });
            setAiProgress({
              placed: event.placed,
              considered: event.considered,
              batch: event.batch,
              batches: event.batches_planned,
            });
            // A model that answers one batch may answer none of the next; show
            // the rows that did arrive instead of an empty pane.
            setMode("ai");
            return;
          }
          if (event.type === "error") {
            toast.error("Your model could not file these merchants", {
              description: event.detail,
            });
            return;
          }
          finished = event;
          setAiProgress({
            placed: event.placed,
            considered: event.considered,
            batch: event.batches,
            batches: event.batches_planned,
          });
          setAiSummary(describeRun(event));
        },
        controller.signal,
      );
      if (finished) {
        const run: Extract<SuggestionEvent, { type: "done" }> = finished;
        if (run.placed > 0) {
          toast.success(
            run.placed === 1 ? "1 suggestion from your model" : `${run.placed} suggestions from your model`,
            { description: run.detail ?? run.model ?? undefined },
          );
        } else if (run.detail && run.stopped !== "unavailable") {
          toast.error("The model returned nothing usable", { description: run.detail });
        }
      }
    } catch (error) {
      // An abort is the user's Stop or a closed dialog, not a failure.
      if (!controller.signal.aborted) {
        toast.error("The suggestion request failed", {
          description: error instanceof Error ? error.message : String(error),
        });
      }
    } finally {
      if (askAbort.current === controller) askAbort.current = null;
      setAiRunning(false);
    }
  }, [aiRunning, categoryName, end, start]);

  const stopAi = useCallback(() => {
    askAbort.current?.abort();
  }, []);

  const fileAiRows = useCallback(() => {
    const chosen = aiRows.filter((row) => aiPicked.has(row.key));
    if (chosen.length === 0) return;
    void save(chosen.map((row) => ({ group: row.group, categoryId: row.categoryId })));
  }, [aiPicked, aiRows, save]);

  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      // Typing in a control must never file a merchant.
      if (target && ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName)) return;
      if (event.key === "Enter" && mode === "one") {
        event.preventDefault();
        applyCurrent();
      } else if (event.key.toLowerCase() === "s" && mode === "one") {
        event.preventDefault();
        skipCurrent();
      } else if (/^[1-9]$/.test(event.key) && mode === "one") {
        const pick = quickPicks[Number(event.key) - 1];
        if (pick) {
          event.preventDefault();
          setCategoryId(pick.id);
        }
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, mode, applyCurrent, skipCurrent, quickPicks]);

  const done = !queue.isLoading && groups.length === 0;
  const currentSuggestion = current?.suggested_category_name;
  // One live line about the run in progress, or what the last run did. Nothing
  // when there is nothing to say — the button label already explains the action.
  const aiStatus = aiRunning
    ? aiProgress && aiProgress.batch > 0
      ? `Batch ${aiProgress.batch} of ${aiProgress.batches} · ${aiProgress.placed} of ${aiProgress.considered} placed`
      : "Asking your model…"
    : aiSummary;

  return (
    <Dialog open={open} onOpenChange={(next) => !next && onClose()}>
      <DialogContent className="max-w-2xl">
        <DialogHeader>
          <DialogTitle>Categorize {categoryName.toLowerCase()}</DialogTitle>
          <DialogDescription>
            {fmtDate(start)} → {fmtDate(end)}
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-1">
          <div className="flex flex-wrap items-baseline justify-between gap-x-2 text-xs text-muted-foreground">
            <span>
              <span data-money>{fmtMoney(filed.total)}</span> of{" "}
              <span data-money>{fmtMoney(totalAtStart)}</span> filed
            </span>
            <span>
              {groups.length} merchant{groups.length === 1 ? "" : "s"} left
            </span>
          </div>
          <div
            className="h-1.5 w-full overflow-hidden rounded-full bg-muted"
            role="progressbar"
            aria-valuenow={Math.round(progress * 100)}
            aria-valuemin={0}
            aria-valuemax={100}
          >
            <div className="h-full rounded-full bg-primary transition-all" style={{ width: `${progress * 100}%` }} />
          </div>
        </div>

        <div className="flex gap-1 rounded-md border p-0.5 text-xs">
          {(["one", "many", "ai"] as const).map((value) => (
            <button
              key={value}
              type="button"
              onClick={() => setMode(value)}
              className={cn(
                "min-w-0 flex-1 truncate rounded px-2 py-1 transition-colors",
                mode === value ? "bg-primary text-primary-foreground" : "text-muted-foreground hover:bg-muted",
              )}
            >
              {value === "one" ? "One at a time" : value === "many" ? "Tick several" : "AI batch"}
            </button>
          ))}
        </div>

        {/* Buttons and the run status share one line on desktop. On a phone a
            flex row squeezed the sentence into a 40px column, so they stack. */}
        <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:gap-x-3">
          <div className="flex items-center gap-2">
            <Button
              type="button"
              variant="secondary"
              size="sm"
              onClick={askAi}
              disabled={aiRunning || done || groups.length === 0}
              className="gap-1.5"
            >
              {aiRunning ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Sparkles className="h-3.5 w-3.5" />
              )}
              {aiRows.length > 0 ? "Ask again" : "Suggest with AI"}
            </Button>
            {aiRunning ? (
              <Button type="button" variant="outline" size="sm" onClick={stopAi} className="gap-1.5">
                <Square className="h-3 w-3" />
                Stop
              </Button>
            ) : null}
          </div>
          {aiStatus ? (
            <p className="min-w-0 text-2xs text-muted-foreground tabular-nums sm:flex-1">{aiStatus}</p>
          ) : null}
        </div>

        {queue.isLoading ? (
          <Skeleton className="h-48 w-full" />
        ) : queue.isError ? (
          <p className="rounded-lg border border-destructive/40 p-3 text-sm text-destructive">
            The queue could not be loaded. Close this and try again.
          </p>
        ) : done ? (
          <div className="space-y-1 rounded-lg border p-4 text-sm">
            <p className="font-medium">
              {filed.merchants > 0 ? `${filed.merchants} merchant${filed.merchants === 1 ? "" : "s"} filed` : "Nothing left to file"}
            </p>
            <p className="text-muted-foreground">
              {filed.total > 0
                ? `${fmtMoney(filed.total)} moved out of ${categoryName.toLowerCase()} in this period.`
                : `No merchant in ${categoryName.toLowerCase()} is missing a category.`}
            </p>
          </div>
        ) : mode === "one" && current ? (
          <div className="space-y-3 rounded-lg border p-3">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <div>
                <p className="text-sm font-medium">{current.name}</p>
                <p className="text-xs text-muted-foreground">
                  {current.transaction_count} transaction{current.transaction_count === 1 ? "" : "s"} ·{" "}
                  {fmtDate(current.first_date)}
                  {current.first_date !== current.last_date ? ` → ${fmtDate(current.last_date)}` : ""}
                </p>
              </div>
              <p className="text-base font-semibold" data-money>
                {fmtMoney(current.total)}
              </p>
            </div>

            {current.samples.length > 0 ? (
              <ul className="space-y-0.5 font-mono text-2xs text-muted-foreground">
                {current.samples.map((sample) => (
                  <li key={sample} className="truncate">
                    {sample}
                  </li>
                ))}
              </ul>
            ) : null}

            {currentSuggestion ? (
              <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
                <Sparkles className="h-3.5 w-3.5" />
                Your {current.suggested_source === "merchant" ? "merchant default" : "rules"} already say{" "}
                <span className="font-medium text-foreground">{currentSuggestion}</span>
              </p>
            ) : null}

            <div className="flex flex-wrap gap-1.5">
              {quickPicks.map((category, index) => (
                <Button
                  key={category.id}
                  type="button"
                  size="sm"
                  variant={categoryId === category.id ? "default" : "outline"}
                  onClick={() => setCategoryId(category.id)}
                  className="h-7 gap-1.5 px-2 text-xs"
                >
                  <span className="text-2xs text-muted-foreground">{index + 1}</span>
                  {category.name}
                </Button>
              ))}
            </div>

            <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
              <Select value={categoryId} onValueChange={setCategoryId}>
                <SelectTrigger className="h-9 flex-1" aria-label="Category for this merchant">
                  {/* Radix only knows an item's label once its content has mounted, so a
                      card opened with a suggestion already chosen showed an empty box. */}
                  <SelectValue placeholder="Choose a category">
                    {categoryId !== NONE ? (
                      categoryById.get(categoryId)?.name
                    ) : (
                      <span className="text-muted-foreground">Choose a category</span>
                    )}
                  </SelectValue>
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={NONE}>No category</SelectItem>
                  {expenseCategories.length > 0 ? (
                    <SelectGroup>
                      <div className="px-2 py-1.5 text-2xs font-medium uppercase tracking-wide text-muted-foreground">
                        Spending
                      </div>
                      {expenseCategories.map((category) => (
                        <SelectItem key={category.id} value={category.id}>
                          {category.name}
                        </SelectItem>
                      ))}
                    </SelectGroup>
                  ) : null}
                  {otherCategories.length > 0 ? (
                    <SelectGroup>
                      <div className="px-2 py-1.5 text-2xs font-medium uppercase tracking-wide text-muted-foreground">
                        Income and transfers
                      </div>
                      {otherCategories.map((category) => (
                        <SelectItem key={category.id} value={category.id}>
                          {category.name}
                        </SelectItem>
                      ))}
                    </SelectGroup>
                  ) : null}
                </SelectContent>
              </Select>
              <div className="flex gap-2">
                <Button type="button" variant="ghost" size="sm" onClick={skipCurrent} className="gap-1.5">
                  <SkipForward className="h-3.5 w-3.5" />
                  Skip
                </Button>
                <Button
                  type="button"
                  size="sm"
                  onClick={applyCurrent}
                  disabled={saving || categoryId === NONE}
                  className="gap-1.5"
                >
                  <Check className="h-3.5 w-3.5" />
                  File &amp; next
                  <ArrowRight className="h-3.5 w-3.5" />
                </Button>
              </div>
            </div>
            <p className="hidden text-2xs text-muted-foreground sm:block">
              Enter files · S skips · 1–{quickPicks.length} picks a category
            </p>
          </div>
        ) : mode === "ai" ? (
          aiRows.length === 0 ? (
            aiRunning ? null : (
              <div className="space-y-1.5 rounded-lg border border-dashed p-4 text-sm">
                <p className="font-medium">
                  {aiSuggestions.size > 0 ? "Every suggestion is filed" : "Nothing asked yet"}
                </p>
                <p className="text-muted-foreground">
                  {aiSuggestions.size > 0
                    ? `Ask again to place the next ${groups.length} largest.`
                    : `Places ${groups.length} merchant${groups.length === 1 ? "" : "s"}.`}
                </p>
              </div>
            )
          ) : (
            <div className="space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1 text-xs text-muted-foreground">
                <button
                  type="button"
                  className="underline-offset-2 hover:underline"
                  onClick={() =>
                    setAiPicked(
                      aiPicked.size === aiRows.length ? new Set() : new Set(aiRows.map((row) => row.key)),
                    )
                  }
                >
                  {aiPicked.size === aiRows.length ? "Clear all" : "Tick all"}
                </button>
                <div className="flex items-center gap-2">
                  {/* The button carries the count on a phone; the money badge
                      would push it onto a second line. */}
                  <Badge variant="secondary" className="hidden gap-1 sm:inline-flex">
                    <span data-money>{fmtMoney(aiTickedTotal)}</span> ticked
                  </Badge>
                  <Button
                    type="button"
                    size="sm"
                    onClick={fileAiRows}
                    disabled={saving || aiPicked.size === 0}
                  >
                    File {aiPicked.size || ""} merchant{aiPicked.size === 1 ? "" : "s"}
                  </Button>
                </div>
              </div>
              <ul className="max-h-[50vh] min-w-0 space-y-1 overflow-y-auto pr-1 sm:max-h-72">
                {aiRows.map((row) => {
                  const ticked = aiPicked.has(row.key);
                  return (
                    <li
                      key={row.key}
                      className={cn(
                        "flex min-w-0 items-start gap-2 rounded-md border px-2 py-1.5 text-sm",
                        ticked && "border-primary/50 bg-primary/5",
                      )}
                    >
                      <input
                        type="checkbox"
                        checked={ticked}
                        onChange={() =>
                          setAiPicked((prev) => {
                            const next = new Set(prev);
                            if (next.has(row.key)) next.delete(row.key);
                            else next.add(row.key);
                            return next;
                          })
                        }
                        className="mt-1 h-3.5 w-3.5 shrink-0"
                      />
                      {/* Merchant name, then the category control beneath it on a
                          phone: side by side left the name ~90px wide. */}
                      <div className="flex min-w-0 flex-1 flex-col gap-1 sm:flex-row sm:items-center sm:gap-2">
                        <span className="min-w-0 flex-1 truncate" title={row.reason || row.group.name}>
                          {row.group.name}
                          <span className="ml-1.5 text-2xs text-muted-foreground">
                            {row.group.transaction_count}× · {fmtMoney(row.group.total)}
                          </span>
                        </span>
                        <div className="flex min-w-0 items-center gap-1.5 sm:shrink-0">
                          <Select
                            value={row.categoryId}
                            onValueChange={(value) =>
                              setAiEdits((prev) => new Map(prev).set(row.key, value))
                            }
                          >
                            <SelectTrigger
                              className="h-7 min-w-0 flex-1 text-xs sm:w-40 sm:flex-none"
                              aria-label={`Category for ${row.group.name}`}
                            >
                              <SelectValue>{categoryById.get(row.categoryId)?.name}</SelectValue>
                            </SelectTrigger>
                            <SelectContent>
                              {usableCategories.map((category) => (
                                <SelectItem key={category.id} value={category.id}>
                                  {category.name}
                                </SelectItem>
                              ))}
                            </SelectContent>
                          </Select>
                          <Badge
                            variant={
                              row.confidence === "high"
                                ? "positive"
                                : row.confidence === "low"
                                  ? "warning"
                                  : "secondary"
                            }
                            className="shrink-0 text-2xs"
                          >
                            {row.confidence}
                          </Badge>
                        </div>
                      </div>
                    </li>
                  );
                })}
              </ul>
            </div>
          )
        ) : (
          <div className="space-y-3">
            <div className="flex flex-wrap items-center gap-2">
              <Select value={bulkCategoryId} onValueChange={setBulkCategoryId}>
                <SelectTrigger className="h-9 min-w-0 flex-1" aria-label="Category for the ticked merchants">
                  <SelectValue placeholder="File as…">
                    {bulkCategoryId !== NONE ? (
                      categoryById.get(bulkCategoryId)?.name
                    ) : (
                      <span className="text-muted-foreground">File as…</span>
                    )}
                  </SelectValue>
                </SelectTrigger>
                <SelectContent>
                  {usableCategories.map((category) => (
                    <SelectItem key={category.id} value={category.id}>
                      {category.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <Button
                type="button"
                size="sm"
                onClick={filePicked}
                disabled={saving || picked.size === 0 || bulkCategoryId === NONE}
              >
                File {picked.size || ""} merchant{picked.size === 1 ? "" : "s"}
              </Button>
            </div>
            <div className="flex flex-wrap items-center justify-between gap-x-2 text-xs text-muted-foreground">
              <button
                type="button"
                className="underline-offset-2 hover:underline"
                onClick={() =>
                  setPicked(picked.size === groups.length ? new Set() : new Set(groups.map(groupKey)))
                }
              >
                {picked.size === groups.length ? "Clear all" : "Tick all"}
              </button>
              <Badge variant="secondary" className="gap-1">
                <span data-money>{fmtMoney(groups.filter((g) => picked.has(groupKey(g))).reduce((s, g) => s + g.total, 0))}</span>{" "}
                ticked
              </Badge>
            </div>
            <ul className="max-h-64 min-w-0 space-y-1 overflow-y-auto pr-1">
              {groups.map((group) => {
                const key = groupKey(group);
                const checked = picked.has(key);
                return (
                  <li key={key}>
                    <label
                      className={cn(
                        "flex min-w-0 cursor-pointer items-center gap-2 rounded-md border px-2 py-1.5 text-sm",
                        checked && "border-primary/50 bg-primary/5",
                      )}
                    >
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={() =>
                          setPicked((prev) => {
                            const next = new Set(prev);
                            if (next.has(key)) next.delete(key);
                            else next.add(key);
                            return next;
                          })
                        }
                        className="h-3.5 w-3.5"
                      />
                      <span className="min-w-0 flex-1 truncate">{group.name}</span>
                      <span className="shrink-0 text-xs text-muted-foreground">
                        {group.transaction_count}×
                      </span>
                      <span className="shrink-0 text-xs tabular-nums" data-money>
                        {fmtMoney(group.total)}
                      </span>
                    </label>
                  </li>
                );
              })}
            </ul>
          </div>
        )}

        {queue.data?.metrics.truncated ? (
          <p className="text-2xs text-muted-foreground">
            Only the largest merchants are queued; the tally counts every one.
          </p>
        ) : null}
        <Label className="sr-only" htmlFor="categorizer-close">
          Close
        </Label>
      </DialogContent>
    </Dialog>
  );
}
