import { useMemo } from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { fmtMoney } from "@/lib/format";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import type { Transaction } from "@/lib/types";

const WEEKDAYS = [
  { short: "S", long: "Sun" },
  { short: "M", long: "Mon" },
  { short: "T", long: "Tue" },
  { short: "W", long: "Wed" },
  { short: "T", long: "Thu" },
  { short: "F", long: "Fri" },
  { short: "S", long: "Sat" },
];

const monthLabel = (month: string) => {
  const [year, mon] = month.split("-").map(Number);
  return new Date(year, mon - 1, 1).toLocaleDateString(undefined, { month: "long", year: "numeric" });
};

const shiftMonth = (month: string, delta: number) => {
  const [year, mon] = month.split("-").map(Number);
  const next = new Date(year, mon - 1 + delta, 1);
  return `${next.getFullYear()}-${String(next.getMonth() + 1).padStart(2, "0")}`;
};

interface DayBucket {
  date: string;
  day: number;
  spend: number;
  income: number;
  count: number;
}

/**
 * Month grid of the loaded rows.
 *
 * It is a view over the transactions the current filter returned — not an extra
 * request — so the numbers can never disagree with the table beside it. Clicking
 * a day narrows the range to that day, which is the fastest path to "what
 * happened on the 14th?".
 */
export function TransactionCalendar({
  rows,
  month,
  onMonthChange,
  onDayOpen,
}: {
  rows: Transaction[];
  month: string;
  onMonthChange: (month: string) => void;
  onDayOpen: (date: string) => void;
}) {
  const buckets = useMemo(() => {
    const map = new Map<string, DayBucket>();
    for (const row of rows) {
      const date = row.posted_date.slice(0, 10);
      if (!date.startsWith(month)) continue;
      const bucket = map.get(date) ?? { date, day: Number(date.slice(8, 10)), spend: 0, income: 0, count: 0 };
      if (row.amount < 0) bucket.spend += Math.abs(row.amount);
      else bucket.income += row.amount;
      bucket.count += 1;
      map.set(date, bucket);
    }
    return map;
  }, [rows, month]);

  const [year, mon] = month.split("-").map(Number);
  const firstWeekday = new Date(year, mon - 1, 1).getDay();
  const daysInMonth = new Date(year, mon, 0).getDate();
  const maxSpend = Math.max(1, ...Array.from(buckets.values(), (bucket) => bucket.spend));
  const cells: (DayBucket | null)[] = [
    ...Array.from({ length: firstWeekday }, () => null),
    ...Array.from({ length: daysInMonth }, (_, index) => {
      const day = index + 1;
      const date = `${month}-${String(day).padStart(2, "0")}`;
      return buckets.get(date) ?? { date, day, spend: 0, income: 0, count: 0 };
    }),
  ];
  while (cells.length % 7 !== 0) cells.push(null);

  const monthSpend = Array.from(buckets.values()).reduce((sum, bucket) => sum + bucket.spend, 0);
  const monthCount = Array.from(buckets.values()).reduce((sum, bucket) => sum + bucket.count, 0);

  return (
    <section aria-labelledby="calendar-heading" className="rounded-xl border bg-card p-3 shadow-soft sm:p-4">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 id="calendar-heading" className="text-sm font-semibold">
            {monthLabel(month)}
          </h2>
          <p className="text-xs text-muted-foreground">
            <span data-money>{fmtMoney(monthSpend, 0)}</span> spent · {monthCount} transactions in view
          </p>
        </div>
        <div className="flex items-center gap-1">
          <Button variant="ghost" size="icon" aria-label="Previous month" onClick={() => onMonthChange(shiftMonth(month, -1))}>
            <ChevronLeft className="h-4 w-4" />
          </Button>
          <Button variant="ghost" size="sm" onClick={() => onMonthChange(new Date().toISOString().slice(0, 7))}>
            This month
          </Button>
          <Button variant="ghost" size="icon" aria-label="Next month" onClick={() => onMonthChange(shiftMonth(month, 1))}>
            <ChevronRight className="h-4 w-4" />
          </Button>
        </div>
      </div>

      <div className="grid grid-cols-7 gap-1 text-center text-2xs font-medium uppercase tracking-wide text-muted-foreground">
        {WEEKDAYS.map((day) => (
          <div key={day.long} className="py-1" aria-label={day.long}>
            <span className="sm:hidden">{day.short}</span>
            <span className="hidden sm:inline">{day.long}</span>
          </div>
        ))}
      </div>

      <div className="grid grid-cols-7 gap-1">
        {cells.map((cell, index) => {
          if (!cell) return <div key={`empty-${index}`} aria-hidden className="min-h-16" />;
          const busy = cell.count > 0;
          const intensity = cell.spend === 0 ? 0 : 0.04 + (cell.spend / maxSpend) * 0.1;
          return (
            <button
              key={cell.date}
              type="button"
              disabled={!busy}
              onClick={() => onDayOpen(cell.date)}
              aria-label={
                !busy
                  ? `${cell.date}, no transactions`
                  : `${cell.date}, ${cell.count} transactions, ${fmtMoney(cell.spend)} spent`
              }
              style={cell.spend > 0 ? { backgroundColor: `hsl(var(--primary) / ${intensity})` } : undefined}
              className={cn(
                "flex min-h-16 flex-col justify-between rounded-md border p-1.5 text-start transition-colors sm:min-h-20",
                busy
                  ? "border-border/80 hover:border-primary/50 focus-visible:border-primary"
                  : "border-border/40 text-muted-foreground/60",
              )}
            >
              <span className="flex w-full items-center justify-between text-2xs tabular-nums">
                {cell.day}
                {busy && <span className="text-2xs font-medium text-muted-foreground">{cell.count}</span>}
              </span>
              {cell.spend > 0 && (
                <span className="text-2xs tabular-nums text-foreground" data-money>
                  {fmtMoney(cell.spend, 0)}
                </span>
              )}
              {cell.income > 0 && (
                <span className="text-2xs tabular-nums text-positive" data-money>
                  +{fmtMoney(cell.income, 0)}
                </span>
              )}
              {!busy && <span className="text-2xs text-transparent">·</span>}
            </button>
          );
        })}
      </div>

      <p className="mt-2 text-2xs text-muted-foreground">
        Darker days spent more. The small number is the day&rsquo;s transaction count — click a day to filter the table to it.
      </p>
    </section>
  );
}
