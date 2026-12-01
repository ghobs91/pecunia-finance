/**
 * Transactions filter model.
 *
 * Filters live in the URL so a link from the command palette, an account in the
 * sidebar, or an alert can land on a pre-filtered ledger. Parsing and
 * serialising live here (not in the page) so the behaviour is unit-tested.
 */

export type TxnView = "table" | "calendar";

export interface TxnFilters {
  account: string;
  category: string;
  uncategorized: boolean;
  includeTransfers: boolean;
  start: string;
  end: string;
  /** Minimum absolute amount, as typed. Empty means no floor. */
  min: string;
  /** Free-text payee search. Kept out of the URL on purpose: typing should not
   * write a history entry per keystroke, but a ?q= link still seeds it. */
  q: string;
  view: TxnView;
}

const isoDay = (date: Date) => date.toISOString().slice(0, 10);

export function defaultRange(today: Date = new Date()): { start: string; end: string } {
  const start = new Date(today);
  start.setFullYear(start.getFullYear() - 1);
  return { start: isoDay(start), end: isoDay(today) };
}

export function parseTxnFilters(params: URLSearchParams, today: Date = new Date()): TxnFilters {
  const fallback = defaultRange(today);
  const view = params.get("view");
  return {
    account: params.get("account_id") ?? "all",
    category: params.get("category_id") ?? "all",
    uncategorized: params.get("uncategorized") === "true",
    includeTransfers: params.get("include_transfers") === "true",
    start: params.get("start") ?? fallback.start,
    end: params.get("end") ?? fallback.end,
    min: params.get("min") ?? "",
    q: params.get("q") ?? "",
    view: view === "calendar" ? "calendar" : "table",
  };
}

export function serializeTxnFilters(filters: TxnFilters): URLSearchParams {
  const params = new URLSearchParams();
  if (filters.account !== "all") params.set("account_id", filters.account);
  if (filters.category !== "all") params.set("category_id", filters.category);
  if (filters.uncategorized) params.set("uncategorized", "true");
  if (filters.includeTransfers) params.set("include_transfers", "true");
  if (filters.min) params.set("min", filters.min);
  if (filters.view !== "table") params.set("view", filters.view);
  params.set("start", filters.start);
  params.set("end", filters.end);
  return params;
}

/** Query string sent to GET /transactions (server-side filters only). */
export function toApiQuery(filters: TxnFilters, limit = 300): string {
  const params = new URLSearchParams();
  if (filters.account !== "all") params.set("account_id", filters.account);
  if (filters.category !== "all") params.set("category_id", filters.category);
  if (filters.uncategorized) params.set("uncategorized_only", "true");
  if (filters.includeTransfers) params.set("include_transfers", "true");
  params.set("start_date", filters.start);
  params.set("end_date", filters.end);
  params.set("limit", String(limit));
  return params.toString();
}

export interface PresetChip {
  key: string;
  label: string;
  apply: (filters: TxnFilters, today?: Date) => TxnFilters;
}

const monthBounds = (today: Date) => {
  const start = new Date(today.getFullYear(), today.getMonth(), 1);
  const end = new Date(today.getFullYear(), today.getMonth() + 1, 0);
  return { start: isoDay(start), end: isoDay(end) };
};

export const PRESET_CHIPS: PresetChip[] = [
  {
    key: "uncategorized",
    label: "Uncategorized",
    apply: (filters) => ({ ...filters, uncategorized: true, category: "all" }),
  },
  {
    key: "this_month",
    label: "This month",
    apply: (filters, today = new Date()) => ({ ...filters, ...monthBounds(today) }),
  },
  {
    key: "last_30",
    label: "Last 30 days",
    apply: (filters, today = new Date()) => {
      const start = new Date(today);
      start.setDate(start.getDate() - 30);
      return { ...filters, start: isoDay(start), end: isoDay(today) };
    },
  },
  {
    key: "large",
    label: "≥ $200",
    apply: (filters) => ({ ...filters, min: "200" }),
  },
  {
    key: "transfers",
    label: "Include transfers",
    apply: (filters) => ({ ...filters, includeTransfers: true }),
  },
];

/** Which chips are currently in effect, for the active-state styling. */
export function activeChipKeys(filters: TxnFilters, today: Date = new Date()): Set<string> {
  const active = new Set<string>();
  if (filters.uncategorized) active.add("uncategorized");
  if (filters.includeTransfers) active.add("transfers");
  if (filters.min === "200") active.add("large");
  const bounds = monthBounds(today);
  if (filters.start === bounds.start && filters.end === bounds.end) active.add("this_month");
  const last30 = new Date(today);
  last30.setDate(last30.getDate() - 30);
  if (filters.start === isoDay(last30) && filters.end === isoDay(today)) active.add("last_30");
  return active;
}

/** A filter set is "savable" when it differs from the plain default view. */
export function isFiltered(filters: TxnFilters, today: Date = new Date()): boolean {
  const fallback = defaultRange(today);
  return (
    filters.uncategorized ||
    filters.includeTransfers ||
    !!filters.min ||
    !!filters.q ||
    filters.account !== "all" ||
    filters.category !== "all" ||
    filters.start !== fallback.start ||
    filters.end !== fallback.end
  );
}
