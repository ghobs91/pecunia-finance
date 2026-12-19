import type { RefObject } from "react";
import { CalendarDays, Columns3, Keyboard, Search, SlidersHorizontal, Table2, X } from "lucide-react";
import { fmtMoney } from "@/lib/format";
import { modKey } from "@/lib/hotkeys";
import { isFiltered, PRESET_CHIPS, type TxnFilters, type TxnView } from "@/lib/txn-filters";
import type { SavedPreset } from "@/lib/txn-presets";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Menu, MenuItem, MenuLabel, MenuSeparator } from "@/components/ui/menu";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import type { Account, Category } from "@/lib/types";

export const COLUMN_OPTIONS = [
  { key: "account", label: "Account" },
  { key: "payee", label: "Payee" },
  { key: "description", label: "Description" },
  { key: "category", label: "Category" },
] as const;

export type ColumnKey = (typeof COLUMN_OPTIONS)[number]["key"];

export const DEFAULT_COLUMNS: ColumnKey[] = ["account", "payee", "category"];

interface FilterBarProps {
  filters: TxnFilters;
  onChange: (patch: Partial<TxnFilters>) => void;
  onReset: () => void;
  accounts: Account[];
  categories: Category[];
  search: string;
  onSearchChange: (value: string) => void;
  searchRef: RefObject<HTMLInputElement>;
  resultCount: number;
  totalCount: number;
  visibleSum: number;
  columns: Set<ColumnKey>;
  onToggleColumn: (key: ColumnKey) => void;
  presets: SavedPreset[];
  onApplyPreset: (preset: SavedPreset) => void;
  onDeletePreset: (id: string) => void;
  onShowShortcuts: () => void;
}

