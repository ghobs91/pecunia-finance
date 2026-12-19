import { Toaster } from "sonner";

import { useMediaQuery } from "@/lib/use-media-query";

/** Tailwind `md` — the boundary where the floating tab bar disappears. */
const TAB_BAR_QUERY = "(max-width: 767px)";
/** Tab bar height (52px) plus its 8px bottom padding and safe area. */
const TAB_BAR_LIFT = 78;

/**
 * Toasts sit bottom-right. Below `md` the floating tab bar already owns that
 * space, and a default-positioned toast was drawn behind it with its text half
 * hidden, so the stack is lifted clear of the bar on those widths.
 *
 * Sonner switches to `mobileOffset` below 600px (its own media query) and
 * ignores `offset` there, so both are supplied.
 */
export default function AppToaster() {
  const liftForTabBar = useMediaQuery(TAB_BAR_QUERY);
  const bottom = liftForTabBar ? TAB_BAR_LIFT : 16;
  return (
    <Toaster
      position="bottom-right"
      closeButton
      richColors
      visibleToasts={3}
      offset={{ bottom, right: 16 }}
      mobileOffset={{ bottom, right: 16 }}
    />
  );
}
