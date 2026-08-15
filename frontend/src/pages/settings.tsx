import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { ConnectorsTab } from "@/components/connectors-tab";
import { SectionCard } from "@/components/stat-card";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { fmtMoney, fmtPct } from "@/lib/format";
import { useState } from "react";
import type { Account, AllocationTarget, Category, Goal, Policy } from "@/lib/types";

export default function SettingsPage() {
  const queryClient = useQueryClient();
  const [tab, setTab] = useState("categories");
  const [newCategory, setNewCategory] = useState("");
  const [newGoal, setNewGoal] = useState({ name: "", target_amount: "", goal_type: "savings" });
  const [policyMonths, setPolicyMonths] = useState("");
  const [newTarget, setNewTarget] = useState({ name: "", asset_class: "us_equity", target_percent: "" });
  const [newInstitution, setNewInstitution] = useState("");
  const [exportPass, setExportPass] = useState("");
  const [message, setMessage] = useState<string | null>(null);

  const accounts = useQuery({ queryKey: ["accounts"], queryFn: () => api.get<Account[]>("/accounts") });
  const categories = useQuery({ queryKey: ["categories"], queryFn: () => api.get<Category[]>("/categories") });
  const policy = useQuery({ queryKey: ["policy"], queryFn: () => api.get<Policy>("/cash-reserve-policy") });
  const goals = useQuery({ queryKey: ["goals"], queryFn: () => api.get<Goal[]>("/goals") });
  const targets = useQuery({ queryKey: ["targets"], queryFn: () => api.get<AllocationTarget[]>("/allocation-targets") });

  const invalidate = (...keys: string[]) => keys.forEach((k) => void queryClient.invalidateQueries({ queryKey: [k] }));

  const createCategory = useMutation({
    mutationFn: () => api.post("/categories", { name: newCategory, kind: "expense", is_essential: false }),
    onSuccess: () => { setNewCategory(""); invalidate("categories"); },
  });

  const toggleEssential = useMutation({
    mutationFn: (c: Category) => api.patch(`/categories/${c.id}`, { is_essential: !c.is_essential }),
    onSuccess: () => invalidate("categories", "cash-planning", "overview"),
  });

  const createGoal = useMutation({
    mutationFn: () =>
      api.post("/goals", {
        name: newGoal.name,
        goal_type: newGoal.goal_type,
        target_amount: newGoal.target_amount ? Number(newGoal.target_amount) : null,
      }),
    onSuccess: () => { setNewGoal({ name: "", target_amount: "", goal_type: "savings" }); invalidate("goals"); },
  });

  const savePolicy = useMutation({
    mutationFn: (months: number) =>
      api.put("/cash-reserve-policy", {
        target_months: months,
        included_account_types: ["checking", "savings", "money_market", "certificate_of_deposit"],
        brokerage_cash_fraction: 0,
      }),
    onSuccess: () => invalidate("policy", "cash-planning"),
  });

  const createTarget = useMutation({
    mutationFn: () =>
      api.post("/allocation-targets", {
        name: newTarget.name || newTarget.asset_class,
        asset_class: newTarget.asset_class,
        target_percent: Number(newTarget.target_percent) / 100,
      }),
    onSuccess: () => { setNewTarget({ name: "", asset_class: "us_equity", target_percent: "" }); invalidate("targets", "investments"); },
  });

  const createInstitution = useMutation({
    mutationFn: () => api.post("/institutions", { name: newInstitution, connector_type: "simplefin" }),
    onSuccess: () => {
      setNewInstitution("");
      invalidate("institutions", "connector-statuses");
    },
  });

  const downloadBackup = async (encrypted: boolean) => {
    setMessage(null);
    try {
      if (encrypted) {
        const resp = await fetch("/api/export/backup.encrypted", {
          method: "POST",
          credentials: "include",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ passphrase: exportPass }),
        });
        if (!resp.ok) {
          setMessage("Encrypted backup requires a passphrase of at least 8 characters.");
          return;
        }
        const blob = await resp.blob();
        triggerDownload(blob, "pecunia-backup.pecunia-enc");
      } else {
        const blob = await (await fetch("/api/export/backup.json", { credentials: "include" })).blob();
        triggerDownload(blob, "pecunia-backup.json");
      }
      setMessage("Backup downloaded. Store it outside this machine.");
    } catch {
      setMessage("Backup failed.");
    }
  };

  return (
    <>
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Settings</h1>
        <p className="text-sm text-muted-foreground">Household configuration, categories, planning, and backups.</p>
      </div>

      {message && <Alert>{message}</Alert>}

      <Tabs value={tab} onValueChange={setTab}>
        <TabsList className="flex-wrap">
          <TabsTrigger value="categories">Categories</TabsTrigger>
          <TabsTrigger value="accounts">Accounts</TabsTrigger>
          <TabsTrigger value="goals">Goals</TabsTrigger>
          <TabsTrigger value="policy">Cash reserve</TabsTrigger>
          <TabsTrigger value="allocation">Allocation targets</TabsTrigger>
          <TabsTrigger value="connectors">Connectors</TabsTrigger>
          <TabsTrigger value="backup">Backup</TabsTrigger>
        </TabsList>

        <TabsContent value="categories">
          <SectionCard title="Categories" subtitle="Essential categories drive the emergency-fund calculation.">
            <div className="mb-3 flex gap-2">
              <Input placeholder="New category name" value={newCategory} onChange={(e) => setNewCategory(e.target.value)} className="max-w-xs" />
              <Button onClick={() => createCategory.mutate()} disabled={!newCategory.trim()}>Add</Button>
            </div>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Name</TableHead>
                  <TableHead>Kind</TableHead>
                  <TableHead>Essential</TableHead>
                  <TableHead>Excluded from reports</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {(categories.data ?? []).map((c) => (
                  <TableRow key={c.id}>
                    <TableCell>{c.name}</TableCell>
                    <TableCell><Badge variant="secondary">{c.kind}</Badge></TableCell>
                    <TableCell>
                      <Button size="sm" variant={c.is_essential ? "default" : "outline"} onClick={() => toggleEssential.mutate(c)}>
                        {c.is_essential ? "Yes" : "No"}
                      </Button>
                    </TableCell>
                    <TableCell>{c.exclude_from_reports ? "Yes" : "No"}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </SectionCard>
        </TabsContent>

        <TabsContent value="accounts">
          <SectionCard title="Accounts" subtitle="Masked numbers are shown; full numbers are never stored.">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Name</TableHead>
                  <TableHead>Type</TableHead>
                  <TableHead>Institution</TableHead>
                  <TableHead>Connector link</TableHead>
                  <TableHead className="text-right">Current balance</TableHead>
                  <TableHead>Active</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {(accounts.data ?? []).map((a) => (
                  <TableRow key={a.id}>
                    <TableCell>{a.masked_number || a.name}</TableCell>
                    <TableCell className="capitalize">{a.type.replaceAll("_", " ")}</TableCell>
                    <TableCell>{a.institution_name ?? "—"}</TableCell>
                    <TableCell>
                      {a.source_account_id ? (
                        <Badge variant="positive">{a.source_account_id}</Badge>
                      ) : (
                        <span className="text-muted-foreground">not linked</span>
                      )}
                    </TableCell>
                    <TableCell className="text-right tabular-nums">{fmtMoney(a.current_balance)}</TableCell>
                    <TableCell>{a.is_active ? "Yes" : "No"}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </SectionCard>
        </TabsContent>

        <TabsContent value="goals">
          <SectionCard title="Financial goals">
            <div className="mb-3 grid gap-2 sm:grid-cols-[1fr_auto_auto_auto]">
              <Input placeholder="Goal name" value={newGoal.name} onChange={(e) => setNewGoal((g) => ({ ...g, name: e.target.value }))} />
              <Input type="number" placeholder="Target amount" value={newGoal.target_amount} onChange={(e) => setNewGoal((g) => ({ ...g, target_amount: e.target.value }))} className="w-40" />
              <Button onClick={() => createGoal.mutate()} disabled={!newGoal.name.trim()}>Add goal</Button>
            </div>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Goal</TableHead>
                  <TableHead>Type</TableHead>
                  <TableHead className="text-right">Target</TableHead>
                  <TableHead>Status</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {(goals.data ?? []).map((g) => (
                  <TableRow key={g.id}>
                    <TableCell>{g.name}</TableCell>
                    <TableCell className="capitalize">{g.goal_type.replaceAll("_", " ")}</TableCell>
                    <TableCell className="text-right tabular-nums">{fmtMoney(g.target_amount)}</TableCell>
                    <TableCell><Badge variant="secondary">{g.status}</Badge></TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </SectionCard>
        </TabsContent>

        <TabsContent value="policy">
          <SectionCard title="Cash-reserve policy" subtitle="Emergency-fund target in months of essential expenses.">
            <div className="flex items-end gap-2">
              <div className="space-y-1">
                <Label>Target months</Label>
                <Input type="number" min={0} max={60} step={0.5} placeholder={String(policy.data?.target_months ?? 6)} value={policyMonths} onChange={(e) => setPolicyMonths(e.target.value)} className="w-32" />
              </div>
              <Button onClick={() => policyMonths && savePolicy.mutate(Number(policyMonths))} disabled={!policyMonths}>
                Save
              </Button>
            </div>
            {policy.data && (
              <p className="mt-3 text-sm text-muted-foreground">
                Current policy: {policy.data.target_months} months, counting{" "}
                {policy.data.included_account_types.map((t) => t.replaceAll("_", " ")).join(", ")}.
              </p>
            )}
          </SectionCard>
        </TabsContent>

        <TabsContent value="allocation">
          <SectionCard title="Asset allocation targets" subtitle="Shares as percentages (must be entered as 0–100).">
            <div className="mb-3 grid gap-2 sm:grid-cols-[1fr_auto_auto_auto]">
              <Input placeholder="Target name" value={newTarget.name} onChange={(e) => setNewTarget((t) => ({ ...t, name: e.target.value }))} />
              <select
                className="h-9 rounded-md border border-input bg-transparent px-3 text-sm"
                value={newTarget.asset_class}
                onChange={(e) => setNewTarget((t) => ({ ...t, asset_class: e.target.value }))}
              >
                {["us_equity", "intl_equity", "bonds", "cash", "real_estate", "crypto", "other"].map((c) => (
                  <option key={c} value={c}>{c.replaceAll("_", " ")}</option>
                ))}
              </select>
              <Input type="number" placeholder="%" value={newTarget.target_percent} onChange={(e) => setNewTarget((t) => ({ ...t, target_percent: e.target.value }))} className="w-24" />
              <Button onClick={() => createTarget.mutate()} disabled={!newTarget.target_percent}>Add</Button>
            </div>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Name</TableHead>
                  <TableHead>Asset class</TableHead>
                  <TableHead className="text-right">Target</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {(targets.data ?? []).map((t) => (
                  <TableRow key={t.id}>
                    <TableCell>{t.name}</TableCell>
                    <TableCell className="capitalize">{t.asset_class.replaceAll("_", " ")}</TableCell>
                    <TableCell className="text-right tabular-nums">{fmtPct(t.target_percent)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </SectionCard>
        </TabsContent>

        <TabsContent value="connectors">
          <div className="mb-4 flex items-end gap-2">
            <div className="space-y-1">
              <Label htmlFor="new-institution">Add institution</Label>
              <Input
                id="new-institution"
                placeholder="e.g. Example Community Bank"
                value={newInstitution}
                onChange={(e) => setNewInstitution(e.target.value)}
                className="w-72"
              />
            </div>
            <Button
              disabled={!newInstitution.trim() || createInstitution.isPending}
              onClick={() => createInstitution.mutate()}
            >
              Create
            </Button>
          </div>
          <ConnectorsTab />
        </TabsContent>

        <TabsContent value="backup">
          <SectionCard title="Local backup / export" subtitle="Normalized data only — LLM conversations and raw import records included; connector secrets are exported as opaque encrypted blobs.">
            <div className="space-y-3">
              <div className="flex items-center gap-2">
                <Button onClick={() => void downloadBackup(false)}>Download JSON backup</Button>
                <span className="text-xs text-muted-foreground">Unencrypted — store securely.</span>
              </div>
              <div className="flex items-center gap-2">
                <Input type="password" placeholder="Passphrase (min 8 chars)" value={exportPass} onChange={(e) => setExportPass(e.target.value)} className="max-w-xs" />
                <Button variant="outline" onClick={() => void downloadBackup(true)}>Download encrypted backup</Button>
              </div>
            </div>
          </SectionCard>
        </TabsContent>
      </Tabs>
    </>
  );
}

function triggerDownload(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}
