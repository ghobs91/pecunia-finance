import { useState } from "react";
import { CheckCircle2, Download, HardDrive, RefreshCw, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { SectionCard } from "@/components/stat-card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { formatBytes, useInstallPrompt, useOfflineCache, usePwaUpdate } from "@/lib/pwa";

/**
 * Settings → App. The install decision and the offline-data switch live here
 * because both are one-time choices that shouldn't occupy the main chrome.
 */
export function PwaTab() {
  const { installed, canPrompt, ios, prompt } = useInstallPrompt();
  const { ready, reload } = usePwaUpdate();
  const offline = useOfflineCache();
  const [busy, setBusy] = useState(false);

  const install = async () => {
    setBusy(true);
    const result = await prompt();
    setBusy(false);
    if (result === "unavailable") {
      toast("Install from the browser menu", {
        description: "Choose “Install app” (Chrome/Edge) or “Add to Home Screen” (Safari).",
      });
    }
  };

  const checkForUpdates = async () => {
    try {
      const registration = await navigator.serviceWorker?.getRegistration();
      if (!registration) {
        toast("Updates are handled by your browser", { description: "No installed worker on this page." });
        return;
      }
      await registration.update();
      toast.success(ready ? "An update is ready" : "Checked for updates", {
        description: ready ? "Use the reload action to apply it." : undefined,
      });
    } catch {
      toast.error("Couldn't check for updates");
    }
  };

  const keepOnDevice = async () => {
    const granted = (await navigator.storage?.persist?.()) ?? false;
    toast(granted ? "Storage marked persistent" : "Browser kept the default policy", {
      description: granted
        ? "Your offline copy survives low-disk cleanup."
        : "The browser may evict offline data when storage runs low.",
    });
    offline.refresh();
  };

  return (
    <div className="space-y-4">
      <SectionCard
        title="Install"
        subtitle="Pecunia runs as its own window, launches from your dock or home screen, and opens offline."
      >
        {installed ? (
          <div className="flex items-center gap-2 text-sm">
            <CheckCircle2 className="h-4 w-4 text-positive" aria-hidden="true" />
            Installed — you're running the app version.
          </div>
        ) : (
          <div className="space-y-3">
            {ios && (
              <p className="text-sm text-muted-foreground">
                On iPhone and iPad, open the Share sheet in Safari and choose{" "}
                <span className="font-medium text-foreground">Add to Home Screen</span>.
              </p>
            )}
            <div className="flex flex-wrap items-center gap-2">
              <Button onClick={install} disabled={!canPrompt || busy}>
                <Download className="h-4 w-4" />
                Install app
              </Button>
              {!canPrompt && !ios && (
                <span className="text-xs text-muted-foreground">
                  Your browser will offer install once the app is loaded over HTTPS (or localhost).
                </span>
              )}
            </div>
          </div>
        )}
      </SectionCard>

      <SectionCard
        title="Offline data"
        subtitle="Read-only copies of the pages and figures you visited, stored by this browser so the app opens without a connection."
        action={
          <div className="flex gap-1.5">
            <Button variant="outline" size="sm" onClick={offline.refresh} disabled={offline.loading}>
              <RefreshCw className="h-3.5 w-3.5" />
              Refresh
            </Button>
            <Button
              variant="outline"
              size="sm"
              disabled={offline.loading || offline.entries === 0}
              onClick={async () => {
                await offline.clear();
                toast.success("Offline data cleared");
              }}
            >
              <Trash2 className="h-3.5 w-3.5" />
              Clear
            </Button>
          </div>
        }
      >
        <dl className="grid gap-3 sm:grid-cols-3">
          <div>
            <dt className="text-2xs uppercase tracking-wide text-muted-foreground">Cached responses</dt>
            <dd className="mt-0.5 text-lg font-semibold tabular-nums">
              {offline.loading ? "—" : offline.entries}
            </dd>
          </div>
          <div>
            <dt className="text-2xs uppercase tracking-wide text-muted-foreground">Size on disk</dt>
            <dd className="mt-0.5 text-lg font-semibold tabular-nums">
              {offline.loading ? "—" : formatBytes(offline.bytes)}
            </dd>
          </div>
          <div>
            <dt className="text-2xs uppercase tracking-wide text-muted-foreground">Eviction protection</dt>
            <dd className="mt-0.5 flex items-center gap-2">
              <Badge variant={offline.persisted ? "secondary" : "outline"}>
                {offline.persisted ? "Persistent" : "Best effort"}
              </Badge>
              {!offline.persisted && (
                <Button size="sm" variant="ghost" onClick={keepOnDevice}>
                  <HardDrive className="h-3.5 w-3.5" />
                  Request
                </Button>
              )}
            </dd>
          </div>
        </dl>
        <p className="mt-3 text-xs text-muted-foreground">
          These copies contain real balances and transactions from your household. They are wiped
          automatically when you sign out, and this button wipes them by hand.
        </p>
        <p className="mt-1 text-xs text-muted-foreground">
          Writes — categorizing, imports, settings — still require the connection. Offline is a read-only
          mode.
        </p>
      </SectionCard>

      <SectionCard title="Updates" subtitle="New builds are picked up when the app reloads.">
        <div className="flex flex-wrap items-center gap-2">
          <Button variant="outline" size="sm" onClick={checkForUpdates}>
            <RefreshCw className="h-3.5 w-3.5" />
            Check for updates
          </Button>
          {ready && (
            <>
              <Badge variant="secondary">Update ready</Badge>
              <Button size="sm" onClick={reload}>
                Reload now
              </Button>
            </>
          )}
        </div>
      </SectionCard>
    </div>
  );
}
