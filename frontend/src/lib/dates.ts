/** Date-range presets shared by dashboards and the LLM gateway. */

export type DateRange = { start: string; end: string };

export const PRESETS = [
  { key: "this_month", label: "This month" },
  { key: "last_month", label: "Last month" },
  { key: "last_3_months", label: "Last 3 months" },
  { key: "ytd", label: "Year to date" },
  { key: "last_12_months", label: "Last 12 months" },
] as const;

export type PresetKey = (typeof PRESETS)[number]["key"] | "custom";

function lastDay(year: number, month: number): number {
  return new Date(year, month, 0).getDate();
}

export function resolvePreset(key: string, today: Date = new Date()): DateRange {
  const iso = (d: Date) => {
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, "0");
    const day = String(d.getDate()).padStart(2, "0");
    return `${y}-${m}-${day}`;
  };
  switch (key) {
    case "this_month":
      return { start: iso(new Date(today.getFullYear(), today.getMonth(), 1)), end: iso(today) };
    case "last_month": {
      const start = new Date(today.getFullYear(), today.getMonth() - 1, 1);
      const end = new Date(today.getFullYear(), today.getMonth() - 1, lastDay(today.getFullYear(), today.getMonth()));
      return { start: iso(start), end: iso(end) };
    }
    case "last_3_months": {
      const start = new Date(today.getFullYear(), today.getMonth() - 2, 1);
      return { start: iso(start), end: iso(today) };
    }
    case "ytd":
      return { start: iso(new Date(today.getFullYear(), 0, 1)), end: iso(today) };
    case "last_12_months": {
      const start = new Date(today.getFullYear(), today.getMonth() - 11, 1);
      return { start: iso(start), end: iso(today) };
    }
    default:
      return { start: iso(new Date(today.getFullYear(), today.getMonth() - 2, 1)), end: iso(today) };
  }
}

export function isCompleteMonth(range: DateRange): boolean {
  const start = new Date(`${range.start}T00:00:00`);
  const end = new Date(`${range.end}T00:00:00`);
  return start.getDate() === 1 && end.getDate() === lastDay(end.getFullYear(), end.getMonth() + 1);
}

export function toQuery(range: DateRange): string {
  return `start=${range.start}&end=${range.end}`;
}
