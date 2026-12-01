import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { isMac, modKey } from "@/lib/hotkeys";

const GROUPS = [
  {
    title: "Go anywhere",
    rows: [
      { keys: [modKey, "K"], label: "Open search" },
      { keys: ["/"], label: "Focus the transaction search" },
      { keys: ["J", "K"], label: "Move down / up the list" },
      { keys: ["X"], label: "Select the highlighted row" },
      { keys: [isMac ? "⌘" : "Ctrl", "↵"], label: "Edit the highlighted row" },
    ],
  },
  {
    title: "Everywhere",
    rows: [
      { keys: [isMac ? "⌥" : "Alt", "C"], label: "Triage uncategorized transactions" },
      { keys: ["Esc"], label: "Close a dialog or clear the cursor" },
      { keys: ["?"], label: "Show this list" },
    ],
  },
];

export function ShortcutsDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>Keyboard shortcuts</DialogTitle>
          <DialogDescription>Everything here works without a mouse.</DialogDescription>
        </DialogHeader>
        <div className="space-y-4">
          {GROUPS.map((group) => (
            <section key={group.title}>
              <h3 className="mb-1.5 text-2xs uppercase tracking-wide text-muted-foreground">{group.title}</h3>
              <dl className="space-y-1.5">
                {group.rows.map((row) => (
                  <div key={row.label} className="flex items-center justify-between gap-3 text-xs">
                    <dt>{row.label}</dt>
                    <dd className="flex items-center gap-1">
                      {row.keys.map((key) => (
                        <kbd key={key} className="kbd">
                          {key}
                        </kbd>
                      ))}
                    </dd>
                  </div>
                ))}
              </dl>
            </section>
          ))}
        </div>
      </DialogContent>
    </Dialog>
  );
}
