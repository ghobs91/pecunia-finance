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
    <div className={cn("flex flex-col gap-1.5 sm:flex-row sm:items-end sm:gap-3 sm:justify-between", className)}>
      <div className="min-w-0">
        {/* The sticky top bar already names the page on phones; the eyebrow only
            earns its space once there is room for two columns. */}
        {section && (
          <p className="mb-0.5 hidden text-2xs font-medium tracking-wide text-muted-foreground uppercase sm:block">
            {section}
          </p>
        )}
        {/* The sticky app bar already names the page on phones; repeating it 40px
            lower was the single biggest source of "cluttered". Kept in the DOM for
            screen readers and for sm+ where the bar has a breadcrumb instead. */}
        <h1 className="sr-only text-xl font-semibold tracking-tight sm:not-sr-only sm:block sm:truncate">{title}</h1>
        {description && <div className="mt-0.5 text-xs leading-relaxed text-muted-foreground sm:mt-1 sm:text-sm">{description}</div>}
      </div>
      {actions && <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}
