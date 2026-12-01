import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { AccountsTab } from "@/components/accounts-tab";
import { ConnectorsTab } from "@/components/connectors-tab";
import { GoalsPanel } from "@/components/goals-panel";
import { MembersTab } from "@/components/members-tab";
import { ModelTab } from "@/components/model-tab";
import { PropertyTab } from "@/components/property-tab";
import { PwaTab } from "@/components/pwa-tab";
import { RulesTab } from "@/components/rules-tab";
import { SectionCard } from "@/components/stat-card";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { fmtPct } from "@/lib/format";
import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import type { AllocationTarget, Category, Policy } from "@/lib/types";
import { PageHeader } from "@/components/page-header";

const TAB_VALUES = new Set([
  "categories",
  "rules",
  "members",
  "accounts",
  "goals",
  "policy",
  "allocation",
  "connectors",
  "property",
  "model",
  "backup",
  "app",
]);

export default function SettingsPage() {
  const queryClient = useQueryClient();
  const [params, setParams] = useSearchParams();
  const tabParam = params.get("tab");
  const tab = tabParam && TAB_VALUES.has(tabParam) ? tabParam : "categories";
  const setTab = (value: string) => {
    const next = new URLSearchParams(params);
    next.set("tab", value);
    setParams(next, { replace: true });
  };
  const [newCategory, setNewCategory] = useState("");
  const [policyMonths, setPolicyMonths] = useState("");
  const [newTarget, setNewTarget] = useState({ name: "", asset_class: "us_equity", target_percent: "" });
  const [newInstitution, setNewInstitution] = useState("");
  const [exportPass, setExportPass] = useState("");
  const [message, setMessage] = useState<string | null>(null);

  const categories = useQuery({
    queryKey: ["categories"],
    queryFn: () => api.get<Category[]>("/categories"),
  });
  const policy = useQuery({ queryKey: ["policy"], queryFn: () => api.get<Policy>("/cash-reserve-policy") });
  const targets = useQuery({
    queryKey: ["targets"],
    queryFn: () => api.get<AllocationTarget[]>("/allocation-targets"),
  });

  const invalidate = (...keys: string[]) =>
    keys.forEach((k) => void queryClient.invalidateQueries({ queryKey: [k] }));

  const createCategory = useMutation({
    mutationFn: () => api.post("/categories", { name: newCategory, kind: "expense", is_essential: false }),
    onSuccess: () => {
      setNewCategory("");
      invalidate("categories");
    },
  });

  const toggleEssential = useMutation({
    mutationFn: (c: Category) => api.patch(`/categories/${c.id}`, { is_essential: !c.is_essential }),
    onSuccess: () => invalidate("categories", "cash-planning", "overview"),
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
    onSuccess: () => {
      setNewTarget({ name: "", asset_class: "us_equity", target_percent: "" });
      invalidate("targets", "investments");
    },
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
      <PageHeader
        section="Tools"
        title="Settings"
        description="Household configuration, categories, planning, and backups."
      />

      {message && <Alert>{message}</Alert>}

      <Tabs value={tab} onValueChange={setTab}>
        <TabsList className="flex-wrap">
          <TabsTrigger value="categories">Categories</TabsTrigger>
          <TabsTrigger value="rules">Rules</TabsTrigger>
          <TabsTrigger value="members">Members</TabsTrigger>
          <TabsTrigger value="accounts">Accounts</TabsTrigger>
          <TabsTrigger value="goals">Goals</TabsTrigger>
          <TabsTrigger value="policy">Cash reserve</TabsTrigger>
          <TabsTrigger value="allocation">Allocation targets</TabsTrigger>
          <TabsTrigger value="connectors">Connectors</TabsTrigger>
          <TabsTrigger value="property">Property</TabsTrigger>
          <TabsTrigger value="model">AI model</TabsTrigger>
          <TabsTrigger value="app">App</TabsTrigger>
          <TabsTrigger value="backup">Backup</TabsTrigger>
        </TabsList>

        <TabsContent value="members">
          <MembersTab />
        </TabsContent>

        <TabsContent value="categories">
          <SectionCard
            title="Categories"
            subtitle="Essential categories drive the emergency-fund calculation."
          >
            <div className="mb-3 flex gap-2">
              <Input
                placeholder="New category name"
                value={newCategory}
                onChange={(e) => setNewCategory(e.target.value)}
                className="max-w-xs"
              />
              <Button onClick={() => createCategory.mutate()} disabled={!newCategory.trim()}>
                Add
              </Button>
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
                    <TableCell>
                      <Badge variant="secondary">{c.kind}</Badge>
                    </TableCell>
                    <TableCell>
                      <Button
                        size="sm"
                        variant={c.is_essential ? "default" : "outline"}
                        onClick={() => toggleEssential.mutate(c)}
                      >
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

        <TabsContent value="rules">
          <RulesTab />
        </TabsContent>

        <TabsContent value="accounts">
          <AccountsTab />
        </TabsContent>

        <TabsContent value="goals">
          <GoalsPanel />
        </TabsContent>

        <TabsContent value="policy">
          <SectionCard
            title="Cash-reserve policy"
            subtitle="Emergency-fund target in months of essential expenses."
          >
            <div className="flex items-end gap-2">
              <div className="space-y-1">
                <Label>Target months</Label>
                <Input
                  type="number"
                  min={0}
                  max={60}
                  step={0.5}
                  placeholder={String(policy.data?.target_months ?? 6)}
                  value={policyMonths}
                  onChange={(e) => setPolicyMonths(e.target.value)}
                  className="w-32"
                />
              </div>
              <Button
                onClick={() => policyMonths && savePolicy.mutate(Number(policyMonths))}
                disabled={!policyMonths}
              >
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
          <SectionCard
            title="Asset allocation targets"
            subtitle="Shares as percentages (must be entered as 0–100)."
          >
            <div className="mb-3 grid gap-2 sm:grid-cols-[1fr_auto_auto_auto]">
              <Input
                placeholder="Target name"
                value={newTarget.name}
                onChange={(e) => setNewTarget((t) => ({ ...t, name: e.target.value }))}
              />
              <select
                className="h-9 rounded-md border border-input bg-transparent px-3 text-sm"
                value={newTarget.asset_class}
                onChange={(e) => setNewTarget((t) => ({ ...t, asset_class: e.target.value }))}
              >
                {["us_equity", "intl_equity", "bonds", "cash", "real_estate", "crypto", "other"].map((c) => (
                  <option key={c} value={c}>
                    {c.replaceAll("_", " ")}
                  </option>
                ))}
              </select>
              <Input
                type="number"
                placeholder="%"
                value={newTarget.target_percent}
                onChange={(e) => setNewTarget((t) => ({ ...t, target_percent: e.target.value }))}
                className="w-24"
              />
              <Button onClick={() => createTarget.mutate()} disabled={!newTarget.target_percent}>
                Add
              </Button>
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

        <TabsContent value="property">
          <PropertyTab />
        </TabsContent>

        <TabsContent value="model">
          <ModelTab />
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

        <TabsContent value="app">
          <PwaTab />
        </TabsContent>

        <TabsContent value="backup">
          <SectionCard
            title="Local backup / export"
            subtitle="Normalized data only — LLM conversations and raw import records included; connector secrets are exported as opaque encrypted blobs."
          >
            <div className="space-y-3">
              <div className="flex items-center gap-2">
                <Button onClick={() => void downloadBackup(false)}>Download JSON backup</Button>
                <span className="text-xs text-muted-foreground">Unencrypted — store securely.</span>
              </div>
              <div className="flex items-center gap-2">
                <Input
                  type="password"
                  placeholder="Passphrase (min 8 chars)"
                  value={exportPass}
                  onChange={(e) => setExportPass(e.target.value)}
                  className="max-w-xs"
                />
                <Button variant="outline" onClick={() => void downloadBackup(true)}>
                  Download encrypted backup
                </Button>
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
