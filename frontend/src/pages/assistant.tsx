import { useEffect, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { useMutation, useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import type { AskContext } from "@/lib/ask";
import { SectionCard } from "@/components/stat-card";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import type { ChatResponse, ModelSettings } from "@/lib/types";
import { PageHeader } from "@/components/page-header";

export default function AssistantPage() {
  const [messages, setMessages] = useState<{ role: "user" | "assistant"; content: string }[]>([]);
  const [input, setInput] = useState("");
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [llmStatus, setLlmStatus] = useState<{ reachable: boolean; detail?: string } | null>(null);
  const [context, setContext] = useState<AskContext | null>(null);
  const location = useLocation();
  const navigate = useNavigate();
  const autoSent = useRef(false);
  const { data: model } = useQuery({
    queryKey: ["model-settings"],
    queryFn: () => api.get<ModelSettings>("/llm/settings"),
  });
  const bottomRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    api
      .get<{ reachable: boolean; detail?: string }>("/health/llm")
      .then(setLlmStatus)
      .catch(() => setLlmStatus({ reachable: false, detail: "probe failed" }));
  }, []);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  const send = useMutation({
    mutationFn: (args: { text: string; context: AskContext | null }) =>
      api.post<ChatResponse>("/llm/chat", {
        message: args.text,
        conversation_id: conversationId,
        context: args.context
          ? { type: args.context.type, id: args.context.id, title: args.context.title, facts: args.context.facts }
          : null,
      }),
    onSuccess: (resp) => {
      setMessages((m) => [...m, { role: "assistant", content: resp.reply }]);
      setConversationId(resp.conversation_id);
    },
  });

  // A contextual "Ask about this" click arrives here with a structured ask.
  useEffect(() => {
    const ask = (location.state as { ask?: AskContext } | null)?.ask;
    if (!ask || autoSent.current) return;
    autoSent.current = true;
    setContext(ask);
    setMessages((m) => [...m, { role: "user", content: ask.prompt }]);
    send.mutate({ text: ask.prompt, context: ask });
    navigate(location.pathname, { replace: true, state: null });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [location.state]);

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!input.trim() || send.isPending) return;
    const text = input;
    setMessages((m) => [...m, { role: "user", content: text }]);
    setInput("");
    send.mutate({ text, context });
  };

  return (
    <>
      <PageHeader
        section="Tools"
        title="Financial analyst"
        description={
          <>
          Your own model with read-only tool access to the deterministic analytics. It cannot change data or act
          on accounts.{" "}
          {model &&
            (model.mock_mode ? (
              <span className="text-muted-foreground">Mock mode: canned answers, no model is called.</span>
            ) : (
              <span>
                Answering with <span className="font-medium">{model.config.model}</span> at{" "}
                {model.config.base_url}.
              </span>
            ))}{" "}
          {llmStatus &&
            (llmStatus.reachable ? (
              <span className="text-positive">Server reachable.</span>
            ) : (
              <span className="text-negative">
                Server not reachable{llmStatus.detail ? ` (${llmStatus.detail})` : ""} — start it in Settings → AI
                model.
              </span>
            ))}
          </>
        }
      />

      {context && (
        <Alert className="mb-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span>
              Asking about <span className="font-medium">{context.title}</span>{" "}
              <span className="text-muted-foreground">({context.type})</span>
            </span>
            <Button variant="ghost" size="sm" onClick={() => setContext(null)}>
              Remove context
            </Button>
          </div>
        </Alert>
      )}

      <div className="grid gap-4 lg:grid-cols-3">
        <SectionCard title="Chat" className="lg:col-span-2">
          <div className="flex h-[480px] flex-col">
            <div className="flex-1 space-y-3 overflow-y-auto pr-2">
              {messages.length === 0 && (
                <div className="text-sm text-muted-foreground">
                  Try: “What did we spend on groceries over the last 3 months and how does that compare with the
                  previous period?” — the assistant calls the analytics tools before answering.
                </div>
              )}
              {messages.map((m, i) => (
                <div
                  key={i}
                  className={`max-w-[85%] rounded-lg border p-3 text-sm ${m.role === "user" ? "ml-auto bg-primary text-primary-foreground" : "bg-muted/50"}`}
                >
                  <div className="whitespace-pre-wrap">{m.content}</div>
                </div>
              ))}
              {send.isPending && <Skeleton className="h-10 w-2/3" />}
              <div ref={bottomRef} />
            </div>
            <form onSubmit={submit} className="mt-3 flex gap-2">
              <Input
                value={input}
                onChange={(e) => setInput(e.target.value)}
                placeholder="Ask about your household finances…"
                disabled={send.isPending}
              />
              <Button type="submit" disabled={send.isPending || !input.trim()}>
                Send
              </Button>
            </form>
          </div>
        </SectionCard>

        <div className="space-y-4">
          <SectionCard title="What the assistant can do">
            <p className="text-sm text-muted-foreground">
              Net worth, cash flow, spending by category or merchant, recurring costs, reserves,
              allocation and data quality — read-only, never writes.
            </p>
          </SectionCard>
          <SectionCard title="Guardrails">
            <ul className="list-inside list-disc space-y-1 text-sm text-muted-foreground">
              <li>No database or shell access</li>
              <li>Must call tools before asserting facts</li>
              <li>No fabrication, trades, or transfers</li>
              <li>Every tool call is audit-logged</li>
              <li>Never claims live data beyond the newest import</li>
            </ul>
          </SectionCard>
        </div>
      </div>
    </>
  );
}
