"use client";

import { Suspense, useCallback, useEffect, useRef, useState } from "react";

export const dynamic = "force-dynamic";
import { useSearchParams } from "next/navigation";
import { MessageSquare, Plus, Send, Trash2 } from "lucide-react";
import { Markdown } from "@/components/markdown";
import { PageHeader } from "@/components/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody } from "@/components/ui/card";
import { ErrorPanel, LoadingPanel, Spinner } from "@/components/ui/feedback";
import { Textarea } from "@/components/ui/input";
import { api, apiDelete } from "@/lib/api";
import type { Citation, Conversation, Message } from "@/lib/types";
import { locationLabel, relativeTime } from "@/lib/utils";

type Plan = {
  intent?: string;
  expansions?: string[];
  followup?: boolean;
  rewrite?: string | null;
};

type Turn = Pick<Message, "id" | "role" | "content" | "citations" | "mode"> & {
  degraded_reason?: string | null;
  latency_ms?: number;
  insufficient?: boolean;
  audit?: {
    unsupported_rate?: number;
    unsupported_sentences?: string[];
    invalid_markers?: number[];
  };
  plan?: Plan;
  status?: "streaming" | "done" | "error";
};

type StreamEvent = { event: string; data: Record<string, unknown> };

function modeLabel(turn: Turn) {
  if (turn.insufficient) return "refused";
  switch (turn.mode) {
    case "llm":
      return "generated";
    case "extractive_fallback":
      return "cited extract";
    case "insufficient":
      return "refused";
    default:
      return "extractive";
  }
}

