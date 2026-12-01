import { fmtMoney } from "@/lib/format";
import { cn } from "@/lib/utils";

/**
 * Renders an amount that privacy mode can blur.
 *
 * `data-money` is the hook the CSS uses (`[data-privacy="on"] [data-money]`), so
 * masking stays a pure presentation concern: no context read at every call site,
 * no re-render, and the underlying text is still in the DOM for screen readers.
 */
export function Money({
  value,
  digits = 2,
  className,
  title,
}: {
  value: number | null | undefined;
  digits?: 0 | 2;
  className?: string;
  title?: string;
}) {
  return (
    <span data-money className={cn("tabular-nums", className)} title={title}>
      {fmtMoney(value, digits)}
    </span>
  );
}

/** For amounts that are already formatted by the caller. */
export function MoneyText({ children, className }: { children: React.ReactNode; className?: string }) {
  return (
    <span data-money className={cn("tabular-nums", className)}>
      {children}
    </span>
  );
}
