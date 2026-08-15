import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { SectionCard } from "@/components/stat-card";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { fmtMoney } from "@/lib/format";
import type { Account, ConnectorStatus, Institution, SyncSummary } from "@/lib/types";

/**
 * SimpleFIN connector setup.
 *
 * The setup token is sent to the backend once, encrypted at rest, and
 * never returned. Syncs are read-only pulls; nothing is written to the
 * financial institution.
 */
export function ConnectorsTab() {
  const queryClient = useQueryClient();
  const [token, setToken] = useState("");
  const [syncResult, setSyncResult] = useState<SyncSummary | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [linkSelections, setLinkSelections] = useState<Record<string, string>>({});

  const institutions = useQuery({ queryKey: ["institutions"], queryFn: () => api.get<Institution[]>("/institutions") });
  const accounts = useQuery({ queryKey: ["accounts"], queryFn: () => api.get<Account[]>("/accounts") });

  const statuses = useQuery({
    queryKey: ["connector-statuses"],
    queryFn: async () => {
      const list = institutions.data ?? [];
      const results = await Promise.all(
        list.map((inst) => api.get<ConnectorStatus>(`/institutions/${inst.id}/connector-status`)),
      );
      return Object.fromEntries(list.map((inst, i) => [inst.id, results[i]]));
    },
    enabled: (institutions.data?.length ?? 0) > 0,
  });

  const saveConfig = useMutation({
    mutationFn: ({ institutionId, setupToken }: { institutionId: string; setupToken: string }) =>
      api.put(`/institutions/${institutionId}/connector-config`, { setup_token: setupToken }),
    onSuccess: () => {
      setToken("");
      setError(null);
      void queryClient.invalidateQueries({ queryKey: ["connector-statuses"] });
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
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ["connector-statuses"] }),
  });

  const linkAccount = useMutation({
    mutationFn: ({ accountId, sourceId }: { accountId: string; sourceId: string }) =>
      api.patch(`/accounts/${accountId}`, { source_account_id: sourceId }),
    onSuccess: () => {
      setSyncResult(null);
      void queryClient.invalidateQueries({ queryKey: ["accounts"] });
    },
  });

  const institutionsForConnector = (institutions.data ?? []).filter((i) => i.connector_type !== "csv");

  return (
    <div className="space-y-4">
      {error && <Alert variant="warning">{error}</Alert>}

      {institutionsForConnector.length === 0 && (
        <SectionCard title="SimpleFIN" subtitle="Read-only bank/credit-card bridge (simplefin.org)">
          <p className="text-sm text-muted-foreground">
            No connector institutions yet. Create the institution first (API or the Accounts tab), then configure
            SimpleFIN here. The server encrypts your setup token at rest and never returns it.
          </p>
        </SectionCard>
      )}

      {institutionsForConnector.map((inst) => {
        const status: ConnectorStatus | undefined = statuses.data?.[inst.id];
        return (
          <SectionCard
            key={inst.id}
            title={inst.name}
            subtitle={
              status
                ? `Connector: ${status.connector} · ${status.configured ? "credentials configured" : "not configured"}`
                : "Loading status…"
            }
          >
            <div className="space-y-3">
              <div className="flex flex-wrap items-end gap-2">
                <div className="space-y-1">
                  <Label htmlFor={`token-${inst.id}`}>SimpleFIN setup token</Label>
                  <Input
                    id={`token-${inst.id}`}
                    type="password"
                    placeholder={status?.configured ? "•••••••• (configured — enter a new token to replace)" : "Paste setup token"}
                    value={token}
                    onChange={(e) => setToken(e.target.value)}
                    className="w-72"
                    autoComplete="off"
                  />
                </div>
                <Button
                  onClick={() => saveConfig.mutate({ institutionId: inst.id, setupToken: token })}
                  disabled={token.trim().length < 8 || saveConfig.isPending}
                >
                  Save credentials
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
                  disabled={!status?.configured || runSync.isPending}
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
                    <Badge variant="warning">{syncResult.unmatched_source_accounts.length} unmatched accounts</Badge>
                  </div>
                  {syncResult.provider_errors.length > 0 && (
                    <CaveatLines lines={syncResult.provider_errors} />
                  )}
                  {syncResult.unmatched_source_accounts.length > 0 && (
                    <div className="mt-3">
                      <div className="font-medium">Link source accounts to internal accounts</div>
                      <Table>
                        <TableHeader>
                          <TableRow>
                            <TableHead>Source account</TableHead>
                            <TableHead className="text-right">Balance</TableHead>
                            <TableHead>Link to</TableHead>
                          </TableRow>
                        </TableHeader>
                        <TableBody>
                          {syncResult.unmatched_source_accounts.map((src) => (
                            <TableRow key={src.source_id}>
                              <TableCell>
                                {src.name}
                                <div className="text-xs text-muted-foreground">{src.source_id}</div>
                              </TableCell>
                              <TableCell className="text-right tabular-nums">
                                {src.balance ? fmtMoney(Number(src.balance)) : "—"}
                              </TableCell>
                              <TableCell>
                                <div className="flex items-center gap-2">
                                  <Select
                                    value={linkSelections[src.source_id] ?? ""}
                                    onValueChange={(v) =>
                                      setLinkSelections((s) => ({ ...s, [src.source_id]: v }))
                                    }
                                  >
                                    <SelectTrigger className="w-52">
                                      <SelectValue placeholder="Choose account" />
                                    </SelectTrigger>
                                    <SelectContent>
                                      {(accounts.data ?? []).map((a) => (
                                        <SelectItem key={a.id} value={a.id}>
                                          {a.masked_number || a.name}
                                        </SelectItem>
                                      ))}
                                    </SelectContent>
                                  </Select>
                                  <Button
                                    size="sm"
                                    variant="outline"
                                    disabled={!linkSelections[src.source_id]}
                                    onClick={() =>
                                      linkAccount.mutate({
                                        accountId: linkSelections[src.source_id],
                                        sourceId: src.source_id,
                                      })
                                    }
                                  >
                                    Link
                                  </Button>
                                </div>
                              </TableCell>
                            </TableRow>
                          ))}
                        </TableBody>
                      </Table>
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

function CaveatLines({ lines }: { lines: string[] }) {
  return (
    <div className="mt-2 space-y-0.5">
      {lines.map((l, i) => (
        <div key={i} className="text-xs text-negative">• {l}</div>
      ))}
    </div>
  );
}
