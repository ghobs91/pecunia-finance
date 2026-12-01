import { useEffect, useId, useRef, useState } from "react";
import { Check } from "lucide-react";
import { cn } from "@/lib/utils";

/**
 * Minimal anchored menu (the project has no dropdown-menu primitive).
 *
 * Accessibility handled deliberately: the trigger exposes aria-haspopup and
 * aria-expanded, the panel is role="menu", items are role="menuitemcheckbox" /
 * "menuitem", arrow keys move focus, Escape and outside clicks close, and focus
 * returns to the trigger on close.
 */
export function Menu({
  trigger,
  children,
  align = "start",
  className,
  label,
}: {
  trigger: (props: {
    ref: React.RefObject<HTMLButtonElement>;
    onClick: () => void;
    "aria-haspopup": "menu";
    "aria-expanded": boolean;
    id: string;
  }) => React.ReactNode;
  children: (close: () => void) => React.ReactNode;
  align?: "start" | "end";
  className?: string;
  label: string;
}) {
  const [open, setOpen] = useState(false);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const id = useId();

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: MouseEvent) => {
      const target = event.target as Node;
      if (panelRef.current?.contains(target) || triggerRef.current?.contains(target)) return;
      setOpen(false);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.stopPropagation();
        setOpen(false);
        triggerRef.current?.focus();
        return;
      }
      if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
      const items = [...(panelRef.current?.querySelectorAll<HTMLElement>('[role^="menuitem"]') ?? [])];
      if (items.length === 0) return;
      event.preventDefault();
      const index = items.indexOf(document.activeElement as HTMLElement);
      const next =
        event.key === "ArrowDown"
          ? items[(index + 1 + items.length) % items.length]
          : items[(index - 1 + items.length) % items.length];
      next.focus();
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    // Focus the first item so keyboard users land inside the menu.
    requestAnimationFrame(() => {
      panelRef.current?.querySelector<HTMLElement>('[role^="menuitem"]')?.focus();
    });
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  return (
    <div className="relative">
      {trigger({ ref: triggerRef, onClick: () => setOpen((v) => !v), "aria-haspopup": "menu", "aria-expanded": open, id })}
      {open && (
        <div
          ref={panelRef}
          role="menu"
          aria-label={label}
          aria-controls={id}
          className={cn(
            "absolute z-50 mt-1 min-w-52 overflow-hidden rounded-lg border bg-popover p-1 text-popover-foreground shadow-lg",
            align === "end" ? "end-0" : "start-0",
            className,
          )}
        >
          {children(() => {
            setOpen(false);
            triggerRef.current?.focus();
          })}
        </div>
      )}
    </div>
  );
}

export function MenuItem({
  children,
  onSelect,
  checked,
  className,
  disabled,
}: {
  children: React.ReactNode;
  onSelect?: () => void;
  checked?: boolean;
  className?: string;
  disabled?: boolean;
}) {
  const role = checked === undefined ? "menuitem" : "menuitemcheckbox";
  return (
    <button
      type="button"
      role={role}
      aria-checked={checked === undefined ? undefined : checked}
      disabled={disabled}
      onClick={onSelect}
      className={cn(
        "flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-start text-sm outline-none hover:bg-accent hover:text-accent-foreground focus-visible:bg-accent disabled:pointer-events-none disabled:opacity-50",
        className,
      )}
    >
      {children}
      {checked && <Check className="ml-auto h-3.5 w-3.5" />}
    </button>
  );
}

export function MenuLabel({ children }: { children: React.ReactNode }) {
  return <div className="px-2 py-1 text-2xs font-medium tracking-wide text-muted-foreground uppercase">{children}</div>;
}

export function MenuSeparator() {
  return <div className="-mx-1 my-1 h-px bg-border" role="separator" />;
}
