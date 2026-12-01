import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { SectionCard } from "@/components/stat-card";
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
    mutationFn: (text: string) =>
      api.post<ChatResponse>("/llm/chat", { message: text, conversation_id: conversationId }),
    onSuccess: (resp) => {
      setMessages((m) => [...m, { role: "assistant", content: resp.reply }]);
      setConversationId(resp.conversation_id);
    },
  });

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!input.trim() || send.isPending) return;
    setMessages((m) => [...m, { role: "user", content: input }]);
    setInput("");
    send.mutate(input);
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
          <SectionCard title="What the assistant can do" subtitle="Read-only tool gateway">
            <ul className="list-inside list-disc space-y-1 text-sm text-muted-foreground">
              <li>Household overview & net worth</li>
              <li>Cash-flow and savings rate</li>
              <li>Spending by category / merchant</li>
              <li>Category changes vs prior periods</li>
              <li>Recurring expense detection</li>
              <li>Cash-reserve status & allocation</li>
              <li>Asset allocation & drift</li>
              <li>Data-quality status</li>
            </ul>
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
