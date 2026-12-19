import { useMemo } from "react";
import { useQuery } from "@tanstack/react-query";
import { X } from "lucide-react";
import { api } from "@/lib/api";
import { fmtDate, fmtMoney, signClass } from "@/lib/format";
import { useAccounts } from "@/lib/queries";
import { cn } from "@/lib/utils";
import type { Transaction } from "@/lib/types";
import type { SankeySegment } from "@/lib/sankey";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

export interface SankeySegmentSelection {
  label: string;
  segment: SankeySegment;
}

interface SegmentTransactionsResponse {
  transactions: Transaction[];
  count: number;
  truncated: boolean;
  caveat: string | null;
}

function segmentQuery(selection: SankeySegmentSelection): string {
  const { segment } = selection;
  const params = new URLSearchParams({ segment: segment.type });
  if (segment.category) params.set("category", segment.category);
  if (segment.essential !== undefined) params.set("essential", String(segment.essential));
  if (segment.merchantId) params.set("merchant_id", segment.merchantId);
  else if (segment.merchantName) params.set("merchant_name", segment.merchantName);
  for (const category of segment.excludeCategories ?? []) {
    params.append("exclude_categories", category);
  }
  return params.toString();
}

export function SankeySegmentTransactions({
  start,
  end,
  selection,
  onClear,
  onEditMerchant,
  onCategorizeMerchants,
}: {
  start: string;
  end: string;
  selection: SankeySegmentSelection;
  onClear: () => void;
  onEditMerchant?: () => void;
  onCategorizeMerchants?: () => void;
}) {
  const query = segmentQuery(selection);
  const accounts = useAccounts();
  const { data, isLoading, error } = useQuery({
    queryKey: ["sankey-segment-transactions", start, end, query],
    queryFn: () =>
      api.get<SegmentTransactionsResponse>(
        `/analytics/income-allocation/transactions?start=${start}&end=${end}&${query}`,
      ),
  });

  const rows = data?.transactions ?? [];
  const total = rows.reduce((sum, txn) => sum + Math.abs(txn.amount), 0);
  const count = data?.count ?? rows.length;
  const hasSplits = rows.some((txn) => txn.split_count > 0);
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

  return (
    <div className="rounded-lg border bg-background/40">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b px-3 py-2">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="truncate text-xs font-semibold">{selection.label} transactions</h3>
            <Badge variant="secondary">
              {count} transaction{count === 1 ? "" : "s"}
            </Badge>
          </div>
          <p className="mt-0.5 text-2xs text-muted-foreground">
            {fmtDate(start)} → {fmtDate(end)}
            {rows.length > 0 ? ` · ${fmtMoney(total)} shown` : ""}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {selection.segment.type === "merchant" && selection.segment.merchantId && onEditMerchant ? (
            <Button type="button" size="sm" variant="outline" onClick={onEditMerchant}>
              Merchant details
            </Button>
          ) : null}
          {selection.segment.type === "other_merchants" && onCategorizeMerchants ? (
            <Button type="button" size="sm" variant="outline" onClick={onCategorizeMerchants}>
              Categorize merchants
            </Button>
          ) : null}
          <Button
            type="button"
            size="icon"
            variant="ghost"
            className="h-7 w-7"
            aria-label="Clear selected segment"
            onClick={onClear}
          >
            <X className="h-3.5 w-3.5" aria-hidden />
          </Button>
        </div>
      </div>

      {data?.caveat ? (
        <p className="border-b px-3 py-2 text-2xs text-muted-foreground">{data.caveat}</p>
      ) : null}
      {hasSplits ? (
        <p className="border-b px-3 py-2 text-2xs text-muted-foreground">
          Split transactions show their full amount and can appear under more than one category.
        </p>
      ) : null}

      <div className="max-h-[42vh] overflow-y-auto">
        {isLoading ? (
          <div className="space-y-2 p-3">
            <Skeleton className="h-8 w-full" />
            <Skeleton className="h-8 w-full" />
            <Skeleton className="h-8 w-full" />
          </div>
        ) : error ? (
          <Alert variant="warning" className="m-3">
            Could not load transactions for this segment.{" "}
            {error instanceof Error ? error.message : ""}
          </Alert>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Date</TableHead>
                <TableHead className="hidden sm:table-cell">Description</TableHead>
                <TableHead>Category</TableHead>
                <TableHead className="text-right">Amount</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((txn) => {
                const description = txn.original_description ?? txn.payee ?? "—";
                return (
                  <TableRow key={txn.id}>
                    <TableCell className="whitespace-nowrap px-2 sm:px-3">
                      {fmtDate(txn.posted_date)}
                      <span className="mt-0.5 block max-w-[140px] truncate text-2xs text-muted-foreground sm:hidden">
                        {accountLabels.get(txn.account_id) ?? "Unknown account"}
                      </span>
                    </TableCell>
                    <TableCell className="hidden max-w-[280px] truncate text-muted-foreground sm:table-cell">
                      {description}
                    </TableCell>
                    <TableCell className="px-2 sm:px-3">
                      <span className="flex flex-wrap items-center gap-1.5">
                        {txn.category_name ?? "Uncategorized"}
                        {txn.split_count > 0 ? <Badge variant="secondary">split</Badge> : null}
                        {txn.category_source === "user" ? (
                          <Badge variant="secondary">you</Badge>
                        ) : null}
                      </span>
                    </TableCell>
                    <TableCell
                      data-money
                      className={cn(
                        "px-2 text-right tabular-nums sm:px-3",
                        signClass(txn.amount),
                      )}
                    >
                      {fmtMoney(txn.amount)}
                    </TableCell>
                  </TableRow>
                );
              })}
              {rows.length === 0 ? (
                <TableRow>
                  <TableCell colSpan={4} className="text-center text-muted-foreground">
                    No individual transactions for this segment in this period.
                  </TableCell>
                </TableRow>
              ) : null}
              {data?.truncated ? (
                <TableRow>
                  <TableCell colSpan={4} className="text-2xs text-muted-foreground">
                    Showing the first {rows.length} of {count} transactions.
                  </TableCell>
                </TableRow>
              ) : null}
            </TableBody>
          </Table>
        )}
      </div>
    </div>
  );
}
