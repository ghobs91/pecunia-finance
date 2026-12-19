import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { Check, Inbox, Sparkles } from "lucide-react";
import { api } from "@/lib/api";
import { PageHeader } from "@/components/page-header";
import { EmptyState } from "@/components/empty-state";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { fmtDate, fmtMoney } from "@/lib/format";
import type { TriageAction, TriageInbox, TriageItem } from "@/lib/types";

function severityVariant(s: string): "warning" | "secondary" | "outline" {
  if (s === "high") return "warning";
  if (s === "medium") return "secondary";
  return "outline";
}

export default function TriagePage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const inbox = useQuery({
    queryKey: ["triage"],
    queryFn: () => api.get<TriageInbox>("/triage/inbox"),
  });

  const act = useMutation({
    mutationFn: async (action: TriageAction) => {
      if (!action.endpoint) return;
      const method = (action.method ?? "POST").toUpperCase();
      if (method === "PATCH") await api.patch(action.endpoint, action.payload);
      else if (method === "DELETE") await api.del(action.endpoint);
      else await api.post(action.endpoint, action.payload);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["triage"] });
      void queryClient.invalidateQueries({ queryKey: ["transactions"] });
      void queryClient.invalidateQueries({ queryKey: ["budgets"] });
      void queryClient.invalidateQueries({ queryKey: ["overview"] });
      void queryClient.invalidateQueries({ queryKey: ["subscriptions"] });
    },
  });

  const runAction = (action: TriageAction) => {
    if (action.kind === "navigate") {
      if (action.route) navigate(action.route);
      return;
    }
    act.mutate(action);
  };

  if (inbox.isLoading) return <Skeleton className="h-[500px]" />;
  if (inbox.error || !inbox.data) {
    return <Alert variant="warning">Could not load your triage inbox: {String(inbox.error)}</Alert>;
  }
  const data = inbox.data;
  const empty = data.sections.every((s) => s.items.length === 0);

  return (
    <>
      <PageHeader
        section="Household"
        title="Triage inbox"
        description="Decisions that need a human, ranked by impact. Every item has a clear action — nothing here changes data unless you choose it."
      />

      {act.isError && <Alert variant="warning">{(act.error as Error).message}</Alert>}

      {empty ? (
        <EmptyState
          icon={Inbox}
          title="Nothing needs your attention"
          description="Uncategorized charges, refund matches, price increases and budget alerts will show up here after imports."
          action={{ label: "Review transactions", onClick: () => navigate("/transactions") }}
        />
      ) : (
        <div className="space-y-5">
          {data.sections
            .filter((section) => section.items.length > 0)
            .map((section) => (
              <section key={section.id} aria-labelledby={`triage-${section.id}`} className="space-y-2">
                <div className="flex items-baseline justify-between gap-2">
                  <div>
                    <h2 id={`triage-${section.id}`} className="text-sm font-semibold">
                      {section.label} <span className="text-muted-foreground">({section.count})</span>
                    </h2>
                    <p className="text-xs text-muted-foreground">{section.description}</p>
                  </div>
                </div>
                <div className="grid gap-2 lg:grid-cols-2">
                  {section.items.map((item) => (
                    <TriageCard key={item.key} item={item} onAction={runAction} busy={act.isPending} />
                  ))}
                </div>
              </section>
            ))}
        </div>
      )}
    </>
  );
}

function TriageCard({
  item,
  onAction,
  busy,
}: {
  item: TriageItem;
  onAction: (action: TriageAction) => void;
  busy: boolean;
}) {
  return (
    <Card className="flex flex-col gap-3 p-3.5">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-1.5">
            <p className="text-sm font-medium">{item.title}</p>
            <Badge variant={severityVariant(item.severity)}>{item.severity}</Badge>
          </div>
          <p className="mt-0.5 text-xs text-muted-foreground">{item.detail}</p>
        </div>
        <div className="shrink-0 text-right">
          {item.amount !== null && (
            <p data-money className="text-sm font-semibold tabular-nums">
              {fmtMoney(item.amount)}
            </p>
          )}
          {item.date && <p className="text-2xs text-muted-foreground">{fmtDate(item.date)}</p>}
        </div>
      </div>
      {item.suggestion?.reason && (
        <p className="flex items-start gap-1.5 rounded-md bg-muted/50 px-2 py-1.5 text-2xs text-muted-foreground">
          <Sparkles className="mt-0.5 h-3 w-3 shrink-0" aria-hidden />
          {item.suggestion.reason}
          {item.suggestion.category_name && ` → ${item.suggestion.category_name}`}
        </p>
      )}
      <div className="mt-auto flex flex-wrap gap-1.5">
        {item.actions.map((action, index) => (
          <Button
            key={action.id}
            size="sm"
            variant={index === 0 ? "default" : action.kind === "dismiss" ? "ghost" : "outline"}
            disabled={busy}
            onClick={() => onAction(action)}
          >
            {index === 0 && <Check className="me-1 h-3.5 w-3.5" aria-hidden />}
            {action.label}
          </Button>
        ))}
      </div>
    </Card>
  );
}