export function FilterBar({
  filters,
  onChange,
  onReset,
  accounts,
  categories,
  search,
  onSearchChange,
  searchRef,
  resultCount,
  totalCount,
  visibleSum,
  columns,
  onToggleColumn,
  presets,
  onApplyPreset,
  onDeletePreset,
  onShowShortcuts,
}: FilterBarProps) {
  return (
    <section aria-label="Filters" className="space-y-2">
      <div className="flex flex-wrap items-center gap-1.5 sm:gap-2">
        <div className="relative w-full min-w-0 sm:w-auto sm:min-w-48 sm:flex-1">
          <Search className="pointer-events-none absolute start-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
          <Input
            ref={searchRef}
            value={search}
            onChange={(event) => onSearchChange(event.target.value)}
            placeholder="Search payee or description"
            className="h-8 ps-8 pe-16 text-xs"
            aria-label="Search transactions"
          />
          {search ? (
            <button
              type="button"
              onClick={() => onSearchChange("")}
              className="absolute end-2 top-1/2 -translate-y-1/2 rounded p-0.5 text-muted-foreground hover:text-foreground"
              aria-label="Clear search"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          ) : (
            <kbd className="kbd absolute end-2 top-1/2 hidden -translate-y-1/2 sm:inline-flex">/</kbd>
          )}
        </div>

        <Select value={filters.account} onValueChange={(value) => onChange({ account: value })}>
          <SelectTrigger className="h-8 w-auto min-w-0 flex-1 text-xs sm:min-w-32 sm:flex-none" aria-label="Filter by account">
            <SelectValue placeholder="All accounts" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">All accounts</SelectItem>
            {accounts.map((account) => (
              <SelectItem key={account.id} value={account.id}>
                {account.name}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>

        <Select value={filters.category} onValueChange={(value) => onChange({ category: value })}>
          <SelectTrigger className="h-8 w-auto min-w-0 flex-1 text-xs sm:min-w-32 sm:flex-none" aria-label="Filter by category">
            <SelectValue placeholder="All categories" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">All categories</SelectItem>
            {categories.map((category) => (
              <SelectItem key={category.id} value={category.id}>
                {category.name}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>

        <div className="flex w-full items-center gap-1 rounded-md border px-1.5 py-0.5 sm:w-auto">
          <CalendarDays className="h-3.5 w-3.5 text-muted-foreground" aria-hidden />
          <input
            type="date"
            value={filters.start}
            max={filters.end}
            onChange={(event) => onChange({ start: event.target.value })}
            aria-label="Start date"
            className="min-w-0 flex-1 bg-transparent text-xs tabular-nums outline-none sm:w-[7.5rem] sm:flex-none"
          />
          <span className="text-2xs text-muted-foreground">→</span>
          <input
            type="date"
            value={filters.end}
            min={filters.start}
            onChange={(event) => onChange({ end: event.target.value })}
            aria-label="End date"
            className="min-w-0 flex-1 bg-transparent text-xs tabular-nums outline-none sm:w-[7.5rem] sm:flex-none"
          />
        </div>

        <div className="ms-auto flex items-center gap-1">
          <div className="flex rounded-md border p-0.5" role="group" aria-label="View">
            {(
              [
                { value: "table", label: "Table", icon: Table2 },
                { value: "calendar", label: "Calendar", icon: CalendarDays },
              ] as const
            ).map((option) => (
              <button
                key={option.value}
                type="button"
                aria-pressed={filters.view === option.value}
                onClick={() => onChange({ view: option.value as TxnView })}
                className={cn(
                  "flex items-center gap-1 rounded px-2 py-1 text-2xs font-medium transition-colors",
                  filters.view === option.value
                    ? "bg-secondary text-foreground"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                <option.icon className="h-3.5 w-3.5" />
                <span className="hidden sm:inline">{option.label}</span>
              </button>
            ))}
          </div>

          <Menu
            align="end"
            label="More options"
            trigger={({ ref, ...props }) => (
              <Button ref={ref} variant="outline" size="icon" className="h-8 w-8" aria-label="More options" {...props}>
                <SlidersHorizontal className="h-3.5 w-3.5" />
              </Button>
            )}
          >
            {(close) => (
              <>
                <MenuLabel>Columns</MenuLabel>
                {COLUMN_OPTIONS.map((option) => (
                  <MenuItem
                    key={option.key}
                    checked={columns.has(option.key)}
                    onSelect={() => onToggleColumn(option.key)}
                  >
                    {option.label}
                  </MenuItem>
                ))}
                <MenuSeparator />
                <MenuLabel>Shortcuts</MenuLabel>
                <MenuItem
                  onSelect={() => {
                    close();
                    onShowShortcuts();
                  }}
                >
                  <Keyboard className="me-2 h-3.5 w-3.5" /> Keyboard shortcuts
                </MenuItem>
                <MenuItem
                  onSelect={() => {
                    close();
                    onReset();
                  }}
                >
                  <Columns3 className="me-2 h-3.5 w-3.5" /> Reset filters &amp; columns
                </MenuItem>
                {presets.length > 0 && (
                  <>
                    <MenuSeparator />
                    <MenuLabel>Saved views</MenuLabel>
                    {presets.map((preset) => (
                      <div key={preset.id} className="flex items-center">
                        <MenuItem
                          className="flex-1"
                          onSelect={() => {
                            close();
                            onApplyPreset(preset);
                          }}
                        >
                          {preset.name}
                        </MenuItem>
                        <button
                          type="button"
                          className="me-1 rounded p-1 text-muted-foreground hover:text-negative"
                          aria-label={`Delete saved view ${preset.name}`}
                          onClick={() => onDeletePreset(preset.id)}
                        >
                          <X className="h-3 w-3" />
                        </button>
                      </div>
                    ))}
                  </>
                )}
                <MenuSeparator />
                <div className="px-2 py-1 text-2xs text-muted-foreground">
                  {modKey}K search · / focus · j/k move · x select · e edit
                </div>
              </>
            )}
          </Menu>
        </div>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-xs text-muted-foreground sm:text-2xs" aria-live="polite">
          {resultCount === totalCount ? (
            <>
              {resultCount} transactions in range
            </>
          ) : (
            <>
              {resultCount} of {totalCount} transactions
            </>
          )}{" "}
          · <span data-money className="tabular-nums">{fmtMoney(visibleSum)}</span> net
        </p>
      </div>
    </section>
  );
}

export function ChipRow({
  filters,
  onChange,
  filtered,
  presets,
  onSavePreset,
  onApplyPreset,
  onDeletePreset,
}: {
  filters: TxnFilters;
  onChange: (patch: Partial<TxnFilters>) => void;
  filtered: boolean;
  presets: SavedPreset[];
  onSavePreset: () => void;
  onApplyPreset: (preset: SavedPreset) => void;
  onDeletePreset: (id: string) => void;
}) {
  const active = isFiltered(filters);
  return (
    <div className="scrollbar-thin -mx-1 flex items-center gap-1.5 overflow-x-auto px-1 pb-0.5 sm:flex-wrap sm:overflow-visible">
      {PRESET_CHIPS.map((chip) => {
        const on = isChipActive(chip.key, filters);
        return (
          <button
            key={chip.key}
            type="button"
            aria-pressed={on}
            onClick={() => {
              if (on) {
                // Toggling off restores the plain default for that dimension.
                if (chip.key === "uncategorized") onChange({ uncategorized: false });
                else if (chip.key === "transfers") onChange({ includeTransfers: false });
                else if (chip.key === "large") onChange({ min: "" });
              } else {
                const next = chip.apply(filters);
                onChange({
                  uncategorized: next.uncategorized,
                  includeTransfers: next.includeTransfers,
                  min: next.min,
                  start: next.start,
                  end: next.end,
                });
              }
            }}
            className={cn(
              "shrink-0 rounded-full border px-2.5 py-1 text-2xs font-medium transition-colors",
              on
                ? "border-primary/30 bg-primary/10 text-primary"
                : "border-dashed text-muted-foreground hover:border-solid hover:text-foreground",
            )}
          >
            {chip.label}
          </button>
        );
      })}

      {presets.map((preset) => (
        <span
          key={preset.id}
          className="flex items-center gap-1 rounded-full border border-primary/30 bg-primary/10 px-2.5 py-1 text-2xs font-medium text-primary"
        >
          <button type="button" onClick={() => onApplyPreset(preset)}>
            {preset.name}
          </button>
          <button type="button" onClick={() => onDeletePreset(preset.id)} aria-label={`Delete ${preset.name}`}>
            <X className="h-3 w-3" />
          </button>
        </span>
      ))}

      {filtered && (
        <Button variant="ghost" size="sm" className="h-6 px-2 text-2xs" onClick={onSavePreset}>
          Save this view
        </Button>
      )}
      {active && (
        <span className="text-2xs text-muted-foreground">
          Filters are in the URL — copy the address bar to share this view.
        </span>
      )}
    </div>
  );
}

export function isChipActive(key: string, filters: TxnFilters): boolean {
  if (key === "uncategorized") return filters.uncategorized;
  if (key === "transfers") return filters.includeTransfers;
  if (key === "large") return filters.min === "200";
  if (key === "this_month" || key === "last_30") {
    const chip = PRESET_CHIPS.find((preset) => preset.key === key);
    if (!chip) return false;
    const next = chip.apply(filters);
    return next.start === filters.start && next.end === filters.end;
  }
  return false;
}
