import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { CheckCheck, Tag } from "lucide-react";
import { api } from "@/lib/api";
import { resolvePreset } from "@/lib/dates";
import { fmtDate, fmtMoney } from "@/lib/format";
import { useCategories } from "@/lib/queries";
import { useHotkey } from "@/lib/hotkeys";
import { UI_EVENT } from "@/lib/ui-events";
import type { Transaction } from "@/lib/types";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";

/**
 * Triage the "uncategorized" pile without leaving the page you are on.
 *
 * This replaces the old path (Transactions → toggle filter → find row → open
 * modal → pick → save → repeat). Each pick PATCHes immediately and drops the row
 * from the list, so the queue shrinks as you work.
 *
 * Note: pecunia has no manual transaction entry endpoint (the API exposes GET /
 * PATCH / DELETE on /transactions), so the global quick action is triage, not
 * creation.
 */
export function QuickCategorize() {
  const [open, setOpen] = useState(false);

  useHotkey({ key: "c", alt: true }, () => setOpen(true));
  useEffect(() => {
    const onOpen = () => setOpen(true);
    window.addEventListener(UI_EVENT.quickCategorize, onOpen);
    return () => window.removeEventListener(UI_EVENT.quickCategorize, onOpen);
  }, []);

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogContent className="max-w-2xl">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Tag className="h-4 w-4" /> Categorize uncategorized
          </DialogTitle>
          <DialogDescription>
            Assign a category and the row disappears from the queue. Nothing is saved to the transaction beyond the
            category.
          </DialogDescription>
        </DialogHeader>
        {open && <QuickCategorizeBody onDone={() => setOpen(false)} />}
      </DialogContent>
    </Dialog>
  );
}

function QuickCategorizeBody({ onDone }: { onDone: () => void }) {
  const queryClient = useQueryClient();
  const range = useMemo(() => resolvePreset("last_12_months"), []);
  const [savingId, setSavingId] = useState<string | null>(null);
  const [assigned, setAssigned] = useState(0);

  const uncategorized = useQuery({
    queryKey: ["transactions", "uncategorized", range.start, range.end],
    queryFn: () =>
      api.get<Transaction[]>(
        `/transactions?uncategorized_only=true&limit=25&start_date=${range.start}&end_date=${range.end}`,
      ),
  });

  const categories = useCategories();
  const expenseCategories = useMemo(
    () => (categories.data ?? []).filter((c) => c.kind === "expense" || c.kind === "income"),
    [categories.data],
  );

  const rows = uncategorized.data ?? [];

  const assign = async (txn: Transaction, categoryId: string) => {
    setSavingId(txn.id);
    const categoryName = expenseCategories.find((c) => c.id === categoryId)?.name ?? "category";
    try {
      await api.patch(`/transactions/${txn.id}`, { category_id: categoryId });
      // Drop the row locally first so the queue feels instant, then refetch.
      queryClient.setQueryData<Transaction[]>(
        ["transactions", "uncategorized", range.start, range.end],
        (prev) => (prev ?? []).filter((row) => row.id !== txn.id),
      );
      void queryClient.invalidateQueries({ queryKey: ["transactions"] });
      void queryClient.invalidateQueries({ queryKey: ["spending"] });
      void queryClient.invalidateQueries({ queryKey: ["overview"] });
      setAssigned((n) => n + 1);
      toast.success(`Categorized as ${categoryName}`, {
        description: `${txn.payee ?? txn.original_description ?? "Transaction"} · ${fmtMoney(txn.amount)}`,
      });
    } catch (error) {
      toast.error("Could not save the category", {
        description: error instanceof Error ? error.message : String(error),
      });
    } finally {
      setSavingId(null);
    }
  };

  if (uncategorized.isLoading) {
    return (
      <div className="space-y-2">
        {Array.from({ length: 4 }).map((_, index) => (
          <Skeleton key={index} className="h-12" />
        ))}
      </div>
    );
  }

  if (rows.length === 0) {
    return (
      <div className="flex flex-col items-center gap-2 py-8 text-center">
        <CheckCheck className="h-8 w-8 text-positive" />
        <p className="text-sm font-medium">Nothing left to categorize</p>
        <p className="max-w-sm text-xs text-muted-foreground">
          {assigned > 0
            ? `${assigned} transaction${assigned === 1 ? "" : "s"} categorized in this pass.`
            : "Every transaction in the last 12 months already has a category."}
        </p>
        <button className="mt-2 text-xs underline underline-offset-2" onClick={onDone} type="button">
          Close
        </button>
      </div>
    );
  }

  return (
    <div className="space-y-2">
      <p className="text-xs text-muted-foreground">
        {rows.length} uncategorized in the last 12 months{assigned > 0 ? ` · ${assigned} done` : ""}
      </p>
      <ul className="max-h-[55vh] space-y-1 overflow-y-auto pe-1">
        {rows.map((txn) => (
          <li
            key={txn.id}
            className="flex flex-wrap items-center gap-2 rounded-md border px-2.5 py-2 sm:flex-nowrap"
          >
            <div className="min-w-0 flex-1">
              <p className="truncate text-sm font-medium">{txn.payee ?? txn.original_description ?? "Transaction"}</p>
              <p className="text-2xs text-muted-foreground">{fmtDate(txn.posted_date)}</p>
            </div>
            <span
              data-money
              className={`shrink-0 text-sm tabular-nums ${txn.amount > 0 ? "text-positive" : "text-negative"}`}
            >
              {fmtMoney(txn.amount)}
            </span>
            <Select
              value=""
              onValueChange={(value) => void assign(txn, value)}
              disabled={savingId === txn.id}
            >
              <SelectTrigger className="w-40 shrink-0" aria-label={`Category for ${txn.payee ?? "transaction"}`}>
                <SelectValue placeholder={savingId === txn.id ? "Saving…" : "Choose…"} />
              </SelectTrigger>
              <SelectContent>
                {expenseCategories.map((category) => (
                  <SelectItem key={category.id} value={category.id}>
                    {category.name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </li>
        ))}
      </ul>
      <p className="text-2xs text-muted-foreground">
        Showing the 25 most recent.{" "}
        <Link
          to="/transactions?uncategorized=true"
          onClick={onDone}
          className="underline underline-offset-2 hover:text-foreground"
        >
          Open Transactions with the uncategorized filter
        </Link>{" "}
        for the full list.
      </p>
    </div>
  );
}
