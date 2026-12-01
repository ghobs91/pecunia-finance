import * as React from "react";
import { AlertTriangle, ChevronRight, Info } from "lucide-react";
import { cn } from "@/lib/utils";

export function Alert({
  variant = "default",
  className,
  children,
  ...props
}: React.HTMLAttributes<HTMLDivElement> & { variant?: "default" | "warning" }) {
  return (
    <div
      className={cn(
        "flex items-start gap-2 rounded-lg border p-3 text-sm",
        variant === "warning" ? "border-amber-300 bg-amber-50 text-amber-900 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-100" : "border-border bg-muted/50",
        className,
      )}
      {...props}
    >
      {variant === "warning" ? (
        <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
      ) : (
        <Info className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground" />
      )}
      <div>{children}</div>
    </div>
  );
}

export function CaveatList({ caveats, collapsible = false }: { caveats: string[]; collapsible?: boolean }) {
  if (!caveats || caveats.length === 0) return null;
  const items = (
    <div className="space-y-1">
      {caveats.map((c, i) => (
        <div key={i} className="text-xs text-muted-foreground">
          • {c}
        </div>
      ))}
    </div>
  );
  if (!collapsible) return items;
  // Closed by default: these are "how to read this" notes, not findings. They
  // stay in the DOM (so screen readers and tests still reach them) but stop
  // pushing the actual numbers off the fold.
  return (
    <details className="group">
      <summary className="cursor-pointer list-none text-2xs text-muted-foreground underline-offset-2 hover:text-foreground hover:underline">
        <span className="inline-flex items-center gap-1">
          <ChevronRight className="h-3 w-3 transition-transform group-open:rotate-90" aria-hidden="true" />
          How to read these alerts ({caveats.length})
        </span>
      </summary>
      <div className="mt-1.5">{items}</div>
    </details>
  );
}
