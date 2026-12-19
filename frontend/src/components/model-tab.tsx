import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError, api } from "@/lib/api";
import { SectionCard } from "@/components/stat-card";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import type {
  ModelDiscovery,
  ModelEndpoint,
  ModelSettings,
  ModelTestResult,
} from "@/lib/types";

const SOURCE_LABEL: Record<string, string> = {
  database: "saved endpoint",
  environment: "environment default",
  mock: "mock replies",
};

const EMPTY_FORM = {
  name: "",
  provider: "openai_compatible",
  base_url: "",
  model: "",
  api_key: "",
  temperature: "0.2",
  timeout_seconds: "120",
};

type FormState = typeof EMPTY_FORM;

function describeError(err: unknown): string {
  if (err instanceof ApiError) return err.message;
  return err instanceof Error ? err.message : "Something went wrong";
}

export function ModelTab() {
  const queryClient = useQueryClient();
  const invalidate = () => void queryClient.invalidateQueries({ queryKey: ["model-settings"] });

  const { data, isLoading } = useQuery({
    queryKey: ["model-settings"],
    queryFn: () => api.get<ModelSettings>("/llm/settings"),
  });

  const [form, setForm] = useState<FormState>(EMPTY_FORM);
  const [editing, setEditing] = useState<ModelEndpoint | null>(null);
  const [models, setModels] = useState<string[]>([]);
  const [note, setNote] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [probe, setProbe] = useState<ModelTestResult | null>(null);

  const provider = data?.providers.find((p) => p.id === form.provider);
  const isOllama = form.provider === "ollama";

  const payload = () => ({
    name: form.name.trim() || form.model.trim() || "Local model",
    provider: form.provider,
    base_url: form.base_url.trim(),
    model: form.model.trim(),
    api_key: form.api_key.trim() || null,
    temperature: Number(form.temperature || 0.2),
    timeout_seconds: Number(form.timeout_seconds || 120),
  });

  const discover = useMutation({
    mutationFn: () =>
      api.post<ModelDiscovery>("/llm/discover-models", {
        provider: form.provider,
        base_url: form.base_url.trim(),
        api_key: form.api_key.trim() || null,
      }),
    onSuccess: (result) => {
      setModels(result.models);
      setNote(
        result.models.length === 0
          ? `The server answered at ${result.base_url} but lists no models yet.`
          : `${result.models.length} model${result.models.length === 1 ? "" : "s"} found at ${result.base_url}.`,
      );
      if (!form.model && result.models.length === 1) {
        setForm((prev) => ({ ...prev, model: result.models[0] }));
      }
    },
    onError: () => {
      // Shown next to the button instead of in the card above: on a phone the
      // "Add a model server" card is the only thing on screen, so a far-away
      // alert made "Find models" look like it did nothing at all.
      setModels([]);
      setNote(null);
    },
  });

  const save = useMutation({
    mutationFn: () =>
      editing
        ? api.patch(`/llm/endpoints/${editing.id}`, payload())
        : api.post("/llm/endpoints", { ...payload(), activate: true }),
    onSuccess: () => {
      setForm(EMPTY_FORM);
      setEditing(null);
      setModels([]);
      setNote(null);
      setError(null);
      invalidate();
    },
    onError: (err) => setError(describeError(err)),
  });

  const activate = useMutation({
    mutationFn: (id: string) => api.post(`/llm/endpoints/${id}/activate`),
    onSuccess: () => {
      setProbe(null);
      invalidate();
    },
    onError: (err) => setError(describeError(err)),
  });

  const remove = useMutation({
    mutationFn: (id: string) => api.del(`/llm/endpoints/${id}`),
    onSuccess: () => {
      setProbe(null);
      invalidate();
    },
    onError: (err) => setError(describeError(err)),
  });

  const test = useMutation({
    mutationFn: (endpointId?: string) =>
      api.post<ModelTestResult>(
        "/llm/test",
        endpointId
          ? { endpoint_id: endpointId }
          : {
              provider: form.provider,
              base_url: form.base_url.trim(),
              model: form.model.trim(),
              api_key: form.api_key.trim() || null,
            },
      ),
    onSuccess: (result) => {
      setError(null);
      setProbe(result);
    },
    onError: (err) => setError(describeError(err)),
  });

  function startEdit(endpoint: ModelEndpoint) {
    setEditing(endpoint);
    setModels([]);
    setNote(null);
    setProbe(null);
    setForm({
      name: endpoint.name,
      provider: endpoint.provider,
      base_url: endpoint.base_url,
      model: endpoint.model,
      api_key: "",
      temperature: String(endpoint.temperature),
      timeout_seconds: String(endpoint.timeout_seconds),
    });
  }

  function cancelEdit() {
    setEditing(null);
    setForm(EMPTY_FORM);
    setModels([]);
    setNote(null);
  }

  if (isLoading || !data) {
    return (
      <SectionCard title="AI model">
        <p className="text-sm text-muted-foreground">Loading…</p>
      </SectionCard>
    );
  }

  const activeLabel = data.active
    ? data.active.name
    : data.mock_mode
      ? "Mock replies"
      : data.config.model;

  return (
    <div className="space-y-4">
      <SectionCard
        title="AI model"
        subtitle="Where the analyst's answers come from."
        action={
          <Button
            variant="outline"
            size="sm"
            onClick={() => test.mutate(data.active?.id)}
            disabled={test.isPending}
          >
            {test.isPending ? "Testing…" : "Test the current model"}
          </Button>
        }
      >
        <div className="space-y-3">
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <span className="font-medium">{activeLabel}</span>
            <Badge variant={data.mock_mode ? "warning" : "secondary"}>
              {SOURCE_LABEL[data.config.source] ?? data.config.source}
            </Badge>
            <span className="text-muted-foreground">
              {data.config.base_url || "no endpoint"} · {data.config.model}
            </span>
          </div>

          {data.mock_mode && (
            <Alert variant="warning">
              <p className="text-sm">
                <span className="font-medium">Mock mode is on.</span> Answers are canned and no
                model is called. Set <code>LLM_MOCK_MODE=false</code> to use a real server.
              </p>
            </Alert>
          )}

          {probe && (
            <Alert variant={probe.ok ? "default" : "warning"}>
              <p className="text-sm">
                {probe.ok
                  ? `Answered in ${probe.latency_ms} ms: “${probe.reply ?? ""}”`
                  : `Not working: ${probe.error ?? "no detail"}`}
              </p>
            </Alert>
          )}

          {error && (
            <Alert variant="warning">
              <p className="text-sm">{error}</p>
            </Alert>
          )}

          <p className="text-xs text-muted-foreground">
            One server for the whole household; only an owner can change it.
          </p>
        </div>
      </SectionCard>

      <SectionCard
        title={editing ? `Edit ${editing.name}` : "Add a model server"}
      >
        <div className="grid gap-3 sm:grid-cols-2">
          <div className="space-y-1">
            <Label htmlFor="model-provider">Provider</Label>
            <Select
              value={form.provider}
              onValueChange={(value) => {
                setForm((prev) => ({ ...prev, provider: value, base_url: "" }));
                setModels([]);
                setNote(null);
              }}
            >
              <SelectTrigger id="model-provider" aria-label="Provider">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {data.providers.map((option) => (
                  <SelectItem key={option.id} value={option.id}>
                    {option.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>

          <div className="space-y-1">
            <Label htmlFor="model-base-url">Base URL</Label>
            <Input
              id="model-base-url"
              placeholder={provider?.hint ?? "http://localhost:1234"}
              value={form.base_url}
              onChange={(e) => {
                setForm((prev) => ({ ...prev, base_url: e.target.value }));
                discover.reset();
              }}
            />
            <p className="text-xs text-muted-foreground">
              {isOllama
                ? "Run `ollama serve`, then `ollama pull qwen2.5:7b` (or any model)."
                : "LM Studio: Developer → Start Server. llama.cpp: `llama-server -m model.gguf`. Unsloth: export a GGUF and serve it the same way."}
            </p>
            {!isOllama && (
              <p className="text-xs text-muted-foreground">
                When Pecunia runs in Docker, `localhost` means the container: a server on the same
                machine is `http://host.docker.internal:&lt;port&gt;/v1`.
              </p>
            )}
          </div>

          <div className="space-y-1">
            <Label htmlFor="model-name">Model</Label>
            <div className="flex gap-2">
              {models.length > 0 ? (
                <Select
                  value={form.model}
                  onValueChange={(value) => setForm((prev) => ({ ...prev, model: value }))}
                >
                  <SelectTrigger id="model-name" aria-label="Model">
                    <SelectValue placeholder="Choose a model" />
                  </SelectTrigger>
                  <SelectContent>
                    {models.map((name) => (
                      <SelectItem key={name} value={name}>
                        {name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              ) : (
                <Input
                  id="model-name"
                  placeholder={isOllama ? "qwen2.5:7b" : "qwen2.5-7b-instruct"}
                  value={form.model}
                  onChange={(e) => setForm((prev) => ({ ...prev, model: e.target.value }))}
                />
              )}
              <Button
                variant="outline"
                onClick={() => discover.mutate()}
                disabled={!form.base_url.trim() || discover.isPending}
              >
                {discover.isPending ? "Looking…" : "Find models"}
              </Button>
            </div>
            {note && <p className="text-xs text-muted-foreground">{note}</p>}
            {discover.isError && (
              <p className="rounded-lg border border-destructive/40 p-3 text-xs text-destructive">
                {describeError(discover.error)}
              </p>
            )}
            {models.length > 0 && (
              <button
                type="button"
                className="text-xs text-muted-foreground underline"
                onClick={() => setModels([])}
              >
                Type the name instead
              </button>
            )}
          </div>

          <div className="space-y-1">
            <Label htmlFor="model-key">API key (optional)</Label>
            <Input
              id="model-key"
              type="password"
              placeholder={editing?.has_api_key ? "unchanged" : "not needed for local servers"}
              value={form.api_key}
              onChange={(e) => setForm((prev) => ({ ...prev, api_key: e.target.value }))}
            />
            <p className="text-xs text-muted-foreground">Encrypted at rest; never sent back to this page.</p>
          </div>

          <div className="space-y-1">
            <Label htmlFor="model-temp">Temperature</Label>
            <Input
              id="model-temp"
              inputMode="decimal"
              value={form.temperature}
              onChange={(e) => setForm((prev) => ({ ...prev, temperature: e.target.value }))}
            />
          </div>

          <div className="space-y-1">
            <Label htmlFor="model-timeout">Timeout (seconds)</Label>
            <Input
              id="model-timeout"
              inputMode="numeric"
              value={form.timeout_seconds}
              onChange={(e) => setForm((prev) => ({ ...prev, timeout_seconds: e.target.value }))}
            />
          </div>

          <div className="space-y-1 sm:col-span-2">
            <Label htmlFor="model-label">Name in the list</Label>
            <Input
              id="model-label"
              placeholder="e.g. Lounge Mac mini"
              value={form.name}
              onChange={(e) => setForm((prev) => ({ ...prev, name: e.target.value }))}
            />
          </div>
        </div>

        <div className="mt-3 flex flex-wrap items-center gap-2">
          <Button
            onClick={() => save.mutate()}
            disabled={save.isPending || !form.base_url.trim() || !form.model.trim()}
          >
            {save.isPending ? "Saving…" : editing ? "Save changes" : "Save and use this model"}
          </Button>
          <Button
            variant="outline"
            onClick={() => test.mutate(undefined)}
            disabled={test.isPending || !form.base_url.trim() || !form.model.trim()}
          >
            Test before saving
          </Button>
          {editing && (
            <Button variant="ghost" onClick={cancelEdit}>
              Cancel
            </Button>
          )}
        </div>
      </SectionCard>

      <SectionCard title="Saved model servers">
        {data.endpoints.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            Nothing saved yet — the analyst is using{" "}
            {data.config.source === "environment" ? "the environment default" : "mock replies"}.
          </p>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Name</TableHead>
                <TableHead>Provider</TableHead>
                <TableHead>Model</TableHead>
                <TableHead>Endpoint</TableHead>
                <TableHead>Status</TableHead>
                <TableHead />
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.endpoints.map((endpoint) => (
                <TableRow key={endpoint.id}>
                  <TableCell className="font-medium">{endpoint.name}</TableCell>
                  <TableCell className="text-muted-foreground">
                    {endpoint.provider === "ollama" ? "Ollama" : "OpenAI-compatible"}
                  </TableCell>
                  <TableCell>{endpoint.model}</TableCell>
                  <TableCell className="text-muted-foreground">{endpoint.base_url}</TableCell>
                  <TableCell>
                    {endpoint.is_active ? (
                      <Badge variant="positive">active</Badge>
                    ) : (
                      <span className="text-xs text-muted-foreground">idle</span>
                    )}
                  </TableCell>
                  <TableCell className="text-right">
                    <div className="flex justify-end gap-2">
                      <Button
                        size="sm"
                        variant={endpoint.is_active ? "ghost" : "outline"}
                        onClick={() => activate.mutate(endpoint.id)}
                        disabled={endpoint.is_active || activate.isPending}
                      >
                        Use
                      </Button>
                      <Button size="sm" variant="ghost" onClick={() => test.mutate(endpoint.id)}>
                        Test
                      </Button>
                      <Button size="sm" variant="ghost" onClick={() => startEdit(endpoint)}>
                        Edit
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => remove.mutate(endpoint.id)}
                        disabled={remove.isPending}
                      >
                        Remove
                      </Button>
                    </div>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}

        {data.config.source !== "mock" && (
          <p className="mt-3 text-xs text-muted-foreground">
            Env default: {data.env_default.base_url || "unset"} · {data.env_default.model}
          </p>
        )}
      </SectionCard>
    </div>
  );
}
