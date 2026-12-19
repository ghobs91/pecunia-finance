import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate, useSearchParams } from "react-router-dom";
import { toast } from "sonner";
import { ArrowUpRight, Keyboard, MessageCircle, Receipt } from "lucide-react";
import { askAbout } from "@/lib/ask";
import { api } from "@/lib/api";
import { fmtDate, fmtMoney } from "@/lib/format";
import { useHotkey, isMac } from "@/lib/hotkeys";
import { useAccounts, useCategories } from "@/lib/queries";
import {
  defaultRange,
  parseTxnFilters,
  serializeTxnFilters,
  toApiQuery,
  type TxnFilters,
} from "@/lib/txn-filters";
import { loadPresets, savePresets, type SavedPreset } from "@/lib/txn-presets";
import { cn } from "@/lib/utils";
import { PageHeader } from "@/components/page-header";
import { EmptyState } from "@/components/empty-state";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import {
  ChipRow,
  COLUMN_OPTIONS,
  DEFAULT_COLUMNS,
  FilterBar,
  type ColumnKey,
} from "@/components/transactions/filter-bar";
import { EditTransactionDialog } from "@/components/transactions/edit-dialog";
import { TransactionCalendar } from "@/components/transactions/calendar-view";
import { ShortcutsDialog } from "@/components/transactions/shortcuts-dialog";
import type { Transaction } from "@/lib/types";

const UNCATEGORIZED = "__none__";
const COLUMN_KEY = "pecunia.txn.columns";

const loadColumns = (): Set<ColumnKey> => {
  try {
    const raw = localStorage.getItem(COLUMN_KEY);
    if (!raw) return new Set(DEFAULT_COLUMNS);
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return new Set(DEFAULT_COLUMNS);
    const valid = parsed.filter((item): item is ColumnKey =>
      COLUMN_OPTIONS.some((option) => option.key === item),
    );
    return new Set(valid.length > 0 ? valid : DEFAULT_COLUMNS);
  } catch {
    return new Set(DEFAULT_COLUMNS);
  }
};

