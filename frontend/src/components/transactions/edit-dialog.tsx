import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { toast } from "sonner";
import { ChevronLeft, ChevronRight, Link2, MessageCircle } from "lucide-react";
import { askAbout } from "@/lib/ask";
import { api } from "@/lib/api";
import { fmtDate, fmtMoney } from "@/lib/format";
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
  onPrevious,
  onNext,
  hasPrevious = false,
  hasNext = false,
}: {
  transaction: Transaction | null;
  categories: Category[];
  onClose: () => void;
  onSaved: () => void;
  onPrevious?: () => void;
  onNext?: () => void;
  hasPrevious?: boolean;
  hasNext?: boolean;
}) {
  const navigate = useNavigate();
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
      <DialogContent className="left-auto right-0 top-0 h-[100dvh] max-h-[100dvh] w-full max-w-md translate-x-0 translate-y-0 rounded-none border-y-0 border-r-0 p-5 sm:p-6">
        <DialogHeader>
          <div className="flex items-center justify-between gap-2 pe-8">
            <div className="min-w-0">
              <DialogTitle>Transaction details</DialogTitle>
              <DialogDescription>
                {transaction.payee ?? transaction.original_description ?? "Transaction"} ·{" "}
                <span data-money>{fmtMoney(transaction.amount)}</span>
              </DialogDescription>
            </div>
            <div className="flex shrink-0 items-center gap-1">
              <Button
                variant="outline"
                size="icon"
                className="h-8 w-8"
                aria-label="Previous transaction"
                disabled={!hasPrevious}
                onClick={onPrevious}
              >
                <ChevronLeft className="h-4 w-4" />
              </Button>
              <Button
                variant="outline"
                size="icon"
                className="h-8 w-8"
                aria-label="Next transaction"
                disabled={!hasNext}
                onClick={onNext}
              >
                <ChevronRight className="h-4 w-4" />
              </Button>
            </div>
          </div>
        </DialogHeader>

        <div className="rounded-md border bg-muted/30 p-3 text-xs">
          <p className="text-muted-foreground">
            {fmtDate(transaction.posted_date)} · {transaction.status} · {transaction.currency}
          </p>
          {transaction.original_description && (
            <p className="mt-1 break-words text-muted-foreground">
              Statement: <span className="text-foreground">{transaction.original_description}</span>
            </p>
          )}
          {transaction.refund_of_id && (
            <p className="mt-2 flex items-start gap-1.5 text-positive">
              <Link2 className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden />
              <span>
                Linked refund of{" "}
                <span className="font-medium">
                  {transaction.refund_of_payee ?? "an earlier purchase"}
                </span>
                {transaction.refund_of_date ? ` on ${fmtDate(transaction.refund_of_date)}` : ""}
                {transaction.refund_of_amount != null ? ` for ${fmtMoney(transaction.refund_of_amount)}` : ""}.
              </span>
            </p>
          )}
        </div>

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

        {transaction.refund_of_id && (
          <p className="text-xs text-muted-foreground">
            Linked refund of {transaction.refund_of_payee ?? "an earlier charge"}
            {transaction.refund_of_amount != null ? ` (${fmtMoney(transaction.refund_of_amount)})` : ""}
            {transaction.refund_of_date ? ` on ${transaction.refund_of_date}` : ""}.
          </p>
        )}

        <DialogFooter>
          <Button
            variant="ghost"
            onClick={() =>
              askAbout(navigate, {
                type: "transaction",
                id: transaction.id,
                title: transaction.merchant_name ?? transaction.payee ?? "Transaction",
                prompt: `Explain this transaction: ${fmtMoney(transaction.amount)} on ${transaction.posted_date}. Is it unusual, and how should I handle or categorize it?`,
                facts: {
                  amount: transaction.amount,
                  posted_date: transaction.posted_date,
                  payee: transaction.payee,
                  merchant_name: transaction.merchant_name,
                  category_name: transaction.category_name,
                  refund_of_id: transaction.refund_of_id,
                },
              })
            }
          >
            <MessageCircle className="me-1 h-3.5 w-3.5" aria-hidden />
            Ask about this
          </Button>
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
