import { useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import { fmtMoney } from "@/lib/format";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import type { Category, Split, Transaction } from "@/lib/types";

const UNCATEGORIZED = "__none__";

type SplitDraft = { category_id: string; amount: string };

/**
 * Transaction editor.
 *
 * Uses the shared Radix Dialog rather than the previous hand-rolled
 * `fixed inset-0` overlay so Escape, focus trapping and the close button are
 * handled for us.
 */
export function EditTransactionDialog({
  transaction,
  categories,
  onClose,
  onSaved,
}: {
  transaction: Transaction | null;
  categories: Category[];
  onClose: () => void;
  onSaved: () => void;
}) {
  const [category, setCategory] = useState<string>(UNCATEGORIZED);
  const [splitMode, setSplitMode] = useState(false);
  const [drafts, setDrafts] = useState<SplitDraft[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [loadingSplits, setLoadingSplits] = useState(false);

  useEffect(() => {
    if (!transaction) return;
    setCategory(transaction.category_id ?? UNCATEGORIZED);
    setError(null);
    setSplitMode(transaction.split_count > 0);
    if (transaction.split_count > 0) {
      setLoadingSplits(true);
      api
        .get<Split[]>(`/transactions/${transaction.id}/splits`)
        .then((splits) =>
          setDrafts(
            splits.map((split) => ({
              category_id: split.category_id ?? UNCATEGORIZED,
              amount: Number(split.amount).toFixed(2),
            })),
          ),
        )
        .catch(() => setError("Could not load the existing splits."))
        .finally(() => setLoadingSplits(false));
    } else {
      setDrafts([
        { category_id: UNCATEGORIZED, amount: (transaction.amount / 2).toFixed(2) },
        { category_id: UNCATEGORIZED, amount: (transaction.amount / 2).toFixed(2) },
      ]);
    }
  }, [transaction]);

  const splitTotal = useMemo(
    () => drafts.reduce((sum, draft) => sum + (Number.parseFloat(draft.amount) || 0), 0),
    [drafts],
  );

  if (!transaction) return null;

  const save = async () => {
    setSaving(true);
    setError(null);
    try {
      if (splitMode) {
        const filled = drafts.filter((draft) => Number.parseFloat(draft.amount));
        if (filled.length < 2) throw new Error("A split needs at least two parts.");
        if (filled.some((draft) => draft.category_id === UNCATEGORIZED)) throw new Error("Every split needs a category.");
        if (Math.abs(splitTotal - transaction.amount) > 0.01) {
          throw new Error(
            `Splits add up to ${fmtMoney(splitTotal)} but the transaction is ${fmtMoney(transaction.amount)}.`,
          );
        }
        await api.put(`/transactions/${transaction.id}/splits`, filled.map((draft) => ({
          category_id: draft.category_id,
          amount: Number.parseFloat(draft.amount),
        })));
        toast.success("Splits saved", { description: `${filled.length} parts · ${fmtMoney(transaction.amount)}` });
      } else {
        await api.patch(`/transactions/${transaction.id}`, {
          category_id: category === UNCATEGORIZED ? null : category,
        });
        if (transaction.split_count > 0) await api.del(`/transactions/${transaction.id}/splits`);
        const name = categories.find((c) => c.id === category)?.name ?? "Uncategorized";
        toast.success(`Categorized as ${name}`);
      }
      onSaved();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={!!transaction} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-lg">
        <DialogHeader>
          <DialogTitle>Edit transaction</DialogTitle>
          <DialogDescription>
            {transaction.payee ?? transaction.original_description ?? "Transaction"} ·{" "}
            <span data-money>{fmtMoney(transaction.amount)}</span>
          </DialogDescription>
        </DialogHeader>

        <div className="flex gap-2" role="group" aria-label="Category mode">
          <Button variant={splitMode ? "outline" : "default"} size="sm" onClick={() => setSplitMode(false)}>
            Single category
          </Button>
          <Button
            variant={splitMode ? "default" : "outline"}
            size="sm"
            onClick={() => {
              setSplitMode(true);
              if (drafts.length < 2) {
                setDrafts([
                  { category_id: category === UNCATEGORIZED ? UNCATEGORIZED : category, amount: (transaction.amount / 2).toFixed(2) },
                  { category_id: UNCATEGORIZED, amount: (transaction.amount / 2).toFixed(2) },
                ]);
              }
            }}
          >
            Split across categories
          </Button>
        </div>

        {error && (
          <p role="alert" className="rounded-md border border-negative/40 bg-negative/5 px-3 py-2 text-xs text-negative">
            {error}
          </p>
        )}

        {loadingSplits ? (
          <Skeleton className="h-24" />
        ) : !splitMode ? (
          <div className="space-y-1">
            <span className="text-xs text-muted-foreground">Category</span>
            <Select value={category} onValueChange={setCategory}>
              <SelectTrigger>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value={UNCATEGORIZED}>Uncategorized</SelectItem>
                {categories.map((c) => (
                  <SelectItem key={c.id} value={c.id}>
                    {c.name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
        ) : (
          <div className="space-y-2">
            <p className="text-xs text-muted-foreground">
              Splits must add up to the transaction amount. Spending analytics use the split categories.
            </p>
            {drafts.map((draft, index) => (
              <div key={index} className="flex items-center gap-2">
                <Select
                  value={draft.category_id}
                  onValueChange={(value) =>
                    setDrafts((prev) => prev.map((d, i) => (i === index ? { ...d, category_id: value } : d)))
                  }
                >
                  <SelectTrigger className="flex-1">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value={UNCATEGORIZED}>Choose category</SelectItem>
                    {categories.map((c) => (
                      <SelectItem key={c.id} value={c.id}>
                        {c.name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <Input
                  value={draft.amount}
                  onChange={(event) =>
                    setDrafts((prev) => prev.map((d, i) => (i === index ? { ...d, amount: event.target.value } : d)))
                  }
                  className="w-28 text-right tabular-nums"
                  inputMode="decimal"
                  aria-label={`Split ${index + 1} amount`}
                />
                <Button
                  variant="ghost"
                  size="sm"
                  disabled={drafts.length <= 2}
                  onClick={() => setDrafts((prev) => prev.filter((_, i) => i !== index))}
                >
                  Remove
                </Button>
              </div>
            ))}
            <div className="flex items-center justify-between">
              <Button
                variant="outline"
                size="sm"
                onClick={() => setDrafts((prev) => [...prev, { category_id: UNCATEGORIZED, amount: "0.00" }])}
              >
                Add part
              </Button>
              <span
                className={`text-xs tabular-nums ${Math.abs(splitTotal - transaction.amount) > 0.01 ? "text-negative" : "text-positive"}`}
              >
                {fmtMoney(splitTotal)} of {fmtMoney(transaction.amount)}
              </span>
            </div>
          </div>
        )}

        <DialogFooter>
          <Button variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button disabled={saving} onClick={() => void save()}>
            {saving ? "Saving…" : "Save"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