export default function TransactionsPage() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const filters = useMemo(() => parseTxnFilters(params), [params]);

  const [search, setSearch] = useState(() => params.get("q") ?? "");
  const [columns, setColumns] = useState<Set<ColumnKey>>(loadColumns);
  const [presets, setPresets] = useState<SavedPreset[]>(loadPresets);
  const [editing, setEditing] = useState<Transaction | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [bulkCategory, setBulkCategory] = useState<string>("");
  const [cursor, setCursor] = useState(0);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const searchRef = useRef<HTMLInputElement>(null);
  const seededQuery = useRef(false);

  const accountsQuery = useAccounts();
  const categoriesQuery = useCategories();
  const accounts = accountsQuery.data ?? [];
  const categories = categoriesQuery.data ?? [];

  /** A ?q= link (command palette, bookmark) seeds the box once, then leaves the URL. */
  useEffect(() => {
    const incoming = params.get("q");
    if (!incoming || seededQuery.current) return;
    seededQuery.current = true;
    setSearch(incoming);
    const next = new URLSearchParams(params);
    next.delete("q");
    setParams(next, { replace: true });
  }, [params, setParams]);

  const apiQuery = toApiQuery(filters);
  const txns = useQuery({
    queryKey: ["transactions", apiQuery],
    queryFn: () => api.get<Transaction[]>(`/transactions?${apiQuery}`),
  });

  const update = (patch: Partial<TxnFilters>) => {
    const next = { ...filters, ...patch };
    setParams(serializeTxnFilters(next), { replace: true });
    setSelected(new Set());
    setCursor(0);
  };

  const resetFilters = () => {
    setSearch("");
    setColumns(new Set(DEFAULT_COLUMNS));
    localStorage.removeItem(COLUMN_KEY);
    setParams(serializeTxnFilters({ ...filters, account: "all", category: "all", uncategorized: false, includeTransfers: false, min: "", start: defaultRange().start, end: defaultRange().end }), {
      replace: true,
    });
  };

  const toggleColumn = (key: ColumnKey) => {
    setColumns((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      localStorage.setItem(COLUMN_KEY, JSON.stringify([...next]));
      return next;
    });
  };

  // Server filters plus the two things the API cannot express: free-text search
  // across payee/merchant/description, and a minimum absolute amount.
  const rows = useMemo(() => {
    const needle = search.trim().toLowerCase();
    const floor = Number.parseFloat(filters.min) || 0;
    return (txns.data ?? []).filter((row) => {
      if (floor && Math.abs(row.amount) < floor) return false;
      if (!needle) return true;
      const haystack = [row.payee, row.merchant_name, row.original_description, row.category_name]
        .filter(Boolean)
        .join(" ")
        .toLowerCase();
      return haystack.includes(needle);
    });
  }, [txns.data, search, filters.min]);

  useEffect(() => {
    setCursor((prev) => Math.min(prev, Math.max(0, rows.length - 1)));
  }, [rows.length]);

  const selectedRows = rows.filter((row) => selected.has(row.id));
  const visibleSum = rows.reduce((sum, row) => sum + row.amount, 0);
  const accountName = (id: string) => accounts.find((account) => account.id === id)?.name ?? "—";
  const allVisibleSelected = rows.length > 0 && rows.every((row) => selected.has(row.id));
  const expenseCategories = categories.filter((c) => c.kind === "expense" || c.kind === "uncategorized");
  const month = params.get("month") ?? filters.end.slice(0, 7);

  const invalidate = (...keys: string[]) => keys.forEach((key) => void queryClient.invalidateQueries({ queryKey: [key] }));

  const toggle = (id: string) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const applyBulk = async () => {
    if (selectedRows.length === 0 || !bulkCategory) return;
    const category = bulkCategory === UNCATEGORIZED ? null : bulkCategory;
    const label = category ? (categories.find((c) => c.id === category)?.name ?? "category") : "Uncategorized";
    try {
      const result = await api.patch<{ updated: number }>("/transactions/bulk-category", {
        transaction_ids: selectedRows.map((row) => row.id),
        category_id: category,
      });
      toast.success(`Updated ${result.updated} transaction${result.updated === 1 ? "" : "s"}`, {
        description: category ? `Categorized as ${label}` : "Category cleared",
      });
      setSelected(new Set());
      setBulkCategory("");
      invalidate("transactions", "spending", "overview", "networth");
    } catch (err) {
      toast.error("Could not update", { description: err instanceof Error ? err.message : String(err) });
    }
  };

  const savePreset = () => {
    const parts = [
      filters.account !== "all" ? accountName(filters.account) : null,
      filters.category !== "all" ? (categories.find((c) => c.id === filters.category)?.name ?? null) : null,
      filters.uncategorized ? "Uncategorized" : null,
      filters.min ? `≥${fmtMoney(Number(filters.min), 0)}` : null,
      search.trim() ? `“${search.trim()}”` : null,
    ].filter(Boolean);
    const name = parts.join(" · ") || "Filtered view";
    const preset: SavedPreset = {
      id: `${Date.now()}`,
      name,
      filters: {
        account: filters.account,
        category: filters.category,
        uncategorized: filters.uncategorized,
        includeTransfers: filters.includeTransfers,
        min: filters.min,
        start: filters.start,
        end: filters.end,
      },
    };
    const next = [preset, ...presets];
    setPresets(next);
    savePresets(next);
    toast.success("View saved", { description: name });
  };

  const deletePreset = (id: string) => {
    const next = presets.filter((preset) => preset.id !== id);
    setPresets(next);
    savePresets(next);
  };

  const applyPreset = (preset: SavedPreset) => update(preset.filters);

  // Keyboard: works on the ledger only, and never steals keys from form fields.
  const cursorRow = rows[cursor];
  const editingIndex = editing ? rows.findIndex((row) => row.id === editing.id) : -1;
  // preventDefault matters: without it the keystroke that focuses the box is
  // also typed into it, so "/" would seed the search with a slash.
  useHotkey({ key: "/" }, (event) => {
    event.preventDefault();
    searchRef.current?.focus();
  });
  useHotkey({ key: "j" }, () => setCursor((prev) => Math.min(prev + 1, rows.length - 1)));
  useHotkey({ key: "k" }, () => setCursor((prev) => Math.max(prev - 1, 0)));
  useHotkey({ key: "x" }, () => {
    if (cursorRow) toggle(cursorRow.id);
  });
  useHotkey({ key: "e" }, () => {
    if (cursorRow) setEditing(cursorRow);
  });
  useHotkey({ key: "?", shift: true }, () => setShortcutsOpen(true));
  useHotkey({ key: "Escape" }, () => {
    if (shortcutsOpen) return;
    setSelected(new Set());
  });

  const showColumn = (key: ColumnKey) => columns.has(key);

  return (
    <>
      <PageHeader
        section="Activity"
        title="Transactions"
        description={`${rows.length} rows · ${accountName(filters.account) === "—" ? "all accounts" : accountName(filters.account)} · ${fmtDate(filters.start)} → ${fmtDate(filters.end)}`}
        actions={
          // A phone has no hardware keyboard; this row was pure clutter there.
          <Button
            variant="outline"
            size="sm"
            className="hidden sm:inline-flex"
            onClick={() => setShortcutsOpen(true)}
            aria-label="Keyboard shortcuts"
          >
            <Keyboard className="me-1.5 h-3.5 w-3.5" />
            Shortcuts
          </Button>
        }
      />

      <FilterBar
        filters={filters}
        onChange={update}
        onReset={resetFilters}
        accounts={accounts}
        categories={categories}
        search={search}
        onSearchChange={setSearch}
        searchRef={searchRef}
        resultCount={rows.length}
        totalCount={txns.data?.length ?? rows.length}
        visibleSum={visibleSum}
        columns={columns}
        onToggleColumn={toggleColumn}
        presets={presets}
        onApplyPreset={applyPreset}
        onDeletePreset={deletePreset}
        onShowShortcuts={() => setShortcutsOpen(true)}
      />

      <ChipRow
        filters={filters}
        onChange={update}
        filtered={!!search.trim()}
        presets={presets}
        onSavePreset={savePreset}
        onApplyPreset={applyPreset}
        onDeletePreset={deletePreset}
      />

      {selectedRows.length > 0 && (
        <div className="sticky bottom-20 z-20 flex flex-wrap items-center gap-2 rounded-lg border bg-card/95 p-2.5 shadow-soft backdrop-blur md:bottom-4">
          <span className="text-xs font-medium">{selectedRows.length} selected</span>
          <span className="text-2xs text-muted-foreground" data-money>
            {fmtMoney(selectedRows.reduce((sum, row) => sum + row.amount, 0))}
          </span>
          <Select value={bulkCategory || undefined} onValueChange={setBulkCategory}>
            <SelectTrigger className="h-8 w-48 text-xs">
              <SelectValue placeholder="Choose a category" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={UNCATEGORIZED}>Clear category</SelectItem>
              {expenseCategories.map((category) => (
                <SelectItem key={category.id} value={category.id}>
                  {category.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Button size="sm" disabled={!bulkCategory} onClick={() => void applyBulk()}>
            Apply to {selectedRows.length}
          </Button>
          <Button variant="ghost" size="sm" onClick={() => setSelected(new Set())}>
            Clear
          </Button>
          <span className="ms-auto hidden text-2xs text-muted-foreground sm:inline">
            {isMac ? "⌘" : "Ctrl"}+↵ edits one row · x toggles
          </span>
        </div>
      )}

      {txns.isLoading ? (
        <Skeleton className="h-72" />
      ) : txns.error ? (
        <EmptyState
          icon={Receipt}
          title="Could not load transactions"
          description="The API did not answer. Retry, or check the backend logs if this persists."
          action={{ label: "Retry", onClick: () => void txns.refetch() }}
        />
      ) : rows.length === 0 ? (
        <EmptyState
          icon={Receipt}
          title="No transactions match these filters"
          description={
            filters.uncategorized
              ? "Nothing is left uncategorized in this range — the queue is empty."
              : "Widen the date range, clear a filter, or import a statement to fill the ledger."
          }
          action={{ label: "Clear filters", onClick: resetFilters }}
        />
      ) : filters.view === "calendar" ? (
        <TransactionCalendar
          rows={rows}
          month={month}
          onMonthChange={(next) => {
            const nextParams = new URLSearchParams(params);
            nextParams.set("month", next);
            setParams(nextParams, { replace: true });
          }}
          onDayOpen={(date) => update({ start: date, end: date, view: "table" })}
        />
      ) : (
        <>
          {/* Mobile: one scannable card per row — the table's 6 columns cannot survive 375px. */}
          <ul className="space-y-1.5 md:hidden">
            {rows.map((row, index) => (
              <li key={row.id}>
                <button
                  type="button"
                  onClick={() => setEditing(row)}
                  onFocus={() => setCursor(index)}
                  className={cn(
                    "flex w-full items-start gap-2 rounded-lg border bg-card p-2.5 text-start transition-colors",
                    cursor === index && "border-primary/40 ring-1 ring-primary/20",
                  )}
                >
                  <input
                    type="checkbox"
                    checked={selected.has(row.id)}
                    onChange={() => toggle(row.id)}
                    onClick={(event) => event.stopPropagation()}
                    aria-label={`Select ${row.payee ?? row.original_description ?? "transaction"}`}
                    className="mt-1"
                  />
                  <span className="min-w-0 flex-1">
                    <span className="flex items-baseline justify-between gap-2">
                      <span className="truncate text-xs font-medium">
                        {row.merchant_name ?? row.payee ?? row.original_description ?? "—"}
                      </span>
                      <span
                        className={cn("shrink-0 text-xs tabular-nums", row.amount > 0 ? "text-positive" : "text-foreground")}
                        data-money
                      >
                        {fmtMoney(row.amount)}
                      </span>
                    </span>
                    <span className="mt-0.5 flex items-center gap-1.5 text-2xs text-muted-foreground">
                      <span className="tabular-nums">{fmtDate(row.posted_date)}</span>
                      <span aria-hidden>·</span>
                      <span className="truncate">{accountName(row.account_id)}</span>
                      <span aria-hidden>·</span>
                      <span className="truncate">{row.category_name ?? "Uncategorized"}</span>
                    </span>
                  </span>
                </button>
              </li>
            ))}
          </ul>

          <div className="hidden rounded-xl border bg-card shadow-soft md:block">
            <Table>
              <TableHeader className="sticky top-14 z-10 bg-card shadow-[inset_0_-1px_0_hsl(var(--border))]">
                <TableRow>
                  <TableHead className="w-8">
                    <input
                      type="checkbox"
                      aria-label="Select all visible transactions"
                      checked={allVisibleSelected}
                      onChange={() => setSelected(allVisibleSelected ? new Set() : new Set(rows.map((row) => row.id)))}
                    />
                  </TableHead>
                  <TableHead className="w-24">Date</TableHead>
                  {showColumn("account") && <TableHead>Account</TableHead>}
                  {showColumn("payee") && <TableHead>Payee</TableHead>}
                  {showColumn("description") && <TableHead>Description</TableHead>}
                  {showColumn("category") && <TableHead>Category</TableHead>}
                  <TableHead className="text-right">Amount</TableHead>
                  <TableHead className="w-16" />
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((row, index) => (
                  <TableRow
                    key={row.id}
                    data-state={cursor === index ? "cursor" : undefined}
                    className={cn(
                      "group cursor-pointer",
                      cursor === index && "bg-accent/60",
                      selected.has(row.id) && "bg-primary/[0.04]",
                    )}
                    onClick={() => setEditing(row)}
                  >
                    <TableCell onClick={(event) => event.stopPropagation()}>
                      <input
                        type="checkbox"
                        aria-label={`Select ${row.payee ?? row.original_description ?? "transaction"}`}
                        checked={selected.has(row.id)}
                        onChange={() => toggle(row.id)}
                      />
                    </TableCell>
                    <TableCell className="whitespace-nowrap text-xs tabular-nums">{fmtDate(row.posted_date)}</TableCell>
                    {showColumn("account") && (
                      <TableCell className="text-xs">{accountName(row.account_id)}</TableCell>
                    )}
                    {showColumn("payee") && (
                      <TableCell className="max-w-56 truncate text-xs font-medium">
                        {row.merchant_name ?? row.payee ?? "—"}
                        {row.is_transfer && (
                          <Badge variant="secondary" className="ms-1">
                            transfer
                          </Badge>
                        )}
                        {row.is_recurring && (
                          <Badge variant="outline" className="ms-1">
                            recurring
                          </Badge>
                        )}
                        {row.refund_of_id && (
                          <Badge variant="secondary" className="ms-1">
                            refund of {row.refund_of_payee ?? "charge"}
                          </Badge>
                        )}
                      </TableCell>
                    )}
                    {showColumn("description") && (
                      <TableCell className="max-w-64 truncate text-xs text-muted-foreground">
                        {row.original_description ?? "—"}
                      </TableCell>
                    )}
                    {showColumn("category") && (
                      <TableCell className="text-xs">
                        {row.split_count > 0 ? (
                          <span className="inline-flex items-center gap-1">
                            <span className="font-medium">Split</span>
                            <Badge variant="outline">{row.split_count} parts</Badge>
                          </span>
                        ) : row.category_name ? (
                          row.category_name
                        ) : (
                          <span className="italic text-muted-foreground">Uncategorized</span>
                        )}
                        {row.category_source === "user" && (
                          <Badge variant="outline" className="ms-1">
                            edited
                          </Badge>
                        )}
                        {row.category_source === "system" && row.split_count === 0 && (
                          <Badge variant="secondary" className="ms-1">
                            auto
                          </Badge>
                        )}
                      </TableCell>
                    )}
                    <TableCell
                      className={cn(
                        "text-right text-xs font-medium tabular-nums",
                        row.amount > 0 ? "text-positive" : "text-foreground",
                      )}
                      data-money
                    >
                      {fmtMoney(row.amount)}
                    </TableCell>
                    <TableCell onClick={(event) => event.stopPropagation()}>
                      <div className="flex justify-end">
                        <Button
                          variant="ghost"
                          size="sm"
                          className="h-7 px-2 text-2xs opacity-0 transition-opacity group-hover:opacity-100 focus-visible:opacity-100 data-[state=cursor]:opacity-100"
                          data-state={cursor === index ? "cursor" : undefined}
                          aria-label={`Ask about ${row.merchant_name ?? row.payee ?? "transaction"}`}
                          onClick={() =>
                            askAbout(navigate, {
                              type: "transaction",
                              id: row.id,
                              title: row.merchant_name ?? row.payee ?? row.original_description ?? "Transaction",
                              prompt: `Explain this transaction: ${fmtMoney(row.amount)} on ${fmtDate(row.posted_date)}${row.category_name ? ` categorized as ${row.category_name}` : " (uncategorized)"}. Is it unusual, and how should I categorize or handle it?`,
                              facts: {
                                posted_date: row.posted_date,
                                amount: row.amount,
                                payee: row.payee,
                                merchant_name: row.merchant_name,
                                description: row.original_description,
                                category_name: row.category_name,
                                is_recurring: row.is_recurring,
                                is_transfer: row.is_transfer,
                                refund_of_id: row.refund_of_id,
                              },
                            })
                          }
                        >
                          <MessageCircle className="h-3 w-3" />
                        </Button>
                        <Button
                          variant="ghost"
                          size="sm"
                          className="h-7 px-2 text-2xs opacity-0 transition-opacity group-hover:opacity-100 focus-visible:opacity-100 data-[state=cursor]:opacity-100"
                          data-state={cursor === index ? "cursor" : undefined}
                          onClick={() => setEditing(row)}
                        >
                          Edit
                          <ArrowUpRight className="ms-0.5 h-3 w-3" />
                        </Button>
                      </div>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>

          <p className="text-2xs text-muted-foreground">
            Showing the first {rows.length} rows of this range ·{" "}
            <a href="/imports" className="underline underline-offset-2 hover:text-foreground">
              import a statement
            </a>{" "}
            to add more
            <span className="hidden sm:inline">
              {" "}
              · press <kbd className="kbd">?</kbd> for shortcuts
            </span>
          </p>
        </>
      )}

      <EditTransactionDialog
        transaction={editing}
        categories={expenseCategories}
        onClose={() => setEditing(null)}
        onSaved={() => {
          setEditing(null);
          invalidate("transactions", "spending", "overview", "networth");
        }}
        onPrevious={() => {
          if (editingIndex > 0) setEditing(rows[editingIndex - 1]);
        }}
        onNext={() => {
          if (editingIndex >= 0 && editingIndex < rows.length - 1) setEditing(rows[editingIndex + 1]);
        }}
        hasPrevious={editingIndex > 0}
        hasNext={editingIndex >= 0 && editingIndex < rows.length - 1}
      />

      <ShortcutsDialog open={shortcutsOpen} onOpenChange={setShortcutsOpen} />
    </>
  );
}
