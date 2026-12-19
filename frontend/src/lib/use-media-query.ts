/** Viewport queries that drive layout choices CSS can't express. */

import { useEffect, useState } from "react";

/**
 * Tailwind's `sm` boundary. Below it there is one column and no room for a
 * four-level diagram, so components that must change *data*, not just styling,
 * branch on this.
 */
export const MOBILE_PHONE_QUERY = "(max-width: 639px)";

export function useMediaQuery(query: string): boolean {
  const [matches, setMatches] = useState(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") return false;
    return window.matchMedia(query).matches;
  });

  useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") return;
    const media = window.matchMedia(query);
    const sync = () => setMatches(media.matches);
    sync();
    media.addEventListener?.("change", sync);
    return () => media.removeEventListener?.("change", sync);
  }, [query]);

  return matches;
}

/** True on a phone-sized viewport (below the `sm` breakpoint). */
export function useIsPhone(): boolean {
  return useMediaQuery(MOBILE_PHONE_QUERY);
}
