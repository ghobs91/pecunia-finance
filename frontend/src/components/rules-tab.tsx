import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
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
import type { Category, CategorizationRule, ManagedMerchant, RuleApplyResult, RulePreview } from "@/lib/types";

const NONE = "__none__";

export function RulesTab() {
  const queryClient = useQueryClient();
  const [pattern, setPattern] = useState("");
  const [categoryId, setCategoryId] = useState<string>(NONE);
  const [priority, setPriority] = useState("100");
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [preview, setPreview] = useState<RulePreview | null>(null);
  const [applyResult, setApplyResult] = useState<RuleApplyResult | null>(null);

  const categories = useQuery({ queryKey: ["categories"], queryFn: () => api.get<Category[]>("/categories") });
  const rules = useQuery({ queryKey: ["rules"], queryFn: () => api.get<CategorizationRule[]>("/rules") });
  const merchants = useQuery({ queryKey: ["merchants-manage"], queryFn: () => api.get<ManagedMerchant[]>("/merchants/manage") });

  const usable = (categories.data ?? []).filter((c) => c.kind === "expense" || c.kind === "income");
  const invalidate = (...keys: string[]) => keys.forEach((k) => void queryClient.invalidateQueries({ queryKey: [k] }));

  const runPreview = async (value: string) => {
    setError(null);
    setPreview(null);
    if (!value.trim()) return;
    try {
      setPreview(await api.get<RulePreview>(`/rules/preview?pattern=${encodeURIComponent(value.trim())}`));
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const createRule = async () => {
    setError(null);
    setMessage(null);
    if (categoryId === NONE) {
      setError("Choose the category this rule should assign.");
      return;
    }
    try {
      const rule = await api.post<CategorizationRule>("/rules", {
        description_pattern: pattern.trim(),
        category_id: categoryId,
        priority: Number.parseInt(priority, 10) || 100,
      });
      setMessage(`Rule '${rule.description_pattern}' created. Apply it below to recategorize existing transactions.`);
      setPattern("");
      setPreview(null);
      invalidate("rules");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const patchRule = async (rule: CategorizationRule, body: Record<string, unknown>) => {
    setError(null);
    try {
      await api.patch(`/rules/${rule.id}`, body);
      invalidate("rules");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const deleteRule = async (rule: CategorizationRule) => {
    if (!window.confirm(`Delete the rule for '${rule.description_pattern}'?`)) return;
    setError(null);
    try {
      await api.del(`/rules/${rule.id}`);
      invalidate("rules");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const apply = useMutation({
    mutationFn: (body: { dry_run: boolean; overwrite: boolean }) =>
      api.post<RuleApplyResult>("/rules/apply", body),
    onSuccess: (result) => {
      setApplyResult(result);
      invalidate("rules", "merchants-manage", "transactions", "spending", "overview");
    },
    onError: (err: unknown) => setError(err instanceof Error ? err.message : String(err)),
  });

  const setMerchantCategory = async (merchant: ManagedMerchant, value: string) => {
    setError(null);
    try {
      await api.patch(`/merchants/${merchant.id}`, {
        default_category_id: value === NONE ? null : value,
      });
      invalidate("merchants-manage", "rules");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <>
      <SectionCard
        title="Categorization rules"
        subtitle="Rules match the payee and imported description. Lower priority numbers win, and merchant defaults beat rules."
      >
        <div className="grid items-end gap-2 sm:grid-cols-[1.4fr_1.2fr_6rem_auto_auto]">
          <div className="space-y-1">
            <Label htmlFor="rule-pattern">Match text</Label>
            <Input
              id="rule-pattern"
              value={pattern}
              placeholder="e.g. netflix"
              onChange={(e) => setPattern(e.target.value)}
              onBlur={() => void runPreview(pattern)}
            />
          </div>
          <div className="space-y-1">
            <Label>Category</Label>
            <Select value={categoryId} onValueChange={setCategoryId}>
              <SelectTrigger><SelectValue placeholder="Choose category" /></SelectTrigger>
              <SelectContent>
                <SelectItem value={NONE}>Choose category</SelectItem>
                {usable.map((c) => (
                  <SelectItem key={c.id} value={c.id}>{c.name}</SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div className="space-y-1">
            <Label htmlFor="rule-priority">Priority</Label>
            <Input id="rule-priority" value={priority} onChange={(e) => setPriority(e.target.value)} inputMode="numeric" />
          </div>
          <Button variant="outline" onClick={() => void runPreview(pattern)} disabled={!pattern.trim()}>
            Preview
          </Button>
          <Button onClick={() => void createRule()} disabled={!pattern.trim()}>
            Add rule
          </Button>
        </div>

        {preview && (
          <p className="pt-1 text-xs text-muted-foreground">
            “{preview.pattern}” currently matches <span className="font-medium text-foreground">{preview.matches}</span>{" "}
            uncategorized transaction{preview.matches === 1 ? "" : "s"}
            {preview.examples.length > 0 && (
              <> — latest: {preview.examples.slice(0, 3).map((e) => e.payee).join(", ")}</>
            )}
            .
          </p>
        )}
        {error && <Alert variant="warning">{error}</Alert>}
        {message && <Alert>{message}</Alert>}

        {rules.isLoading ? (
          <p className="text-sm text-muted-foreground">Loading rules…</p>
        ) : (rules.data ?? []).length === 0 ? (
          <p className="text-sm text-muted-foreground">No rules yet. Add one above and it will apply to future imports.</p>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Match text</TableHead>
                <TableHead>Category</TableHead>
                <TableHead className="text-right">Priority</TableHead>
                <TableHead className="text-right">Uncategorized matches</TableHead>
                <TableHead>Status</TableHead>
                <TableHead></TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {(rules.data ?? []).map((rule) => (
                <TableRow key={rule.id}>
                  <TableCell className="font-mono text-xs">{rule.description_pattern}</TableCell>
                  <TableCell>{rule.category_name ?? "—"}</TableCell>
                  <TableCell className="text-right tabular-nums">{rule.priority}</TableCell>
                  <TableCell className="text-right tabular-nums">{rule.match_count}</TableCell>
                  <TableCell>
                    <Badge variant={rule.is_active ? "positive" : "secondary"}>
                      {rule.is_active ? "active" : "paused"}
                    </Badge>
                  </TableCell>
                  <TableCell className="text-right">
                    <Button variant="ghost" size="sm" onClick={() => void patchRule(rule, { is_active: !rule.is_active })}>
                      {rule.is_active ? "Pause" : "Resume"}
                    </Button>
                    <Button variant="ghost" size="sm" onClick={() => void deleteRule(rule)}>
                      Delete
                    </Button>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}

        <div className="mt-2 flex flex-wrap items-center gap-2 border-t pt-4">
          <Button variant="outline" disabled={apply.isPending} onClick={() => apply.mutate({ dry_run: true, overwrite: false })}>
            Preview changes
          </Button>
          <Button disabled={apply.isPending} onClick={() => apply.mutate({ dry_run: false, overwrite: false })}>
            Apply to uncategorized
          </Button>
          <Button
            variant="outline"
            disabled={apply.isPending}
            onClick={() => {
              if (window.confirm("Also recategorize transactions that an import guessed or a previous rule set? Manual edits are never overwritten.")) {
                apply.mutate({ dry_run: false, overwrite: true });
              }
            }}
          >
            Re-apply, overwriting imported guesses
          </Button>
          <span className="text-xs text-muted-foreground">Manual category edits are always left alone.</span>
        </div>

        {applyResult && (
          <div className="space-y-2 pt-1">
            <p className="text-sm">
              {applyResult.dry_run
                ? `Preview: ${applyResult.matched} of ${applyResult.evaluated} uncategorized transactions would change.`
                : `Applied: ${applyResult.matched} of ${applyResult.evaluated} uncategorized transactions recategorized.`}
            </p>
            {Object.keys(applyResult.per_rule).length > 0 && (
              <p className="text-xs text-muted-foreground">
                {Object.entries(applyResult.per_rule)
                  .map(([key, count]) => `${key === "merchant" ? "merchant default" : key.slice(0, 8)}: ${count}`)
                  .join(" · ")}
              </p>
            )}
            {applyResult.sample.length > 0 && (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Date</TableHead>
                    <TableHead>Payee</TableHead>
                    <TableHead className="text-right">Amount</TableHead>
                    <TableHead>Would become</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {applyResult.sample.map((row) => (
                    <TableRow key={row.transaction_id}>
                      <TableCell className="whitespace-nowrap">{row.posted_date}</TableCell>
                      <TableCell>{row.payee ?? "—"}</TableCell>
                      <TableCell data-money className="text-right tabular-nums">{fmtMoney(row.amount)}</TableCell>
                      <TableCell>{row.category}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </div>
        )}
      </SectionCard>

      <SectionCard
        title="Merchants"
        subtitle="A merchant default category always beats a text rule."
      >
        {merchants.isLoading ? (
          <p className="text-sm text-muted-foreground">Loading merchants…</p>
        ) : (merchants.data ?? []).length === 0 ? (
          <p className="text-sm text-muted-foreground">No merchants yet — they appear as imports recognize them.</p>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Merchant</TableHead>
                <TableHead className="text-right">Transactions</TableHead>
                <TableHead>Default category</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {(merchants.data ?? []).map((merchant) => (
                <TableRow key={merchant.id}>
                  <TableCell>
                    {merchant.name}
                    {merchant.exclude_from_reports && <Badge variant="secondary" className="ml-1">excluded</Badge>}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">{merchant.transaction_count}</TableCell>
                  <TableCell>
                    <Select
                      value={merchant.default_category_id ?? NONE}
                      onValueChange={(value) => void setMerchantCategory(merchant, value)}
                    >
                      <SelectTrigger className="w-56"><SelectValue /></SelectTrigger>
                      <SelectContent>
                        <SelectItem value={NONE}>No default</SelectItem>
                        {usable.map((c) => (
                          <SelectItem key={c.id} value={c.id}>{c.name}</SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </SectionCard>
    </>
  );
}
