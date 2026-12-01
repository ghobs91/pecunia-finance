import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "@/lib/api";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { SectionCard } from "@/components/stat-card";
import { fmtMoney } from "@/lib/format";
import type { Account, Property, RealtyCheck, RealtyConfig } from "@/lib/types";

const MORTGAGE_TYPES = new Set(["loan", "mortgage"]);

function sourceLabel(source: string | null): string {
  if (source === "zillow") return "Zillow Zestimate";
  if (source === "redfin") return "Redfin estimate";
  if (source === "manual") return "Manual value";
  return "No value yet";
}

export function PropertyTab() {
  const queryClient = useQueryClient();
  const [apiKey, setApiKey] = useState("");
  const [form, setForm] = useState({
    name: "Home",
    address_line1: "",
    city: "",
    state: "",
    postal_code: "",
    apn: "",
    market_value: "",
    mortgage_account_id: "",
    refresh: true,
  });
  const [message, setMessage] = useState<string | null>(null);

  const properties = useQuery({
    queryKey: ["properties"],
    queryFn: () => api.get<Property[]>("/properties"),
  });
  const accounts = useQuery({ queryKey: ["accounts"], queryFn: () => api.get<Account[]>("/accounts") });
  const realty = useQuery({
    queryKey: ["realty-config"],
    queryFn: () => api.get<RealtyConfig>("/realty/config"),
  });

  const mortgages = (accounts.data ?? []).filter((a) => MORTGAGE_TYPES.has(a.type));
  const invalidate = () => {
    for (const key of ["properties", "overview", "networth-page", "nw-history", "realty-config"]) {
      void queryClient.invalidateQueries({ queryKey: [key] });
    }
    void queryClient.invalidateQueries({ queryKey: ["overview"] });
  };

  const saveRealty = useMutation({
    mutationFn: () => api.put<RealtyConfig>("/realty/config", { api_key: apiKey.trim() }),
    onSuccess: () => {
      setApiKey("");
      setMessage("RealtyAPI key saved. Market value refresh is enabled.");
      invalidate();
    },
  });

  const removeRealty = useMutation({
    mutationFn: () => api.del("/realty/config"),
    onSuccess: () => {
      setMessage("RealtyAPI key removed. Manual property values still work.");
      invalidate();
    },
  });

  const testRealty = useMutation({
    mutationFn: () => api.post<RealtyCheck>("/realty/config/test"),
    onSuccess: (report) => setMessage(report.summary),
  });

  const createProperty = useMutation({
    mutationFn: () =>
      api.post<Property>("/properties", {
        name: form.name,
        address_line1: form.address_line1,
        city: form.city,
        state: form.state,
        postal_code: form.postal_code,
        apn: form.apn || null,
        market_value: form.market_value ? Number(form.market_value) : null,
        mortgage_account_id: form.mortgage_account_id || null,
        refresh: form.refresh && !form.market_value,
      }),
    onSuccess: (property) => {
      setForm({
        name: "Home",
        address_line1: "",
        city: "",
        state: "",
        postal_code: "",
        apn: "",
        market_value: "",
        mortgage_account_id: "",
        refresh: true,
      });
      setMessage(
        property.market_value
          ? `${property.name} added at ${fmtMoney(property.market_value)}.`
          : `${property.name} added. ${property.last_sync_error ?? "Enter a value or add a RealtyAPI key to price it."}`,
      );
      invalidate();
    },
  });

  const updateMortgage = useMutation({
    mutationFn: ({ id, accountId }: { id: string; accountId: string | null }) =>
      api.patch<Property>(`/properties/${id}`, { mortgage_account_id: accountId }),
    onSuccess: () => invalidate(),
  });

  const refreshProperty = useMutation({
    mutationFn: (id: string) => api.post<Property>(`/properties/${id}/refresh`),
    onSuccess: () => invalidate(),
  });

  const deleteProperty = useMutation({
    mutationFn: (id: string) => api.del(`/properties/${id}`),
    onSuccess: () => invalidate(),
  });

  const rows = properties.data ?? [];

  return (
    <div className="space-y-4">
      {message && <Alert>{message}</Alert>}

      <SectionCard
        title="RealtyAPI key"
        subtitle="Market values come from RealtyAPI (realtyapi.io), which reads Zillow and Redfin. One key covers every portal; it is encrypted at rest and never shown again."
      >
        <div className="grid gap-3 sm:grid-cols-2">
          <div className="space-y-1">
            <Label>API key {realty.data?.api_key_present && <Badge variant="positive">set</Badge>}</Label>
            <Input
              type="password"
              autoComplete="off"
              placeholder={realty.data?.api_key_present ? "•••••••• (leave blank to keep)" : "paste your x-realtyapi-key"}
              value={apiKey}
              onChange={(e) => setApiKey(e.target.value)}
            />
          </div>
          <div className="flex items-end">
            <p className="text-xs text-muted-foreground">
              Create a key at{" "}
              <a className="underline" href="https://www.realtyapi.io/dashboard" target="_blank" rel="noreferrer">
                realtyapi.io/dashboard
              </a>
              . Zillow is tried first, Redfin second.
            </p>
          </div>
        </div>
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <Button onClick={() => saveRealty.mutate()} disabled={saveRealty.isPending || !apiKey.trim()}>
            {saveRealty.isPending ? "Saving…" : "Save key"}
          </Button>
          {realty.data?.configured && (
            <Button variant="outline" onClick={() => removeRealty.mutate()} disabled={removeRealty.isPending}>
              Remove key
            </Button>
          )}
          {realty.data?.api_key_present && (
            <Button variant="outline" onClick={() => testRealty.mutate()} disabled={testRealty.isPending}>
              {testRealty.isPending ? "Testing…" : "Test access"}
            </Button>
          )}
          <Badge variant={realty.data?.usable_for_valuation ? "positive" : "warning"}>
            {realty.data?.usable_for_valuation ? "valuations enabled" : "no API key"}
          </Badge>
        </div>
        {saveRealty.error ? <p className="mt-2 text-xs text-negative">{String(saveRealty.error)}</p> : null}
        {removeRealty.error ? <p className="mt-2 text-xs text-negative">{String(removeRealty.error)}</p> : null}
        {testRealty.data && (
          <div className="mt-3 space-y-1 rounded-md border p-2 text-xs">
            {testRealty.data.providers.map((row) => (
              <div key={row.provider} className="flex items-start justify-between gap-3">
                <span className="flex items-center gap-2">
                  <Badge variant={row.ok ? "positive" : "warning"}>{row.ok ? "ok" : row.status_code ?? "error"}</Badge>
                  {row.provider}
                </span>
                <span className="text-right text-muted-foreground">{row.message ?? "reachable"}</span>
              </div>
            ))}
          </div>
        )}
        {testRealty.error ? <p className="mt-2 text-xs text-negative">{String(testRealty.error)}</p> : null}
      </SectionCard>

      <SectionCard title="Properties" subtitle="Equity = market value − the balance of the linked mortgage account.">
        {properties.isLoading ? (
          <p className="text-sm text-muted-foreground">Loading…</p>
        ) : rows.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            No property yet. Add one below and link the loan account that pays for it.
          </p>
        ) : (
          <div className="space-y-3">
            {rows.map((property) => (
              <div key={property.id} className="rounded-lg border p-3">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <div className="font-medium">{property.name}</div>
                    <div className="text-xs text-muted-foreground">{property.address}</div>
                  </div>
                  <div className="text-right">
                    <div className="text-lg font-semibold tabular-nums">{fmtMoney(property.equity)}</div>
                    <div className="text-xs text-muted-foreground">equity</div>
                  </div>
                </div>

                <div className="mt-3 grid gap-3 sm:grid-cols-3">
                  <div>
                    <div className="text-xs text-muted-foreground">Market value</div>
                    <div className="tabular-nums">{fmtMoney(property.market_value)}</div>
                    <div className="text-xs text-muted-foreground">
                      {sourceLabel(property.market_value_source)}
                      {property.market_value_as_of ? ` · ${property.market_value_as_of}` : ""}
                    </div>
                  </div>
                  <div>
                    <div className="text-xs text-muted-foreground">Mortgage balance</div>
                    <div className="tabular-nums">{fmtMoney(property.mortgage_balance)}</div>
                    <div className="text-xs text-muted-foreground">
                      {property.mortgage_account_name ?? "No loan linked"}
                    </div>
                  </div>
                  <div className="space-y-1">
                    <Label htmlFor={`mortgage-${property.id}`}>Mortgage account</Label>
                    <select
                      id={`mortgage-${property.id}`}
                      className="h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm"
                      value={property.mortgage_account_id ?? ""}
                      onChange={(e) =>
                        updateMortgage.mutate({ id: property.id, accountId: e.target.value || null })
                      }
                    >
                      <option value="">Not linked</option>
                      {mortgages.map((account) => (
                        <option key={account.id} value={account.id}>
                          {account.name} ({fmtMoney(account.current_balance)})
                        </option>
                      ))}
                    </select>
                  </div>
                </div>

                {property.last_sync_error && (
                  <p className="mt-2 text-xs text-negative">Last refresh failed: {property.last_sync_error}</p>
                )}

                <div className="mt-3 flex flex-wrap gap-2">
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => refreshProperty.mutate(property.id)}
                    disabled={refreshProperty.isPending || !realty.data?.usable_for_valuation}
                  >
                    {refreshProperty.isPending ? "Refreshing…" : "Refresh market value"}
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => deleteProperty.mutate(property.id)}
                    disabled={deleteProperty.isPending}
                  >
                    Delete
                  </Button>
                </div>
              </div>
            ))}
          </div>
        )}
        {updateMortgage.error ? <p className="mt-2 text-xs text-negative">{String(updateMortgage.error)}</p> : null}
        {refreshProperty.error ? <p className="mt-2 text-xs text-negative">{String(refreshProperty.error)}</p> : null}
        {deleteProperty.error ? <p className="mt-2 text-xs text-negative">{String(deleteProperty.error)}</p> : null}
      </SectionCard>

      <SectionCard title="Add a property">
        <div className="grid gap-3 sm:grid-cols-2">
          <div className="space-y-1">
            <Label htmlFor="property-name">Name</Label>
            <Input id="property-name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
          </div>
          <div className="space-y-1">
            <Label htmlFor="property-street">Street address</Label>
            <Input
              id="property-street"
              placeholder="1 Main St"
              value={form.address_line1}
              onChange={(e) => setForm({ ...form, address_line1: e.target.value })}
            />
          </div>
          <div className="space-y-1">
            <Label htmlFor="property-city">City</Label>
            <Input id="property-city" value={form.city} onChange={(e) => setForm({ ...form, city: e.target.value })} />
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div className="space-y-1">
              <Label htmlFor="property-state">State</Label>
              <Input id="property-state" placeholder="IL" value={form.state} onChange={(e) => setForm({ ...form, state: e.target.value })} />
            </div>
            <div className="space-y-1">
              <Label htmlFor="property-zip">ZIP</Label>
              <Input id="property-zip" placeholder="62701" value={form.postal_code} onChange={(e) => setForm({ ...form, postal_code: e.target.value })} />
            </div>
          </div>
          <div className="space-y-1">
            <Label htmlFor="property-apn">APN / parcel number (optional)</Label>
            <Input id="property-apn" value={form.apn} onChange={(e) => setForm({ ...form, apn: e.target.value })} />
          </div>
          <div className="space-y-1">
            <Label htmlFor="property-market-value">Market value (optional — otherwise fetched from RealtyAPI)</Label>
            <Input
              id="property-market-value"
              type="number"
              min={0}
              placeholder="500000"
              value={form.market_value}
              onChange={(e) => setForm({ ...form, market_value: e.target.value })}
            />
          </div>
          <div className="space-y-1 sm:col-span-2">
            <Label htmlFor="property-mortgage">Mortgage account</Label>
            <select
              id="property-mortgage"
              className="h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm"
              value={form.mortgage_account_id}
              onChange={(e) => setForm({ ...form, mortgage_account_id: e.target.value })}
            >
              <option value="">Not linked</option>
              {mortgages.map((account) => (
                <option key={account.id} value={account.id}>
                  {account.name} ({fmtMoney(account.current_balance)})
                </option>
              ))}
            </select>
            {mortgages.length === 0 && (
              <p className="text-xs text-muted-foreground">
                No loan or mortgage account exists yet. Import or add the mortgage account first.
              </p>
            )}
          </div>
        </div>
        <div className="mt-3 flex items-center gap-2">
          <Button
            onClick={() => createProperty.mutate()}
            disabled={
              createProperty.isPending ||
              !form.name.trim() ||
              !form.address_line1.trim() ||
              !form.city.trim() ||
              !form.state.trim() ||
              !form.postal_code.trim()
            }
          >
            {createProperty.isPending ? "Adding…" : "Add property"}
          </Button>
          <span className="text-xs text-muted-foreground">
            Leave the value blank to price it from Zillow (fallback Redfin) via your RealtyAPI key.
          </span>
        </div>
        {createProperty.error ? <p className="mt-2 text-xs text-negative">{String(createProperty.error)}</p> : null}
      </SectionCard>
    </div>
  );
}