function ChatView() {
  const params = useSearchParams();
  const initialQuestion = params.get("q") ?? "";
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(false);
  const [phase, setPhase] = useState("");
  const [loadingHistory, setLoadingHistory] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const bottomRef = useRef<HTMLDivElement>(null);
  const bootstrapped = useRef(false);

  const loadConversations = useCallback(async () => {
    try {
      setConversations(await api<Conversation[]>("/conversations"));
    } catch (err) {
      setError((err as Error).message);
    }
  }, []);

  const updateTurn = useCallback((id: string, patch: Partial<Turn>) => {
    setTurns((prev) => prev.map((turn) => (turn.id === id ? { ...turn, ...patch } : turn)));
  }, []);

  const ask = useCallback(
    async (text: string, conversationId: string | null) => {
      if (!text.trim() || busy) return;
      setBusy(true);
      setError(null);
      setPhase("Retrieving passages…");
      const userId = `user-${Date.now()}`;
      const assistantId = `assistant-${Date.now()}`;
      setTurns((prev) => [
        ...prev,
        { id: userId, role: "user", content: text.trim(), citations: [], mode: "user" },
        {
          id: assistantId,
          role: "assistant",
          content: "",
          citations: [],
          mode: "pending",
          status: "streaming",
        },
      ]);

      const apply = (event: StreamEvent) => {
        const data = event.data;
        if (event.event === "plan") {
          const retrieval = (data.retrieval ?? {}) as {
            sufficient?: boolean;
            coverage?: number;
            mode?: string;
            reason?: string;
          };
          updateTurn(assistantId, { plan: (data.plan ?? {}) as Plan });
          setPhase(
            retrieval.sufficient === false
              ? "Evidence is too weak to answer — refusing instead of guessing…"
              : `Retrieved evidence (${Math.round((retrieval.coverage ?? 0) * 100)}% term coverage)…`,
          );
        } else if (event.event === "sources") {
          updateTurn(assistantId, { citations: (data.sources ?? []) as Citation[] });
          setPhase("Writing a cited answer…");
        } else if (event.event === "token") {
          const chunk = String(data.text ?? "");
          setTurns((prev) =>
            prev.map((turn) =>
              turn.id === assistantId ? { ...turn, content: turn.content + chunk } : turn,
            ),
          );
        } else if (event.event === "replace") {
          updateTurn(assistantId, { content: String(data.text ?? "") });
        } else if (event.event === "done") {
          const audit = (data.audit ?? {}) as Turn["audit"];
          updateTurn(assistantId, {
            id: String(data.message_id ?? assistantId),
            content: String(data.answer ?? ""),
            citations: (data.citations ?? []) as Citation[],
            mode: String(data.mode ?? "extractive"),
            insufficient: Boolean(data.insufficient),
            audit,
            plan: (data.plan ?? {}) as Plan,
            degraded_reason: data.note ? String(data.note) : null,
            latency_ms: Number(data.latency_ms ?? 0),
            status: "done",
          });
          if (data.conversation_id) setActiveId(String(data.conversation_id));
        } else if (event.event === "error") {
          updateTurn(assistantId, { status: "error", content: "" });
          setError(String(data.detail ?? "The answer failed."));
        }
      };

      try {
        const response = await fetch("/api/backend/chat/stream", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            question: text.trim(),
            conversation_id: conversationId,
            limit: 8,
            rerank: "lexical",
          }),
        });
        if (response.status === 401) {
          window.location.href = "/login";
          return;
        }
        if (!response.ok || !response.body) {
          let detail = `Request failed (${response.status})`;
          try {
            const body = await response.json();
            if (typeof body?.detail === "string") detail = body.detail;
          } catch {
            /* non-JSON error */
          }
          throw new Error(detail);
        }
        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";
        for (;;) {
          const { done, value } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          let index = buffer.indexOf("\n\n");
          while (index >= 0) {
            const raw = buffer.slice(0, index);
            buffer = buffer.slice(index + 2);
            let eventName = "message";
            let payload = "";
            for (const line of raw.split("\n")) {
              if (line.startsWith("event: ")) eventName = line.slice(7).trim();
              else if (line.startsWith("data: ")) payload += line.slice(6);
            }
            if (payload) {
              try {
                apply({ event: eventName, data: JSON.parse(payload) });
              } catch {
                /* ignore malformed event */
              }
            }
            index = buffer.indexOf("\n\n");
          }
        }
        void loadConversations();
      } catch (err) {
        setError((err as Error).message);
        setTurns((prev) => prev.filter((turn) => turn.id !== assistantId));
      } finally {
        setBusy(false);
        setPhase("");
      }
    },
    [busy, loadConversations, updateTurn],
  );

  useEffect(() => {
    void loadConversations();
  }, [loadConversations]);

  useEffect(() => {
    if (bootstrapped.current) return;
    bootstrapped.current = true;
    if (initialQuestion) {
      setQuestion("");
      void ask(initialQuestion, null);
    }
  }, [ask, initialQuestion]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [turns, busy]);

  async function openConversation(id: string) {
    setActiveId(id);
    setLoadingHistory(true);
    setError(null);
    try {
      const messages = await api<Message[]>(`/conversations/${id}/messages`);
      setTurns(
        messages.map((message) => ({
          id: message.id,
          role: message.role,
          content: message.content,
          citations: message.citations,
          mode: message.mode,
          status: "done",
        })),
      );
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setLoadingHistory(false);
    }
  }

  function newConversation() {
    setActiveId(null);
    setTurns([]);
    setError(null);
  }

  async function removeConversation(id: string) {
    if (!window.confirm("Delete this conversation and its messages?")) return;
    try {
      await apiDelete(`/conversations/${id}`);
      setConversations((prev) => prev.filter((c) => c.id !== id));
      if (activeId === id) newConversation();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  const latest = [...turns].reverse().find((turn) => turn.role === "assistant" && turn.status !== "streaming");

  return (
    <div>
      <PageHeader
        eyebrow="Evidence-first answers"
        title="Ask Cortex"
        description="Answers stream from retrieved passages, and every citation is validated against the evidence that produced it. Invalid markers are discarded, never shown."
        actions={
          <Button variant="secondary" onClick={newConversation}>
            <Plus className="h-4 w-4" /> New question
          </Button>
        }
      />

      <div className="grid gap-4 lg:grid-cols-[250px_1fr]">
        <div className="hidden lg:block">
          <Card className="sticky top-6">
            <CardBody className="px-2 py-2">
              <p className="px-2 pb-2 text-[10px] uppercase tracking-[0.18em] text-muted">
                Conversations
              </p>
              {conversations.length === 0 ? (
                <p className="px-2 pb-2 text-[11px] text-muted">No conversations yet.</p>
              ) : (
                <ul className="space-y-0.5">
                  {conversations.map((conversation) => (
                    <li key={conversation.id} className="group flex items-center">
                      <button
                        onClick={() => openConversation(conversation.id)}
                        className={`focus-ring flex-1 rounded-md px-2 py-1.5 text-left text-[12px] ${
                          activeId === conversation.id
                            ? "bg-raised text-ink"
                            : "text-muted hover:bg-raised/60 hover:text-ink"
                        }`}
                      >
                        <span className="flex items-baseline gap-2">
                          <span className="min-w-0 flex-1 truncate">{conversation.title}</span>
                          <span className="shrink-0 text-[10px] text-muted">
                            {relativeTime(conversation.updated_at)}
                          </span>
                        </span>
                      </button>
                      <button
                        onClick={() => removeConversation(conversation.id)}
                        aria-label="Delete conversation"
                        className="ml-1 rounded p-1 text-muted opacity-0 transition-opacity hover:text-danger group-hover:opacity-100"
                      >
                        <Trash2 className="h-3 w-3" />
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </CardBody>
          </Card>
        </div>

        <div className="min-w-0">
          <Card className="flex min-h-[540px] flex-col">
            <div className="flex-1 space-y-4 overflow-y-auto px-4 py-5 sm:px-6">
              {loadingHistory ? <LoadingPanel label="Loading conversation" /> : null}
              {!loadingHistory && turns.length === 0 ? (
                <div className="mx-auto max-w-lg py-10 text-center">
                  <span className="mx-auto mb-4 flex h-10 w-10 items-center justify-center rounded-lg border border-line bg-raised">
                    <MessageSquare className="h-4 w-4 text-signal" />
                  </span>
                  <h2 className="text-sm font-medium">Ask a question about your sources</h2>
                  <p className="mt-1.5 text-xs leading-relaxed text-muted">
                    Every answer includes the chunk, document and page or line range it came
                    from. When the evidence is insufficient Cortex says so instead of guessing.
                  </p>
                  <div className="mt-4 flex flex-wrap justify-center gap-2">
                    {[
                      "How does hybrid retrieval combine vector and keyword ranks?",
                      "What does the security model say about tokens?",
                      "How are citations validated?",
                    ].map((sample) => (
                      <button
                        key={sample}
                        onClick={() => void ask(sample, null)}
                        className="focus-ring rounded-full border border-line px-3 py-1.5 text-[11px] text-muted transition-colors hover:border-signal/40 hover:text-ink"
                      >
                        {sample}
                      </button>
                    ))}
                  </div>
                </div>
              ) : null}

              {turns.map((turn) =>
                turn.role === "user" ? (
                  <div key={turn.id} className="flex justify-end">
                    <div className="max-w-[85%] rounded-lg rounded-br-sm bg-raised px-4 py-2.5 text-sm text-ink">
                      {turn.content}
                    </div>
                  </div>
                ) : (
                  <div key={turn.id} className="max-w-3xl">
                    <div className="mb-2 flex flex-wrap items-center gap-2">
                      <span className="flex h-5 w-5 items-center justify-center rounded border border-signal/30 bg-signal/10">
                        <span className="h-1 w-1 rounded-full bg-signal" />
                      </span>
                      <span className="text-[11px] font-medium text-muted">Cortex</span>
                      {turn.status === "streaming" ? (
                        <Badge tone="neutral">streaming</Badge>
                      ) : (
                        <Badge tone={turn.insufficient ? "neutral" : "ready"}>{modeLabel(turn)}</Badge>
                      )}
                      {turn.plan?.intent ? (
                        <span className="rounded bg-panel px-1.5 py-0.5 font-mono text-[10px] text-muted">
                          {turn.plan.intent}
                          {turn.plan.followup ? " · follow-up" : ""}
                        </span>
                      ) : null}
                      {turn.latency_ms ? (
                        <span className="font-mono text-[10px] text-muted">
                          {turn.latency_ms} ms
                        </span>
                      ) : null}
                    </div>
                    <div className="rounded-lg border border-line bg-canvas/40 px-4 py-3">
                      {turn.content ? (
                        <Markdown content={turn.content} />
                      ) : turn.status === "streaming" ? (
                        <span className="inline-block h-3 w-2 animate-pulse bg-signal/60" />
                      ) : null}
                    </div>
                    {turn.degraded_reason ? (
                      <p className="mt-2 rounded-md border border-amber/25 bg-amber/10 px-3 py-2 text-[11px] text-amber">
                        {turn.degraded_reason}
                      </p>
                    ) : null}
                    {turn.audit && (turn.audit.unsupported_sentences?.length ?? 0) > 0 ? (
                      <p className="mt-2 rounded-md border border-amber/25 bg-amber/10 px-3 py-2 text-[11px] text-amber">
                        {turn.audit.unsupported_sentences!.length} sentence(s) in this answer
                        had no valid citation and are reported as unsupported claims.
                      </p>
                    ) : null}
                    {turn.citations.length ? (
                      <div className="mt-2 grid gap-1.5 sm:grid-cols-2">
                        {turn.citations.map((citation) => (
                          <a
                            key={`${turn.id}-${citation.marker}-${citation.chunk_id}`}
                            href={`/documents?focus=${citation.document_id}`}
                            className="group rounded-md border border-line bg-panel/70 px-3 py-2 transition-colors hover:border-signal/30"
                          >
                            <div className="flex items-center justify-between gap-2">
                              <span className="flex items-center gap-1.5 text-[11px] text-ink">
                                <span className="inline-flex h-4 min-w-4 items-center justify-center rounded bg-signal/15 px-1 text-[9px] font-semibold text-signal">
                                  {citation.marker}
                                </span>
                                <span className="truncate">{citation.document_title}</span>
                              </span>
                              <span className="shrink-0 font-mono text-[9px] text-muted">
                                {locationLabel(citation)}
                              </span>
                            </div>
                            <p className="mt-1 line-clamp-2 text-[11px] leading-snug text-muted">
                              {citation.snippet}
                            </p>
                          </a>
                        ))}
                      </div>
                    ) : null}
                    {turn.plan?.expansions?.length ? (
                      <p className="mt-1.5 text-[10px] text-muted">
                        query expanded with {turn.plan.expansions.slice(0, 4).join(", ")}
                      </p>
                    ) : null}
                  </div>
                ),
              )}

              {busy ? (
                <div className="flex items-center gap-2 text-xs text-muted">
                  <Spinner /> {phase || "Retrieving passages and validating citations…"}
                </div>
              ) : null}
              <div ref={bottomRef} />
            </div>

            {error ? (
              <div className="px-4 pb-3">
                <ErrorPanel message={error} />
              </div>
            ) : null}

            <div className="border-t border-line p-3 sm:p-4">
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  const text = question;
                  setQuestion("");
                  void ask(text, activeId);
                }}
                className="flex items-end gap-2"
              >
                <Textarea
                  value={question}
                  onChange={(e) => setQuestion(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && !e.shiftKey) {
                      e.preventDefault();
                      const text = question;
                      setQuestion("");
                      void ask(text, activeId);
                    }
                  }}
                  rows={2}
                  placeholder="Ask about your indexed sources… (Enter to send, Shift+Enter for a new line)"
                  className="min-h-[52px] flex-1"
                />
                <Button type="submit" disabled={busy || !question.trim()} className="h-[52px] px-4">
                  <Send className="h-4 w-4" />
                </Button>
              </form>
              <p className="mt-2 text-[10px] text-muted">
                {latest?.citations.length
                  ? `${latest.citations.length} source${latest.citations.length === 1 ? "" : "s"} cited in the last answer`
                  : "No answer is generated without retrieved evidence."}
              </p>
            </div>
          </Card>
        </div>
      </div>
    </div>
  );
}

export default function ChatPage() {
  return (
    <Suspense fallback={<LoadingPanel label="Opening chat" />}>
      <ChatView />
    </Suspense>
  );
}
