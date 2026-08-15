import * as React from "react";
import { AlertTriangle, Info } from "lucide-react";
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

export function CaveatList({ caveats }: { caveats: string[] }) {
  if (!caveats || caveats.length === 0) return null;
  return (
    <div className="space-y-1">
      {caveats.map((c, i) => (
        <div key={i} className="text-xs text-muted-foreground">
          • {c}
        </div>
      ))}
    </div>
  );
}
