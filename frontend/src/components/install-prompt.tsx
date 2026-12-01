import { useEffect, useState } from "react";
import { Download, Share, SquarePlus, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { useDelayedFlag, useInstallPrompt } from "@/lib/pwa";
import { cn } from "@/lib/utils";

/**
 * A single, dismissible install card rather than a permanent button in the
 * chrome: the install decision happens once, and a nav item for it would rot.
 * It waits a little so a first-time visitor sees the app, not the ad.
 */
const ENGAGE_DELAY_MS = 20_000;

export function InstallPrompt({ className }: { className?: string }) {
  const { visible, ios, prompt, dismiss } = useInstallPrompt();
  const engaged = useDelayedFlag(ENGAGE_DELAY_MS);
  const [busy, setBusy] = useState(false);
  const [outcome, setOutcome] = useState<string | null>(null);

  // Re-check the snooze window when the tab comes back after a long pause.
  useEffect(() => {
    setOutcome(null);
  }, [visible]);

  if (!visible || !engaged) return null;

  return (
    <aside
      aria-label="Install Pecunia"
      className={cn(
        "fixed inset-x-3 bottom-[calc(3.75rem+env(safe-area-inset-bottom))] z-40 rounded-xl border border-border bg-card p-3 shadow-lg sm:inset-x-auto sm:left-4 sm:bottom-4 sm:w-80",
        "md:left-[calc(15rem+1rem)] md:bottom-4",
        className,
      )}
    >
      <div className="flex gap-3">
        <img
          src="/icons/icon-192.png"
          alt=""
          width={40}
          height={40}
          className="h-10 w-10 shrink-0 rounded-lg"
        />
        <div className="min-w-0 flex-1">
          <div className="flex items-start gap-2">
            <p className="text-sm font-medium leading-tight">Install Pecunia</p>
            <button
              type="button"
              onClick={dismiss}
              aria-label="Dismiss install prompt"
              className="ms-auto grid h-6 w-6 shrink-0 place-items-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>

          {ios ? (
            <ol className="mt-1.5 space-y-1 text-xs text-muted-foreground">
              <li className="flex items-center gap-1.5">
                <Share className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                Tap the Share button in Safari
              </li>
              <li className="flex items-center gap-1.5">
                <SquarePlus className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                Choose “Add to Home Screen”
              </li>
            </ol>
          ) : (
            <p className="mt-1 text-xs text-muted-foreground">
              Its own window, always one tap away, and your figures stay readable offline.
            </p>
          )}

          <div className="mt-2.5 flex items-center gap-2">
            {ios ? (
              <Button size="sm" variant="outline" onClick={dismiss}>
                Got it
              </Button>
            ) : (
              <Button
                size="sm"
                disabled={busy}
                onClick={async () => {
                  setBusy(true);
                  const result = await prompt();
                  setBusy(false);
                  if (result === "dismissed") dismiss();
                  if (result === "unavailable") setOutcome("Use your browser menu → Install app.");
                }}
              >
                <Download className="h-3.5 w-3.5" />
                Install
              </Button>
            )}
            {!ios && (
              <Button size="sm" variant="ghost" onClick={dismiss}>
                Not now
              </Button>
            )}
          </div>
          {outcome && <p className="mt-1.5 text-2xs text-muted-foreground">{outcome}</p>}
        </div>
      </div>
    </aside>
  );
}
