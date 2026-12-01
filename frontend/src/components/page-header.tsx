import { cn } from "@/lib/utils";

/**
 * One header contract for every page: small section eyebrow, one title, one
 * line of context, actions on the right. Previously each page hand-rolled its
 * own `<h1 className="text-xl ...">` and drifted.
 */
export function PageHeader({
  section,
  title,
  description,
  actions,
  className,
}: {
  section?: string;
  title: string;
  description?: React.ReactNode;
  actions?: React.ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between", className)}>
      <div className="min-w-0">
        {section && (
          <p className="mb-0.5 text-2xs font-medium tracking-wide text-muted-foreground uppercase">{section}</p>
        )}
        <h1 className="truncate text-xl font-semibold tracking-tight">{title}</h1>
        {description && <div className="mt-1 text-sm text-muted-foreground">{description}</div>}
      </div>
      {actions && <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}
