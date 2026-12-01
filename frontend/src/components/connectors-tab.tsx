import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { SectionCard } from "@/components/stat-card";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { fmtMoney } from "@/lib/format";
import type { ConnectorStatus, Institution, SyncSummary } from "@/lib/types";

/**
 * SimpleFIN connector setup.
 *
 * A SimpleFIN setup token is single-use: the backend claims it immediately,
 * keeps only the access URL it returns (encrypted at rest, never returned to
 * this client), and flips the institution to the simplefin connector. An
 * already-claimed access URL can be pasted instead, which is how you reuse a
 * bridge connection across apps.
 *
 * Accounts are created automatically from the connector on sync — no manual
 * account entry. Syncs are read-only pulls; nothing is written to the
 * financial institution.
 */
export function ConnectorsTab() {
  const queryClient = useQueryClient();
  const [tokens, setTokens] = useState<Record<string, string>>({});
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [nameDraft, setNameDraft] = useState("");
  const [syncResult, setSyncResult] = useState<SyncSummary | null>(null);
  const [error, setError] = useState<string | null>(null);

  const institutions = useQuery({ queryKey: ["institutions"], queryFn: () => api.get<Institution[]>("/institutions") });

  // Only the credential-holding connection is configured or synced here. The
  // banks a multi-bank bridge reports get their own institution rows (accounts
  // point at those, so each account shows its real bank) but no credentials.
  const connections = (institutions.data ?? []).filter((inst) => !inst.parent_institution_id);

  const statuses = useQuery({
    queryKey: ["connector-statuses"],
    queryFn: async () => {
      const results = await Promise.all(
        connections.map((inst) => api.get<ConnectorStatus>(`/institutions/${inst.id}/connector-status`)),
      );
      return Object.fromEntries(connections.map((inst, i) => [inst.id, results[i]]));
    },
    enabled: connections.length > 0,
  });

  const renameInstitution = useMutation({
    mutationFn: ({ institutionId, name }: { institutionId: string; name: string }) =>
      api.patch(`/institutions/${institutionId}`, { name }),
    onSuccess: () => {
      setRenamingId(null);
      setError(null);
      void queryClient.invalidateQueries({ queryKey: ["institutions"] });
      void queryClient.invalidateQueries({ queryKey: ["accounts"] });
    },
    onError: (e) => setError(String(e)),
  });

  const saveConfig = useMutation({
    mutationFn: ({ institutionId, setupToken }: { institutionId: string; setupToken: string }) =>
      api.put<{ configured: boolean; connector: string; claimed: boolean }>(
        `/institutions/${institutionId}/connector-config`,
        { setup_token: setupToken },
      ),
    onSuccess: (_result, { institutionId }) => {
      setTokens((current) => ({ ...current, [institutionId]: "" }));
      setError(null);
      void queryClient.invalidateQueries({ queryKey: ["connector-statuses"] });
      void queryClient.invalidateQueries({ queryKey: ["institutions"] });
    },
    onError: (e) => setError(String(e)),
  });

  const runSync = useMutation({
    mutationFn: (institutionId: string) => api.post<SyncSummary>(`/institutions/${institutionId}/sync`),
    onSuccess: (result) => {
      setSyncResult(result);
      setError(null);
      void queryClient.invalidateQueries({ queryKey: ["connector-statuses"] });
      void queryClient.invalidateQueries({ queryKey: ["accounts"] });
    },
    onError: (e) => {
      setSyncResult(null);
      setError(String(e));
    },
  });

  const removeConfig = useMutation({
    mutationFn: (institutionId: string) => api.del(`/institutions/${institutionId}/connector-config`),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["connector-statuses"] });
      void queryClient.invalidateQueries({ queryKey: ["institutions"] });
    },
  });

  // Every institution is listed: connecting SimpleFIN to an institution created
  // for CSV imports is normal (same bank, same accounts), and the save flips its
  // connector type. Filtering to non-csv institutions made this panel invisible.
  const institutionList = connections;

  return (
    <div className="space-y-4">
      {error && <Alert variant="warning">{error}</Alert>}

      {institutionList.length === 0 && (
        <SectionCard title="SimpleFIN" subtitle="Read-only bank/credit-card bridge (simplefin.org)">
          <p className="text-sm text-muted-foreground">
            Create an institution above (any name — "Example Community Bank"), then paste the setup token
            from simplefin.org: a long base64 string, single-use. The server claims it immediately, keeps only
            the resulting access URL encrypted at rest, and never returns it. Already claimed it in another
            app? Paste that access URL instead (it contains <code>user:pass@</code>). On sync, accounts are
            created automatically from the connector — no manual account entry.
          </p>
        </SectionCard>
      )}

      {institutionList.map((inst) => {
        const status: ConnectorStatus | undefined = statuses.data?.[inst.id];
        const linkedBanks = (institutions.data ?? []).filter(
          (candidate) => candidate.parent_institution_id === inst.id,
        );
        return (
          <SectionCard
            key={inst.id}
            title={inst.name}
            action={
              <Button
                size="sm"
                variant="ghost"
                onClick={() => {
                  setNameDraft(inst.name);
                  setRenamingId(inst.id);
                }}
              >
                Rename
              </Button>
            }
            subtitle={
              status
                ? `Connector: ${status.connector} · ${
                    status.configured
                      ? `credentials configured (${status.credential === "access_url" ? "claimed access URL" : status.credential === "setup_token" ? "legacy setup token — reconnect to upgrade" : "cannot be read — needs re-entering"})`
                      : "not configured"
                  }`
                : "Loading status…"
            }
          >
            <div className="space-y-3">
              {renamingId === inst.id && (
                <div className="flex flex-wrap items-end gap-2 rounded-lg border p-3">
                  <div className="space-y-1">
                    <Label htmlFor={`name-${inst.id}`}>Connection name</Label>
                    <Input
                      id={`name-${inst.id}`}
                      value={nameDraft}
                      onChange={(e) => setNameDraft(e.target.value)}
                      className="h-8 w-72"
                    />
                    <p className="text-xs text-muted-foreground">
                      Name this after the bank it represents, or something neutral like “SimpleFIN”. Each bank
                      the connector reports becomes its own institution on the accounts.
                    </p>
                  </div>
                  <Button
                    size="sm"
                    disabled={!nameDraft.trim() || renameInstitution.isPending}
                    onClick={() => renameInstitution.mutate({ institutionId: inst.id, name: nameDraft.trim() })}
                  >
                    Save name
                  </Button>
                  <Button size="sm" variant="outline" onClick={() => setRenamingId(null)}>
                    Cancel
                  </Button>
                </div>
              )}
              {linkedBanks.length > 0 && (
                <p className="text-xs text-muted-foreground">
                  Banks reported by this connection:{" "}
                  {linkedBanks.map((bank) => (
                    <Badge key={bank.id} variant="outline" className="mr-1">
                      {bank.name}
                    </Badge>
                  ))}
                </p>
              )}
              {status?.credential === "unreadable" && (
                <Alert variant="warning">
                  <p className="text-sm">
                    <span className="font-medium">The saved credential cannot be read.</span> It was
                    encrypted with a different <code>ENCRYPTION_KEY</code> — the key changed after this
                    connection was saved, so nothing on this server can decrypt it, and no sync will work
                    until it is replaced. Paste it again below and press Save &amp; connect — the field
                    takes either a fresh base64 setup token from beta-bridge.simplefin.org (preferred) or the{" "}
                    <code>user:pass@host/simplefin</code> access URL you saved earlier — and it is re-encrypted
                    under the current key.
                  </p>
                </Alert>
              )}

              <div className="flex flex-wrap items-end gap-2">
                <div className="space-y-1">
                  <Label htmlFor={`token-${inst.id}`}>
                    SimpleFIN setup token or access URL
                  </Label>
                  <Input
                    id={`token-${inst.id}`}
                    type="password"
                    placeholder={
                      status?.credential === "unreadable"
                        ? "https://user:pass@beta-bridge.simplefin.org/simplefin"
                        : status?.configured
                          ? "•••••••• (configured — paste a new setup token to replace)"
                          : "Paste the base64 setup token from the bridge"
                    }
                    value={tokens[inst.id] ?? ""}
                    onChange={(e) => setTokens((current) => ({ ...current, [inst.id]: e.target.value }))}
                    className="w-96"
                    autoComplete="off"
                  />
                </div>
                <Button
                  onClick={() =>
                    saveConfig.mutate({ institutionId: inst.id, setupToken: tokens[inst.id] ?? "" })
                  }
                  disabled={(tokens[inst.id] ?? "").trim().length < 8 || saveConfig.isPending}
                >
                  {saveConfig.isPending ? "Connecting…" : "Save & connect"}
                </Button>
                {status?.configured && (
                  <Button variant="outline" onClick={() => removeConfig.mutate(inst.id)}>
                    Remove
                  </Button>
                )}
              </div>

              <div className="flex flex-wrap items-center gap-2 text-sm">
                <Button
                  variant="secondary"
                  disabled={!status?.configured || status.credential === "unreadable" || runSync.isPending}
                  onClick={() => runSync.mutate(inst.id)}
                >
                  {runSync.isPending ? "Syncing…" : "Sync now"}
                </Button>
                {status?.last_sync && (
                  <span className="text-muted-foreground">
                    Last sync: {status.last_sync.created_at ? new Date(status.last_sync.created_at).toLocaleString() : "—"} ·{" "}
                    {status.last_sync.rows_imported} imported · {status.last_sync.rows_duplicate} duplicates
                  </span>
                )}
                <Badge variant={status?.configured ? "positive" : "secondary"}>
                  {status?.configured ? "encrypted at rest" : "no credentials"}
                </Badge>
              </div>

              {syncResult && syncResult.institution_id === inst.id && (
                <div className="rounded-lg border p-3 text-sm">
                  <div className="flex flex-wrap gap-2">
                    <Badge variant="positive">{syncResult.transactions_imported} imported</Badge>
                    <Badge variant="secondary">{syncResult.transactions_duplicate} duplicates</Badge>
                    <Badge variant="positive">{syncResult.balances_updated} balances updated</Badge>
                    <Badge variant="positive">{syncResult.accounts_created.length} accounts created</Badge>
                    {syncResult.accounts_reassigned.length > 0 && (
                      <Badge variant="positive">
                        {syncResult.accounts_reassigned.length} filed under their bank
                      </Badge>
                    )}
                    {syncResult.unmatched_source_accounts.length > 0 && (
                      <Badge variant="warning">{syncResult.unmatched_source_accounts.length} could not import</Badge>
                    )}
                  </div>
                  {syncResult.provider_errors.length > 0 && (
                    <div className="mt-2 space-y-0.5">
                      {syncResult.provider_errors.map((l, i) => (
                        <div key={i} className="text-xs text-negative">• {l}</div>
                      ))}
                    </div>
                  )}
                  {syncResult.accounts_created.length > 0 && (
                    <div className="mt-3">
                      <div className="font-medium">Accounts created from SimpleFIN</div>
                      <p className="text-xs text-muted-foreground">
                        Types are inferred from account names — fix a wrong guess in Settings → Accounts.
                      </p>
                      <ul className="mt-2 space-y-1">
                        {syncResult.accounts_created.map((c) => (
                          <li key={c.account_id} className="flex items-center justify-between gap-3">
                            <span>
                              {c.name} <Badge variant="outline">{c.inferred_type.replaceAll("_", " ")}</Badge>
                            </span>
                            <span className="tabular-nums text-muted-foreground">
                              {c.balance ? fmtMoney(Number(c.balance)) : "—"}
                            </span>
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                  {syncResult.accounts_reassigned.length > 0 && (
                    <div className="mt-3">
                      <div className="font-medium">Moved to the bank the connector reports</div>
                      <ul className="mt-1 space-y-1">
                        {syncResult.accounts_reassigned.map((m) => (
                          <li key={m.account_id} className="text-xs text-muted-foreground">
                            • {m.name} → {m.institution_name}
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                  {syncResult.unmatched_source_accounts.length > 0 && (
                    <div className="mt-3">
                      <div className="font-medium">Could not import</div>
                      <ul className="mt-1 space-y-1">
                        {syncResult.unmatched_source_accounts.map((u, i) => (
                          <li key={i} className="text-xs text-muted-foreground">
                            • {u.name} — {u.reason}
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
              )}
            </div>
          </SectionCard>
        );
      })}
    </div>
  );
}
