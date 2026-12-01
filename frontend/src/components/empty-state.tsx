import type { LucideIcon } from "lucide-react";
import { Button } from "@/components/ui/button";

/**
 * Empty states say what is missing, why it matters, and the single next action.
 * A bare "No data" line leaves the user with no way forward.
 */
export function EmptyState({
  icon: Icon,
  title,
  description,
  action,
  className,
}: {
  icon?: LucideIcon;
  title: string;
  description: React.ReactNode;
  action?: { label: string; onClick?: () => void; href?: string };
  className?: string;
}) {
  return (
    <div
      className={
        "flex flex-col items-center justify-center rounded-lg border border-dashed border-border bg-muted/20 px-6 py-10 text-center " +
        (className ?? "")
      }
    >
      {Icon && (
        <div className="mb-3 flex h-10 w-10 items-center justify-center rounded-full bg-muted text-muted-foreground">
          <Icon className="h-5 w-5" />
        </div>
      )}
      <p className="text-sm font-medium">{title}</p>
      <div className="mt-1 max-w-sm text-xs text-muted-foreground">{description}</div>
      {action && (
        <div className="mt-4">
          {action.href ? (
            <Button size="sm" variant="outline" asChild>
              <a href={action.href}>{action.label}</a>
            </Button>
          ) : (
            <Button size="sm" variant="outline" onClick={action.onClick}>
              {action.label}
            </Button>
          )}
        </div>
      )}
    </div>
  );
}
