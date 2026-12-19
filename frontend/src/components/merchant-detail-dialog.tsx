import { Fragment, useEffect, useMemo, useState, type ReactNode } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronDown, MessageCircle } from "lucide-react";
import { useNavigate } from "react-router-dom";
import { askAbout } from "@/lib/ask";
import { toast } from "sonner";
import { api } from "@/lib/api";
import { useAccounts, useCategories } from "@/lib/queries";
import { fmtDate, fmtMoney } from "@/lib/format";
import { cn } from "@/lib/utils";
import type { ManagedMerchant, MerchantDetail, Transaction } from "@/lib/types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectGroup, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

const NONE = "__none__";
const MAX_ROWS = 2000;

interface CategorizeResult {
  merchant: ManagedMerchant;
  updated_transactions: number;
  skipped_transactions: number;
}

/**
 * Everything behind one merchant band in the Sankey: the transactions for the
 * period the user is looking at, plus the merchant default that decides the
 * category of future imports. Saving can also repair the transactions already
 * in that period.
 */
export function MerchantDetailDialog({
  merchantId,
  name,
  start,
  end,
  onClose,
}: {
  merchantId: string | null;
  name: string;
  start: string;
  end: string;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const categories = useCategories();
  const accounts = useAccounts();

  const merchant = useQuery({
    queryKey: ["merchant", merchantId, start, end],
    queryFn: () =>
      api.get<MerchantDetail>(
        `/merchants/${merchantId}?start_date=${start}&end_date=${end}`,
      ),
    enabled: merchantId !== null,
  });

  const txns = useQuery({
    queryKey: ["merchant-txns", merchantId, start, end],
    queryFn: () =>
      api.get<Transaction[]>(
        `/transactions?merchant_id=${merchantId}&start_date=${start}&end_date=${end}&limit=${MAX_ROWS}`,
      ),
    enabled: merchantId !== null,
  });

  const [categoryId, setCategoryId] = useState<string>(NONE);
  const [applyExisting, setApplyExisting] = useState(false);
  const [scope, setScope] = useState<"period" | "all">("period");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    setCategoryId(merchant.data?.default_category_id ?? NONE);
  }, [merchantId, merchant.data?.default_category_id]);

  useEffect(() => {
    setApplyExisting(false);
    setScope("period");
  }, [merchantId]);

  const usableCategories = useMemo(
    () => (categories.data ?? []).filter((category) => category.kind !== "uncategorized"),
    [categories.data],
  );
  const spendingCategories = usableCategories.filter((category) => category.kind === "expense");
  const incomeCategories = usableCategories.filter((category) => category.kind === "income");
  const transferCategories = usableCategories.filter((category) => category.kind === "transfer");

  const rows = txns.data ?? [];
  const rowTotal = rows.reduce((sum, txn) => sum + Math.abs(txn.amount), 0);
  // Server-side numbers cover the whole period even if the row list is capped.
  const periodCount = merchant.data?.period_transactions ?? rows.length;
  const total = merchant.data?.period_total ?? rowTotal;
  const selectedCategory = usableCategories.find((category) => category.id === categoryId);
  const accountLabels = useMemo(
    () =>
      new Map(
        (accounts.data ?? []).map((account) => [
          account.id,
          `${account.name} · ${account.subtype ?? account.type}`,
        ]),
      ),
    [accounts.data],
  );
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const toggleExpanded = (id: string) =>
    setExpanded((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const save = async () => {
    if (!merchantId) return;
    setSaving(true);
    try {
      const result = await api.post<CategorizeResult>(`/merchants/${merchantId}/categorize`, {
        category_id: categoryId === NONE ? null : categoryId,
        apply_existing: applyExisting,
        ...(applyExisting && scope === "period" ? { start_date: start, end_date: end } : {}),
      });
      const updated = result.updated_transactions;
      const skipped = result.skipped_transactions;
      toast.success(
        selectedCategory ? `Future activity categorized as ${selectedCategory.name}` : "Merchant default cleared",
        {
          description:
            applyExisting && updated > 0
              ? `${updated} existing transaction${updated === 1 ? "" : "s"} updated${
                  skipped > 0
                    ? ` · ${skipped} transfer/split transaction${skipped === 1 ? "" : "s"} left untouched`
                    : ""
                }`
              : "New transactions from this merchant will use this category.",
        },
      );
      for (const key of ["merchant", "merchant-txns", "merchants-manage", "transactions"]) {
        void queryClient.invalidateQueries({ queryKey: [key] });
      }
      for (const key of [
        "spending",
        "sankey-flows",
        "sankey-cashflow",
        "income-allocation",
        "sankey-segment-transactions",
        "monthly-cats",
        "drill",
        "overview",
      ]) {
        void queryClient.invalidateQueries({ queryKey: [key] });
      }
    } catch (error) {
      toast.error("Could not update the merchant category", {
        description: error instanceof Error ? error.message : String(error),
      });
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={merchantId !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-3xl">
        <DialogHeader>
          <DialogTitle>{name}</DialogTitle>
          <DialogDescription>
            {fmtDate(start)} → {fmtDate(end)} · {periodCount} transaction
            {periodCount === 1 ? "" : "s"} · <span data-money>{fmtMoney(total)}</span>
          </DialogDescription>
        </DialogHeader>

        <MerchantFacts detail={merchant.data} loading={merchant.isLoading} />

        <div className="grid gap-3 rounded-lg border p-3">
          <div className="space-y-1.5">
            <Label htmlFor="merchant-default-category">Default category</Label>
            <Select value={categoryId} onValueChange={setCategoryId}>
              <SelectTrigger id="merchant-default-category">
                <SelectValue placeholder="Choose a category" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value={NONE}>No default</SelectItem>
                {spendingCategories.length > 0 ? (
                  <SelectGroup>
                    <div className="px-2 py-1.5 text-2xs font-medium uppercase tracking-wide text-muted-foreground">
                      Spending
                    </div>
                    {spendingCategories.map((category) => (
                      <SelectItem key={category.id} value={category.id}>
                        {category.name}
                      </SelectItem>
                    ))}
                  </SelectGroup>
                ) : null}
                {incomeCategories.length > 0 ? (
                  <SelectGroup>
                    <div className="px-2 py-1.5 text-2xs font-medium uppercase tracking-wide text-muted-foreground">
                      Income
                    </div>
                    {incomeCategories.map((category) => (
                      <SelectItem key={category.id} value={category.id}>
                        {category.name}
                      </SelectItem>
                    ))}
                  </SelectGroup>
                ) : null}
                {transferCategories.length > 0 ? (
                  <SelectGroup>
                    <div className="px-2 py-1.5 text-2xs font-medium uppercase tracking-wide text-muted-foreground">
                      Transfer categories
                    </div>
                    {transferCategories.map((category) => (
                      <SelectItem key={category.id} value={category.id}>
                        {category.name}
                      </SelectItem>
                    ))}
                  </SelectGroup>
                ) : null}
              </SelectContent>
            </Select>
            <p className="text-2xs text-muted-foreground">
              Used automatically for future imports from this merchant
              {merchant.data?.category_name ? ` (currently ${merchant.data.category_name})` : ""}.
            </p>
            {selectedCategory?.kind === "transfer" ? (
              <p className="text-2xs text-muted-foreground">
                <span className="font-medium text-foreground">{selectedCategory.name}</span> is a
                transfer category: these transactions leave Spending and count as investing when they move money into an asset.
              </p>
            ) : null}
          </div>
          <label className="flex items-start gap-2 text-sm">
            <input
              id="merchant-apply-existing"
              type="checkbox"
              className="mt-0.5 h-4 w-4 rounded border-input"
              checked={applyExisting}
              onChange={(event) => setApplyExisting(event.target.checked)}
            />
            <span>
              Also recategorize existing transactions
              <span className="block text-2xs text-muted-foreground">
                {rows.length} transaction{rows.length === 1 ? "" : "s"} in this period. Transfers and
                split transactions keep their allocation.
              </span>
            </span>
          </label>
          {applyExisting ? (
            <Select value={scope} onValueChange={(value) => setScope(value as "period" | "all")}>
              <SelectTrigger aria-label="Recategorize scope" className="h-8 w-full sm:w-64">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="period">
                  This period only ({fmtDate(start)} → {fmtDate(end)})
                </SelectItem>
                <SelectItem value="all">All time</SelectItem>
              </SelectContent>
            </Select>
          ) : null}
          <Button
            className="w-full sm:w-auto sm:justify-self-end"
            onClick={() => void save()}
            disabled={saving || merchant.isLoading}
          >
            {saving ? "Saving…" : "Save category"}
          </Button>
        </div>

        <div
          className={cn(
            "overflow-y-auto rounded-md border",
            expanded.size > 0 ? "" : "max-h-[38vh] sm:max-h-[45vh]",
          )}
        >
          {txns.isLoading ? (
            <Skeleton className="h-40" />
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Date</TableHead>
                  <TableHead className="hidden sm:table-cell">Description</TableHead>
                  <TableHead>Category</TableHead>
                  <TableHead className="text-right">Amount</TableHead>
                  <TableHead className="w-6 pl-0" />
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((txn) => {
                  const open = expanded.has(txn.id);
                  const description = txn.original_description ?? txn.payee ?? "—";
                  return (
                    <Fragment key={txn.id}>
                      <TableRow
                        className="cursor-pointer"
                        onClick={() => toggleExpanded(txn.id)}
                        aria-expanded={open}
                      >
                        <TableCell className="whitespace-nowrap px-2 sm:px-3">
                          {fmtDate(txn.posted_date)}
                          <span className="mt-0.5 block max-w-[92px] truncate text-2xs text-muted-foreground sm:hidden">
                            {accountLabels.get(txn.account_id) ?? "Unknown account"}
                          </span>
                        </TableCell>
                        <TableCell className="hidden max-w-[260px] truncate text-muted-foreground sm:table-cell">
                          {description}
                        </TableCell>
                        <TableCell className="px-2 sm:px-3">
                          <span className="flex items-center gap-1.5">
                            {txn.category_name ?? "Uncategorized"}
                            {txn.category_source === "user" && (
                              <Badge variant="secondary">you</Badge>
                            )}
                          </span>
                        </TableCell>
                        <TableCell data-money className="px-2 text-right tabular-nums sm:px-3">
                          {fmtMoney(txn.amount)}
                        </TableCell>
                        <TableCell className="w-6 pl-0 text-muted-foreground">
                          <ChevronDown
                            className={cn("h-3.5 w-3.5 transition-transform", open && "rotate-180")}
                            aria-hidden
                          />
                        </TableCell>
                      </TableRow>
                      {open ? (
                        <TableRow className="bg-muted/30 hover:bg-muted/30">
                          <TableCell colSpan={5} className="py-2">
                            <TransactionFacts
                              txn={txn}
                              accountName={accountLabels.get(txn.account_id) ?? "Unknown account"}
                            />
                          </TableCell>
                        </TableRow>
                      ) : null}
                    </Fragment>
                  );
                })}
                {rows.length === 0 && (
                  <TableRow>
                    <TableCell colSpan={5} className="text-center text-muted-foreground">
                      No transactions from this merchant in this period.
                    </TableCell>
                  </TableRow>
                )}
                {rows.length >= MAX_ROWS && (
                  <TableRow>
                    <TableCell colSpan={5} className="text-2xs text-muted-foreground">
                      Showing the first {MAX_ROWS} transactions for this merchant.
                    </TableCell>
                  </TableRow>
                )}
              </TableBody>
            </Table>
          )}
        </div>

        <div className="flex items-center justify-between gap-3">
          <p className="text-2xs text-muted-foreground">
            Tap a row for the account, statement text and category source.
          </p>
          <div className="flex items-center gap-2">
            <Button
              variant="ghost"
              onClick={() =>
                askAbout(navigate, {
                  type: "merchant",
                  id: merchantId ?? name,
                  title: name,
                  prompt: `Tell me about my spending at ${name}: is the total unusual, and is there a recurring subscription or price change here?`,
                  facts: {
                    merchant: name,
                    total,
                    transactions: periodCount,
                    start,
                    end,
                    default_category_id: categoryId,
                  },
                })
              }
            >
              <MessageCircle className="me-1 h-3.5 w-3.5" aria-hidden />
              Ask about this merchant
            </Button>
            <Button variant="outline" onClick={onClose}>
              Close
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

const SOURCE_LABEL: Record<string, string> = {
  none: "not categorized",
  import: "from the bank import",
  system: "system default",
  user: "set by you",
  merchant: "merchant default",
  rule: "matched a rule",
};

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-2xs uppercase tracking-wide text-muted-foreground">{label}</dt>
      <dd className="break-words text-xs text-foreground">{children}</dd>
    </div>
  );
}

/** What this merchant actually is: the bank lines, where they land, how far back. */
function MerchantFacts({
  detail,
  loading,
}: {
  detail: MerchantDetail | undefined;
  loading: boolean;
}) {
  if (loading && !detail) return <Skeleton className="h-24 rounded-lg" />;
  if (!detail) return null;

  const descriptors = detail.descriptors ?? [];
  const accounts = detail.accounts ?? [];

  return (
    <div className="space-y-3 rounded-lg border bg-muted/20 p-3">
      <dl className="grid gap-x-6 gap-y-2 sm:grid-cols-3">
        <Fact label="How it appears on statements">
          {descriptors.length === 0 ? (
            "—"
          ) : (
            <ul className="space-y-0.5">
              {descriptors.map((descriptor) => (
                <li key={descriptor.text} className="flex min-w-0 items-baseline gap-2">
                  <span className="min-w-0 flex-1 break-all font-mono text-2xs" title={descriptor.text}>
                    {descriptor.text}
                  </span>
                  <span className="shrink-0 text-2xs text-muted-foreground">
                    ×{descriptor.transaction_count}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </Fact>
        <Fact label="Accounts">
          {accounts.length === 0 ? (
            "—"
          ) : (
            <ul className="space-y-0.5">
              {accounts.map((account) => (
                <li key={account.id} className="break-words">
                  {account.name}
                  <span className="block text-2xs text-muted-foreground">
                    {account.transaction_count} transaction
                    {account.transaction_count === 1 ? "" : "s"} · {fmtMoney(account.total)}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </Fact>
        <Fact label="Seen">
          {detail.first_seen && detail.last_seen
            ? detail.first_seen === detail.last_seen
              ? fmtDate(detail.first_seen)
              : `${fmtDate(detail.first_seen)} → ${fmtDate(detail.last_seen)}`
            : "—"}
          <span className="block text-2xs text-muted-foreground">
            {detail.transaction_count} transaction{detail.transaction_count === 1 ? "" : "s"} all
            time
            {detail.uncategorized_transactions > 0
              ? ` · ${detail.uncategorized_transactions} uncategorized in this period`
              : ""}
          </span>
          {detail.category_name ? (
            <span className="block text-2xs text-muted-foreground">
              Default category: {detail.category_name}
            </span>
          ) : (
            <span className="block text-2xs text-muted-foreground">No default category</span>
          )}
        </Fact>
      </dl>
    </div>
  );
}

/** One expanded transaction row: every stored field, including the raw bank text. */
function TransactionFacts({ txn, accountName }: { txn: Transaction; accountName: string }) {
  return (
    <dl className="grid gap-x-6 gap-y-2 sm:grid-cols-3">
      <Fact label="Account">{accountName}</Fact>
      <Fact label="Statement text">
        <span className="font-mono text-2xs">{txn.original_description ?? "—"}</span>
      </Fact>
      <Fact label="Payee">{txn.payee ?? "—"}</Fact>
      <Fact label="Category">
        {txn.category_name ?? "Uncategorized"}
        <span className="block text-2xs text-muted-foreground">
          {SOURCE_LABEL[txn.category_source] ?? txn.category_source}
        </span>
      </Fact>
      <Fact label="Status">{txn.status}</Fact>
      <Fact label="Flags">
        {[
          txn.is_transfer ? "transfer" : null,
          txn.split_count > 0 ? `split across ${txn.split_count} categories` : null,
          txn.is_recurring ? "recurring" : null,
        ]
          .filter(Boolean)
          .join(" · ") || "—"}
      </Fact>
      {txn.notes ? <Fact label="Notes">{txn.notes}</Fact> : null}
    </dl>
  );
}
