import { useEffect, useRef } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { WifiOff } from "lucide-react";
import { toast } from "sonner";
import { subscribePwa, useOnlineStatus, usePwaUpdate } from "@/lib/pwa";

/**
 * Offline is a read-only mode: cached GET responses render, writes fail. Say so
 * before the user types a whole categorization into a form that cannot save.
 */
export function OfflineBanner() {
  const online = useOnlineStatus();
  if (online) return null;
  return (
    <div
      role="status"
      aria-live="polite"
      className="flex items-start gap-2 border-b border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-900 dark:border-amber-900/60 dark:bg-amber-950/60 dark:text-amber-100 sm:px-5"
    >
      <WifiOff className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
      <p>
        <span className="font-medium">You're offline.</span> Showing figures saved on this device on your last
        visit. Changes can't be saved until the connection is back.
      </p>
    </div>
  );
}

/**
 * Mounted once near the root: service-worker toasts and the reconnect refresh.
 * Rendering it as a component (rather than starting a timer in a module) keeps
 * HMR and StrictMode double-mounts from stacking toasts.
 */
export function PwaRuntime() {
  const { ready, reload } = usePwaUpdate();
  const queryClient = useQueryClient();
  const online = useOnlineStatus();
  const wasOffline = useRef(!online);
  const sawOfflineReady = useRef(false);

  useEffect(() => {
    if (!ready) return;
    toast("A new version is ready", {
      id: "pwa-update",
      description: "Reload to pick up the latest build.",
      duration: Infinity,
      action: { label: "Reload", onClick: reload },
    });
  }, [ready, reload]);

  useEffect(
    () =>
      subscribePwa((event) => {
        if (event !== "offline-ready" || sawOfflineReady.current) return;
        sawOfflineReady.current = true;
        toast.success("Ready offline", {
          id: "pwa-offline-ready",
          description: "Pecunia now opens and shows your saved figures without a connection.",
        });
      }),
    [],
  );

  useEffect(() => {
    if (!online) {
      wasOffline.current = true;
      return;
    }
    if (!wasOffline.current) return;
    wasOffline.current = false;
    // Cached reads may be stale by definition; pull fresh numbers now that the
    // backend is reachable again.
    void queryClient.invalidateQueries();
    toast.success("Back online", { id: "pwa-online", description: "Refreshing your figures." });
  }, [online, queryClient]);

  return null;
}
