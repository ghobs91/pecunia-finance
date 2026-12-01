import type { TxnFilters } from "@/lib/txn-filters";

export interface SavedPreset {
  id: string;
  name: string;
  filters: Pick<TxnFilters, "account" | "category" | "uncategorized" | "includeTransfers" | "min" | "start" | "end">;
}

const KEY = "pecunia.txn.presets";
const MAX = 8;

export function loadPresets(): SavedPreset[] {
  try {
    const raw = localStorage.getItem(KEY);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter((item): item is SavedPreset => {
      const candidate = item as Partial<SavedPreset> | null;
      return !!candidate && typeof candidate.id === "string" && typeof candidate.name === "string" && !!candidate.filters;
    });
  } catch {
    return [];
  }
}

export function savePresets(presets: SavedPreset[]): void {
  try {
    localStorage.setItem(KEY, JSON.stringify(presets.slice(0, MAX)));
  } catch {
    // Private mode / storage disabled: presets are a convenience, never a blocker.
  }
}
