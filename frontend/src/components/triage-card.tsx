import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { ArrowRight, Inbox } from "lucide-react";
import { api } from "@/lib/api";
import { SectionCard } from "@/components/stat-card";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { fmtMoney } from "@/lib/format";
import type { TriageInbox } from "@/lib/types";

/** Compact overview surface: counts per section and the top decisions, one click into the inbox. */
export function TriageCard() {
  const { data, isLoading } = useQuery({
    queryKey: ["triage"],
    queryFn: () => api.get<TriageInbox>("/triage/inbox"),
  });

  const sections = (data?.sections ?? []).filter((section) => section.count > 0);
  const topItems = sections.flatMap((section) => section.items).slice(0, 3);

  return (
    <SectionCard
      title="Triage inbox"
      action={
        <Link
          to="/triage"
          className="inline-flex items-center gap-1 text-xs underline underline-offset-2 hover:text-foreground"
        >
          Open inbox
          <ArrowRight className="h-3 w-3" aria-hidden />
        </Link>
      }
    >
      {isLoading ? (
        <Skeleton className="h-16 w-full" />
      ) : !data || sections.length === 0 ? (
        <p className="flex items-center gap-2 text-sm text-muted-foreground">
          <Inbox className="h-4 w-4" aria-hidden />
          Nothing needs your attention right now.
        </p>
      ) : (
        <div className="space-y-2">
          <div className="flex flex-wrap gap-1.5">
            {sections.map((section) => (
              <Badge key={section.id} variant={section.id === "budgets" ? "warning" : "secondary"}>
                {section.label}: {section.count}
              </Badge>
            ))}
          </div>
          <ul className="space-y-1.5">
            {topItems.map((item) => (
              <li key={item.key} className="flex items-start justify-between gap-2 text-sm">
                <div className="min-w-0">
                  <p className="truncate font-medium">{item.title}</p>
                  <p className="truncate text-xs text-muted-foreground">{item.detail}</p>
                </div>
                {item.amount !== null && (
                  <span className="shrink-0 text-xs tabular-nums text-muted-foreground">
                    {fmtMoney(item.amount)}
                  </span>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
    </SectionCard>
  );
}
