import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { api } from "@/lib/api";
import { fmtMoney } from "@/lib/format";
import { SectionCard } from "@/components/stat-card";
import { CaveatList } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import type { AlertItem, AlertsResponse } from "@/lib/types";

const SEVERITY_STYLE: Record<AlertItem["severity"], { badge: "negative" | "warning" | "secondary"; label: string }> = {
  high: { badge: "negative", label: "high" },
  medium: { badge: "warning", label: "medium" },
  low: { badge: "secondary", label: "low" },
};

export function AlertsCard() {
  const { data, isLoading } = useQuery({
    queryKey: ["alerts"],
    queryFn: () => api.get<AlertsResponse>("/alerts"),
  });

  const alerts = data?.metrics.alerts ?? [];
  const counts = data?.metrics.counts;

  return (
    <SectionCard
      title="Needs attention"
      subtitle="Threshold rule checks over the same numbers the pages below use — not advice."
      action={
        counts && alerts.length > 0 ? (
          <div className="flex items-center gap-1">
            {counts.high > 0 && <Badge variant="negative">{counts.high} high</Badge>}
            {counts.medium > 0 && <Badge variant="warning">{counts.medium} medium</Badge>}
            {counts.low > 0 && <Badge variant="secondary">{counts.low} low</Badge>}
          </div>
        ) : null
      }
    >
      {isLoading ? (
        <Skeleton className="h-16 w-full" />
      ) : alerts.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          Nothing crossed a threshold: budgets are within limits, cash stays positive through month end, and the
          data is fresh.
        </p>
      ) : (
        <ul className="space-y-2">
          {alerts.map((alert) => {
            const style = SEVERITY_STYLE[alert.severity];
            return (
              <li key={alert.key} className="flex items-start justify-between gap-3 border-b border-border pb-2 last:border-0 last:pb-0">
                <div className="min-w-0">
                  <div className="flex items-center gap-2">
                    <Badge variant={style.badge}>{style.label}</Badge>
                    <span className="truncate text-sm font-medium">{alert.title}</span>
                    {alert.amount !== null && (
                      <span className="shrink-0 text-sm tabular-nums text-muted-foreground">{fmtMoney(alert.amount)}</span>
                    )}
                  </div>
                  <p className="mt-0.5 text-xs text-muted-foreground">{alert.detail}</p>
                </div>
                <Link to={alert.route} className="shrink-0 text-xs underline underline-offset-2 hover:text-foreground">
                  Open
                </Link>
              </li>
            );
          })}
        </ul>
      )}
      {data && data.caveats.length > 0 && (
        <div className="mt-3">
          <CaveatList caveats={data.caveats} collapsible />
        </div>
      )}
    </SectionCard>
  );
}
