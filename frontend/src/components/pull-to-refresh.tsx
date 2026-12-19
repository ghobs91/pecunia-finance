import { useCallback, useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { ArrowDown, Check, Loader2 } from "lucide-react";
import { cn } from "@/lib/utils";

/**
 * Pull-to-refresh for the mobile web app.
 *
 * The document scrolls, so this listens on the page content wrapper (touches in
 * the drawer, dialogs or the fixed tab bar never reach it). It only takes over a
 * gesture that starts at the top of the page and travels mostly downwards, so
 * horizontal swipes (chips, tables, charts) still behave normally.
 *
 * Refreshing means: refetch every mounted query and ask the service worker for a
 * new build. It deliberately does not reload the page — losing scroll position
 * and form state on a pull would be worse than the stale data.
 */

const THRESHOLD = 64;
const MAX_PULL = 120;
const RESISTANCE = 0.55;
const MIN_SPIN_MS = 550;

type Phase = "idle" | "pulling" | "refreshing";

const idleMessage = "Pull to refresh";

export function PullToRefresh({ children }: { children: React.ReactNode }) {
  const queryClient = useQueryClient();
  const containerRef = useRef<HTMLDivElement>(null);
  const gesture = useRef({ startX: 0, startY: 0, active: false, decided: false });
  const pullRef = useRef(0);
  const [pull, setPullState] = useState(0);
  const [phase, setPhase] = useState<Phase>("idle");
  const phaseRef = useRef<Phase>("idle");
  const [announcement, setAnnouncement] = useState("");

  const setPull = useCallback((value: number) => {
    pullRef.current = value;
    setPullState(value);
  }, []);

  const setPhaseSafe = useCallback((value: Phase) => {
    phaseRef.current = value;
    setPhase(value);
  }, []);

  const settle = useCallback(() => {
    setPull(0);
    setPhaseSafe("idle");
  }, [setPhaseSafe, setPull]);

  const refresh = useCallback(async () => {
    setPhaseSafe("refreshing");
    setAnnouncement("Refreshing");
    const startedAt = performance.now();
    try {
      const registration = await navigator.serviceWorker?.getRegistration?.();
      await Promise.allSettled([queryClient.invalidateQueries(), registration?.update?.()]);
    } finally {
      const elapsed = performance.now() - startedAt;
      if (elapsed < MIN_SPIN_MS) await new Promise((resolve) => setTimeout(resolve, MIN_SPIN_MS - elapsed));
      settle();
      setAnnouncement("Up to date");
    }
  }, [queryClient, setPhaseSafe, settle]);

  useEffect(() => {
    const node = containerRef.current;
    if (!node) return;
    if (typeof window === "undefined") return;
    // A mouse never needs this; leave desktop scrolling exactly as it was.
    if (typeof window.matchMedia === "function" && !window.matchMedia("(pointer: coarse)").matches) return;

    const scrollTop = () => window.scrollY || document.documentElement.scrollTop || 0;

    const onStart = (event: TouchEvent) => {
      if (phaseRef.current !== "idle") return;
      if (event.touches.length !== 1) return;
      if (scrollTop() > 0) return;
      const target = event.target as Element | null;
      if (target?.closest?.("[data-no-pull-refresh]")) return;
      const touch = event.touches[0];
      gesture.current = { startX: touch.clientX, startY: touch.clientY, active: true, decided: false };
    };

    const onMove = (event: TouchEvent) => {
      const state = gesture.current;
      if (!state.active) return;
      if (event.touches.length !== 1) {
        state.active = false;
        return;
      }
      const touch = event.touches[0];
      const dy = touch.clientY - state.startY;
      const dx = touch.clientX - state.startX;

      if (!state.decided) {
        if (Math.abs(dy) < 8) return;
        // Upward or sideways (chip rows, tables, chart panning): not our gesture.
        if (dy <= 0 || Math.abs(dx) > Math.abs(dy) || scrollTop() > 0) {
          state.active = false;
          return;
        }
        state.decided = true;
        setPhaseSafe("pulling");
      }

      // Own the gesture from here so the page does not rubber-band under the pill.
      if (event.cancelable) event.preventDefault();
      setPull(Math.min(MAX_PULL, Math.max(0, dy) * RESISTANCE));
    };

    const onEnd = () => {
      const state = gesture.current;
      const wasPulling = state.decided;
      state.active = false;
      state.decided = false;
      if (!wasPulling) return;
      if (pullRef.current >= THRESHOLD) void refresh();
      else settle();
    };

    const onCancel = () => {
      const state = gesture.current;
      state.active = false;
      state.decided = false;
      if (phaseRef.current === "pulling") settle();
    };

    node.addEventListener("touchstart", onStart, { passive: true });
    node.addEventListener("touchmove", onMove, { passive: false });
    node.addEventListener("touchend", onEnd, { passive: true });
    node.addEventListener("touchcancel", onCancel, { passive: true });
    return () => {
      node.removeEventListener("touchstart", onStart);
      node.removeEventListener("touchmove", onMove);
      node.removeEventListener("touchend", onEnd);
      node.removeEventListener("touchcancel", onCancel);
    };
  }, [refresh, setPhaseSafe, setPull, settle]);

  const progress = Math.min(1, pull / THRESHOLD);
  const visible = phase !== "idle" || pull > 2;

  return (
    <>
      <div ref={containerRef} className="flex flex-1 flex-col space-y-4 sm:space-y-6">
        {children}
      </div>

      <div
        aria-hidden="true"
        data-pull-refresh=""
        data-phase={phase}
        data-pull={Math.round(pull)}
        className={cn(
          "pointer-events-none fixed inset-x-0 z-40 flex justify-center md:hidden",
          "transition-opacity duration-150",
          visible ? "opacity-100" : "opacity-0",
        )}
        // Perched on the app bar's bottom edge so it reads as sliding out of it.
        style={{ top: "calc(env(safe-area-inset-top, 0px) + 2.25rem)" }}
      >
        <div
          className={cn(
            "liquid-glass flex h-8 items-center gap-1.5 rounded-full px-3 text-xs font-medium text-foreground shadow-soft",
            "will-change-transform",
          )}
          style={{
            // It grows out of the app bar's bottom edge instead of sliding over the title.
            transform: `scale(${0.82 + progress * 0.18})`,
          }}
        >
          {phase === "refreshing" ? (
            <>
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
              Refreshing…
            </>
          ) : progress >= 1 ? (
            <>
              <Check className="h-3.5 w-3.5" />
              Release to refresh
            </>
          ) : (
            <>
              <ArrowDown className="h-3.5 w-3.5" style={{ transform: `rotate(${progress * 180}deg)` }} />
              Pull to refresh
            </>
          )}
        </div>
      </div>

      <p role="status" aria-live="polite" className="sr-only">
        {announcement || idleMessage}
      </p>
    </>
  );
}
