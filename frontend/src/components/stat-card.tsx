import { Link } from "react-router-dom";
import { ArrowUpRight } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { Sparkline, trendPct } from "@/components/sparkline";
import { fmtPct } from "@/lib/format";
import { cn } from "@/lib/utils";

export function StatCard({
  title,
  value,
  sub,
  valueClass,
  loading,
  hint,
  to,
  spark,
  delta,
  deltaLabel,
  size = "default",
  icon,
}: {
  title: string;
  value: React.ReactNode;
  sub?: React.ReactNode;
  valueClass?: string;
  loading?: boolean;
  hint?: string;
  /** Deep link for the whole card (drill-down from an aggregate to its rows). */
  to?: string;
  /** Monthly series rendered as an inline sparkline. */
  spark?: (number | null | undefined)[];
  /** Explicit change to display, e.g. the net-worth change over the period. */
  delta?: number | null;
  deltaLabel?: string;
  size?: "default" | "large";
  icon?: React.ReactNode;
}) {
  const trend = spark && spark.length > 1 ? trendPct(spark) : null;

  const card = (
    <Card
      title={hint}
      className={cn(
        "relative h-full transition-colors",
        to && "group-hover:border-primary/40 group-hover:shadow-soft",
        size === "large" && "bg-gradient-to-br from-primary/[0.045] to-transparent",
      )}
    >
      <CardHeader className="pb-1.5">
        <CardTitle className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
          {icon}
          {title}
          {to && (
            <ArrowUpRight
              className="ms-auto h-3 w-3 opacity-0 transition-opacity group-hover:opacity-60"
              aria-hidden="true"
            />
          )}
        </CardTitle>
      </CardHeader>
      <CardContent>
        <div className="flex items-end justify-between gap-2">
          {loading ? (
            <Skeleton className="h-8 w-28" />
          ) : (
            <div
              data-money
              className={cn(
                "font-semibold tabular-nums tracking-tight",
                size === "large" ? "text-3xl" : "text-2xl",
                valueClass,
              )}
            >
              {value}
            </div>
          )}
          {!loading && spark && spark.length > 1 && (
            <Sparkline values={spark} className="mb-1 shrink-0" width={size === "large" ? 96 : 64} height={size === "large" ? 28 : 20} />
          )}
        </div>
        {delta !== undefined && delta !== null && !loading && (
          <div
            className={cn(
              "mt-1 text-xs tabular-nums",
              delta > 0 ? "text-positive" : delta < 0 ? "text-negative" : "text-muted-foreground",
            )}
          >
            {delta > 0 ? "+" : ""}
            {fmtPct(delta)}
            {deltaLabel && <span className="text-muted-foreground"> {deltaLabel}</span>}
          </div>
        )}
        {trend !== null && delta === undefined && (sub ? null : (
          <div className="mt-1 text-xs text-muted-foreground">trend {fmtPct(trend)}</div>
        ))}
        {sub && <div className="mt-1 text-xs text-muted-foreground">{sub}</div>}
      </CardContent>
    </Card>
  );

  if (!to) return card;
  return (
    <Link
      to={to}
      className="group block h-full rounded-xl focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2"
    >
      {card}
    </Link>
  );
}

export function SectionCard({
  title,
  subtitle,
  children,
  className,
  action,
  id,
}: {
  title: string;
  subtitle?: string;
  children: React.ReactNode;
  className?: string;
  action?: React.ReactNode;
  id?: string;
}) {
  return (
    <Card className={className} id={id}>
      <CardHeader className="flex-row items-start justify-between space-y-0 pb-3">
        <div>
          <CardTitle className="text-base">{title}</CardTitle>
          {subtitle && <p className="mt-1 text-xs text-muted-foreground">{subtitle}</p>}
        </div>
        {action}
      </CardHeader>
      <CardContent>{children}</CardContent>
    </Card>
  );
}
