import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { SectionCard } from "@/components/stat-card";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { fmtDate, fmtMoney } from "@/lib/format";
import type { Account, Category, Transaction } from "@/lib/types";

export default function TransactionsPage() {
  const queryClient = useQueryClient();
  const [accountId, setAccountId] = useState<string>("all");
  const [categoryId, setCategoryId] = useState<string>("all");
  const [search, setSearch] = useState("");
  const [startDate, setStartDate] = useState(() => {
    const d = new Date();
    d.setMonth(d.getMonth() - 1);
    return d.toISOString().slice(0, 10);
  });
  const [endDate, setEndDate] = useState(() => new Date().toISOString().slice(0, 10));
  const [editing, setEditing] = useState<Transaction | null>(null);

  const accounts = useQuery({ queryKey: ["accounts"], queryFn: () => api.get<Account[]>("/accounts") });
  const categories = useQuery({ queryKey: ["categories"], queryFn: () => api.get<Category[]>("/categories") });

  const params = new URLSearchParams();
  if (accountId !== "all") params.set("account_id", accountId);
  if (categoryId !== "all") params.set("category_id", categoryId);
  params.set("start_date", startDate);
  params.set("end_date", endDate);
  params.set("limit", "300");

  const txns = useQuery({
    queryKey: ["transactions", params.toString()],
    queryFn: () => api.get<Transaction[]>(`/transactions?${params.toString()}`),
  });

  const saveCategory = async () => {
    if (!editing) return;
    await api.patch(`/transactions/${editing.id}`, {
      category_id: categoryId === "all" ? null : categoryId,
    });
    await queryClient.invalidateQueries({ queryKey: ["transactions"] });
    setEditing(null);
  };

  const expenseCategories = (categories.data ?? []).filter((c) => c.kind === "expense" || c.kind === "uncategorized");

  return (
    <>
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Transactions</h1>
        <p className="text-sm text-muted-foreground">Review, recategorize, and audit your imported data.</p>
      </div>

      <div className="flex flex-wrap items-end gap-3">
        <div className="space-y-1">
          <span className="text-xs text-muted-foreground">Account</span>
          <Select value={accountId} onValueChange={setAccountId}>
            <SelectTrigger className="w-44"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All accounts</SelectItem>
              {(accounts.data ?? []).map((a) => (
                <SelectItem key={a.id} value={a.id}>{a.name}</SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <div className="space-y-1">
          <span className="text-xs text-muted-foreground">Category</span>
          <Select value={categoryId} onValueChange={setCategoryId}>
            <SelectTrigger className="w-44"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All categories</SelectItem>
              {expenseCategories.map((c) => (
                <SelectItem key={c.id} value={c.id}>{c.name}</SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <div className="space-y-1">
          <span className="text-xs text-muted-foreground">From</span>
          <Input type="date" value={startDate} onChange={(e) => setStartDate(e.target.value)} className="w-40" />
        </div>
        <div className="space-y-1">
          <span className="text-xs text-muted-foreground">To</span>
          <Input type="date" value={endDate} onChange={(e) => setEndDate(e.target.value)} className="w-40" />
        </div>
        <div className="space-y-1">
          <span className="text-xs text-muted-foreground">Search payee</span>
          <Input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="e.g. safeway" className="w-48" />
        </div>
      </div>

      <SectionCard title="Results" subtitle={`${txns.data?.length ?? 0} transactions`}>
        {txns.isLoading ? (
          <Skeleton className="h-60" />
        ) : txns.error ? (
          <Alert variant="warning">Could not load transactions.</Alert>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Date</TableHead>
                <TableHead>Account</TableHead>
                <TableHead>Merchant / payee</TableHead>
                <TableHead>Description</TableHead>
                <TableHead>Category</TableHead>
                <TableHead className="text-right">Amount</TableHead>
                <TableHead></TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {(txns.data ?? [])
                .filter((t) => !search || (t.payee ?? "").toLowerCase().includes(search.toLowerCase()))
                .map((t) => (
                  <TableRow key={t.id}>
                    <TableCell className="whitespace-nowrap">{fmtDate(t.posted_date)}</TableCell>
                    <TableCell>{accounts.data?.find((a) => a.id === t.account_id)?.name ?? "—"}</TableCell>
                    <TableCell>
                      {t.merchant_name ?? t.payee ?? "—"}
                      {t.is_transfer && <Badge variant="secondary" className="ml-1">transfer</Badge>}
                    </TableCell>
                    <TableCell className="max-w-[280px] truncate text-muted-foreground">{t.original_description ?? "—"}</TableCell>
                    <TableCell>
                      <span className="flex items-center gap-1">
                        {t.category_name ?? <span className="text-muted-foreground italic">uncategorized</span>}
                        {t.category_source === "user" && <Badge variant="outline">edited</Badge>}
                      </span>
                    </TableCell>
                    <TableCell className={`text-right tabular-nums ${t.amount > 0 ? "text-positive" : "text-negative"}`}>
                      {fmtMoney(t.amount)}
                    </TableCell>
                    <TableCell>
                      <Button variant="ghost" size="sm" onClick={() => { setEditing(t); setCategoryId(t.category_id ?? "all"); }}>
                        Edit
                      </Button>
                    </TableCell>
                  </TableRow>
                ))}
            </TableBody>
          </Table>
        )}
      </SectionCard>

      {editing && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4" onClick={() => setEditing(null)}>
          <div className="w-full max-w-md rounded-lg border bg-background p-6" onClick={(e) => e.stopPropagation()}>
            <h2 className="text-lg font-semibold">Edit transaction</h2>
            <p className="mt-1 text-sm text-muted-foreground">
              {editing.payee ?? editing.original_description} · {fmtMoney(editing.amount)}
            </p>
            <div className="mt-4 space-y-3">
              <div className="space-y-1">
                <span className="text-xs text-muted-foreground">Category</span>
                <Select value={categoryId} onValueChange={setCategoryId}>
                  <SelectTrigger><SelectValue /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">Uncategorized</SelectItem>
                    {expenseCategories.map((c) => (
                      <SelectItem key={c.id} value={c.id}>{c.name}</SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            </div>
            <div className="mt-4 flex justify-end gap-2">
              <Button variant="outline" onClick={() => setEditing(null)}>Cancel</Button>
              <Button onClick={() => void saveCategory()}>Save</Button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
