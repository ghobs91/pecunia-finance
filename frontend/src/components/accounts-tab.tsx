import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { SectionCard } from "@/components/stat-card";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { fmtMoney } from "@/lib/format";
import type { Account, Institution } from "@/lib/types";

const ACCOUNT_TYPES = [
  "checking",
  "savings",
  "money_market",
  "certificate_of_deposit",
  "credit_card",
  "brokerage",
  "retirement",
  "hsa",
  "loan",
  "mortgage",
  "other_asset",
  "other_liability",
] as const;

function typeLabel(type: string): string {
  return type.replaceAll("_", " ");
}

interface Draft {
  name: string;
  type: string;
  institutionId: string;
}

/**
 * Editable account list.
 *
 * Connector syncs auto-create accounts and guess their type from the name, so
 * both the name and the type are frequently wrong. Syncs never rewrite either
 * field, which makes a manual correction permanent. The institution is
 * editable too: a multi-bank connector (SimpleFIN) reports accounts from
 * several banks under one connection, and a sync now files each account under
 * its reported bank — but a manual choice wins over later syncs.
 */
export function AccountsTab() {
  const queryClient = useQueryClient();
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draft, setDraft] = useState<Draft>({ name: "", type: "", institutionId: "" });
  const [error, setError] = useState<string | null>(null);

  const accounts = useQuery({ queryKey: ["accounts"], queryFn: () => api.get<Account[]>("/accounts") });
  const institutions = useQuery({
    queryKey: ["institutions"],
    queryFn: () => api.get<Institution[]>("/institutions"),
  });

  const save = useMutation({
    mutationFn: ({ account, changes }: { account: Account; changes: Record<string, unknown> }) =>
      api.patch<Account>(`/accounts/${account.id}`, changes),
    onSuccess: () => {
      setEditingId(null);
      setError(null);
      void queryClient.invalidateQueries({ queryKey: ["accounts"] });
      void queryClient.invalidateQueries({ queryKey: ["networth"] });
    },
    onError: (e) => setError(String(e)),
  });

  const startEdit = (account: Account) => {
    setError(null);
    setEditingId(account.id);
    setDraft({
      name: account.name,
      type: account.type,
      institutionId: account.institution_id ?? "",
    });
  };

  const submit = (account: Account) => {
    const name = draft.name.trim();
    if (!name) return;
    const changes: Record<string, unknown> = {};
    if (name !== account.name) changes.name = name;
    if (draft.type !== account.type) changes.type = draft.type;
    if (draft.institutionId !== (account.institution_id ?? "")) {
      changes.institution_id = draft.institutionId || null;
    }
    if (Object.keys(changes).length === 0) {
      setEditingId(null);
      return;
    }
    save.mutate({ account, changes });
  };

  const rows = accounts.data ?? [];
  const institutionList = institutions.data ?? [];

  return (
    <SectionCard
      title="Accounts"
      subtitle="Accounts are created automatically from connector syncs (types and institutions inferred). Fix a vague name or a wrong type/institution here — syncs never overwrite your corrections."
    >
      {error && (
        <Alert variant="warning">
          <span className="text-sm">{error}</span>
        </Alert>
      )}
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Name</TableHead>
            <TableHead>Type</TableHead>
            <TableHead>Institution</TableHead>
            <TableHead>Connector link</TableHead>
            <TableHead className="text-right">Current balance</TableHead>
            <TableHead>Active</TableHead>
            <TableHead className="text-right">Actions</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((a) => {
            const editing = editingId === a.id;
            return (
              <TableRow key={a.id}>
                <TableCell>
                  {editing ? (
                    <Input
                      aria-label="Account name"
                      value={draft.name}
                      onChange={(e) => setDraft((d) => ({ ...d, name: e.target.value }))}
                      className="h-8 w-64"
                    />
                  ) : (
                    <>
                      <div>{a.name}</div>
                      {a.account_number_last4 && (
                        <div className="text-xs text-muted-foreground">•••{a.account_number_last4}</div>
                      )}
                    </>
                  )}
                </TableCell>
                <TableCell>
                  {editing ? (
                    <select
                      aria-label="Account type"
                      className="h-8 rounded-md border border-input bg-transparent px-2 text-sm capitalize"
                      value={draft.type}
                      onChange={(e) => setDraft((d) => ({ ...d, type: e.target.value }))}
                    >
                      {ACCOUNT_TYPES.map((t) => (
                        <option key={t} value={t}>
                          {typeLabel(t)}
                        </option>
                      ))}
                    </select>
                  ) : (
                    <span className="capitalize">{typeLabel(a.type)}</span>
                  )}
                </TableCell>
                <TableCell>
                  {editing ? (
                    <select
                      aria-label="Account institution"
                      className="h-8 max-w-52 rounded-md border border-input bg-transparent px-2 text-sm"
                      value={draft.institutionId}
                      onChange={(e) => setDraft((d) => ({ ...d, institutionId: e.target.value }))}
                    >
                      <option value="">— none —</option>
                      {institutionList.map((inst) => (
                        <option key={inst.id} value={inst.id}>
                          {inst.name}
                          {inst.parent_institution_id ? "" : inst.connector_type === "csv" ? "" : " (connector)"}
                        </option>
                      ))}
                    </select>
                  ) : (
                    (a.institution_name ?? "—")
                  )}
                </TableCell>
                <TableCell>
                  {a.source_account_id ? (
                    <Badge variant="positive">{a.source_account_id}</Badge>
                  ) : (
                    <span className="text-muted-foreground">not linked</span>
                  )}
                </TableCell>
                <TableCell data-money className="text-right tabular-nums">{fmtMoney(a.current_balance)}</TableCell>
                <TableCell>{a.is_active ? "Yes" : "No"}</TableCell>
                <TableCell className="text-right">
                  {editing ? (
                    <div className="flex justify-end gap-2">
                      <Button
                        size="sm"
                        onClick={() => submit(a)}
                        disabled={save.isPending || !draft.name.trim()}
                      >
                        Save
                      </Button>
                      <Button size="sm" variant="outline" onClick={() => setEditingId(null)}>
                        Cancel
                      </Button>
                    </div>
                  ) : (
                    <Button size="sm" variant="outline" onClick={() => startEdit(a)}>
                      Edit
                    </Button>
                  )}
                </TableCell>
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
    </SectionCard>
  );
}
