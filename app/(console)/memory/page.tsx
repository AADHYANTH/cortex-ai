"use client";

import { useCallback, useEffect, useState } from "react";
import {
  Brain,
  Check,
  Download,
  GitBranch,
  History,
  Plus,
  RefreshCw,
  ShieldAlert,
  Trash2,
  X,
} from "lucide-react";
import { PageHeader } from "@/components/page-header";
import { Button } from "@/components/ui/button";
import { Card, CardBody } from "@/components/ui/card";
import { EmptyState, ErrorPanel, LoadingPanel } from "@/components/ui/feedback";
import { Input } from "@/components/ui/input";
import { api, apiDelete, apiPost } from "@/lib/api";
import { formatDate } from "@/lib/utils";

type MemoryRecord = {
  id: string;
  category: string;
  title: string;
  content: string;
  origin: string;
  status: string;
  confidence: number;
  importance: number;
  version: number;
  confirmed_count: number;
  updated_at: string;
};

type MemoryConflict = {
  id: string;
  subject: string;
  old_value: string;
  new_value: string;
  kind: string;
  status: string;
};

type MemoryStats = { total: number; by_category: Record<string, number>; pending_conflicts: number };

type ActivityRow = { id: string; action: string; created_at: string; detail: Record<string, unknown> };

const CATEGORY_STYLE: Record<string, string> = {
  explicit: "bg-sky-400/10 text-sky-300",
  project: "bg-emerald-400/10 text-emerald-300",
  conversation: "bg-violet-400/10 text-violet-300",
  research: "bg-amber-400/10 text-amber-300",
  procedural: "bg-rose-400/10 text-rose-300",
};

export default function MemoryPage() {
  const [records, setRecords] = useState<MemoryRecord[] | null>(null);
  const [conflicts, setConflicts] = useState<MemoryConflict[] | null>(null);
  const [stats, setStats] = useState<MemoryStats | null>(null);
  const [activity, setActivity] = useState<ActivityRow[] | null>(null);
  const [category, setCategory] = useState("explicit");
  const [content, setContent] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [historyFor, setHistoryFor] = useState<string | null>(null);
  const [history, setHistory] = useState<{ version: number; content: string; superseded: boolean }[] | null>(null);

  const load = useCallback(async () => {
    const [records, conflicts, stats, activity] = await Promise.all([
      api<MemoryRecord[]>("/memories"),
      api<MemoryConflict[]>("/memories/conflicts"),
      api<MemoryStats>("/memories/stats"),
      api<ActivityRow[]>("/memories/activity"),
    ]);
    setRecords(records);
    setConflicts(conflicts);
    setStats(stats);
    setActivity(activity);
  }, []);

  useEffect(() => {
    load().catch((err: Error) => setError(err.message));
  }, [load]);

  async function add(event: React.FormEvent) {
    event.preventDefault();
    if (!content.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await apiPost("/memories", { content: content.trim(), category, origin: "explicit" });
      setContent("");
      await load();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function forget(id: string) {
    setError(null);
    try {
      await apiDelete(`/memories/${id}`);
      await load();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function resolve(id: string, resolution: string) {
    setError(null);
    try {
      await apiPost(`/memories/conflicts/${id}/resolve`, { resolution });
      await load();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function dismiss(id: string) {
    setError(null);
    try {
      await apiPost(`/memories/conflicts/${id}/dismiss`, {});
      await load();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function showHistory(id: string) {
    if (historyFor === id) {
      setHistoryFor(null);
      setHistory(null);
      return;
    }
    setHistoryFor(id);
    setHistory(null);
    try {
      const data = await api<{ version: number; content: string; superseded: boolean }[]>(
        `/memories/${id}/versions`,
      );
      setHistory(data);
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function exportMemory() {
    try {
      const data = await api<{ filename: string; content: string }>("/memories/export");
      const blob = new Blob([data.content], { type: "text/markdown" });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = data.filename;
      anchor.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError((err as Error).message);
    }
  }

  const pending = (conflicts ?? []).filter((c) => c.status === "pending");

  return (
    <div>
      <PageHeader
        eyebrow="Long-term memory"
        title="Memory"
        description="Structured memory with categories, provenance, conflict handling and full version history. Sensitive content is never stored."
      />

      {stats ? (
        <div className="mb-4 grid grid-cols-2 gap-2 sm:grid-cols-4">
          <Card>
            <CardBody className="py-3">
              <p className="text-[11px] uppercase tracking-wider text-muted">Memories</p>
              <p className="text-xl font-semibold text-ink">{stats.total}</p>
            </CardBody>
          </Card>
          {Object.entries(stats.by_category).slice(0, 3).map(([cat, count]) => (
            <Card key={cat}>
              <CardBody className="py-3">
                <p className="text-[11px] uppercase tracking-wider text-muted">{cat}</p>
                <p className="text-xl font-semibold text-ink">{count}</p>
              </CardBody>
            </Card>
          ))}
        </div>
      ) : null}

      {pending.length > 0 ? (
        <Card className="mb-4 border-amber-400/30">
          <CardBody>
            <div className="mb-2 flex items-center gap-2 text-sm font-semibold text-amber-300">
              <ShieldAlert className="h-4 w-4" /> Conflicts need your decision ({pending.length})
            </div>
            <div className="space-y-3">
              {pending.map((conflict) => (
                <div key={conflict.id} className="rounded-lg border border-line bg-raised/40 p-3 text-sm">
                  <p className="font-medium text-ink">{conflict.subject}</p>
                  <p className="mt-1 text-xs text-muted">
                    Stored: <span className="text-ink/80">{conflict.old_value}</span>
                  </p>
                  <p className="text-xs text-muted">
                    New: <span className="text-amber-200">{conflict.new_value}</span>
                  </p>
                  <div className="mt-2 flex flex-wrap gap-2">
                    <Button size="sm" onClick={() => resolve(conflict.id, "replace")}>
                      <Check className="h-3.5 w-3.5" /> Update to new
                    </Button>
                    <Button size="sm" variant="ghost" onClick={() => resolve(conflict.id, "supersede")}>
                      <GitBranch className="h-3.5 w-3.5" /> Keep both
                    </Button>
                    <Button size="sm" variant="ghost" onClick={() => resolve(conflict.id, "keep_existing")}>
                      Keep stored
                    </Button>
                    <Button size="sm" variant="ghost" onClick={() => dismiss(conflict.id)}>
                      <X className="h-3.5 w-3.5" /> Dismiss
                    </Button>
                  </div>
                </div>
              ))}
            </div>
          </CardBody>
        </Card>
      ) : null}

      <Card className="mb-4">
        <CardBody>
          <form onSubmit={add} className="flex flex-col gap-2 sm:flex-row">
            <select
              value={category}
              onChange={(e) => setCategory(e.target.value)}
              className="rounded-md border border-line bg-canvas px-2 text-sm text-ink"
              aria-label="Memory category"
            >
              {["explicit", "project", "procedural", "conversation", "research"].map((cat) => (
                <option key={cat} value={cat}>
                  {cat}
                </option>
              ))}
            </select>
            <Input
              value={content}
              onChange={(e) => setContent(e.target.value)}
              placeholder="e.g. The team moved from MongoDB to PostgreSQL in November 2026."
              className="flex-1"
            />
            <Button type="submit" disabled={busy || !content.trim()}>
              <Plus className="h-4 w-4" /> Remember
            </Button>
            <Button type="button" variant="ghost" onClick={exportMemory}>
              <Download className="h-4 w-4" /> Export
            </Button>
          </form>
        </CardBody>
      </Card>

      {error ? <ErrorPanel message={error} /> : null}
      {records === null && !error ? <LoadingPanel label="Loading memory" /> : null}

      {records && records.length === 0 ? (
        <EmptyState
          title="No memories yet"
          description="Add facts, preferences and project knowledge. Duplicates are merged, conflicts are surfaced for your decision, and everything keeps its version history."
        />
      ) : null}

      <div className="space-y-2">
        {(records ?? []).map((record) => (
          <Card key={record.id}>
            <CardBody className="flex items-start justify-between gap-3 py-3">
              <div className="flex min-w-0 items-start gap-3">
                <Brain className="mt-0.5 h-4 w-4 shrink-0 text-muted" />
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${CATEGORY_STYLE[record.category] ?? "bg-raised text-muted"}`}>
                      {record.category}
                    </span>
                    <span className="text-[10px] text-muted">
                      v{record.version} · {record.origin} · confirmed {record.confirmed_count}×
                    </span>
                  </div>
                  <p className="mt-1 text-sm leading-relaxed text-ink">{record.content}</p>
                  <p className="mt-1 text-[11px] text-muted">updated {formatDate(record.updated_at)}</p>
                  {historyFor === record.id ? (
                    <div className="mt-2 rounded-md border border-line bg-raised/40 p-2">
                      <p className="mb-1 flex items-center gap-1 text-[11px] font-medium text-muted">
                        <History className="h-3 w-3" /> Version history
                      </p>
                      {history === null ? (
                        <p className="text-[11px] text-muted">Loading…</p>
                      ) : history.length === 0 ? (
                        <p className="text-[11px] text-muted">No versions.</p>
                      ) : (
                        history.map((v) => (
                          <p key={v.version} className="text-[11px] text-muted">
                            v{v.version}
                            {v.superseded ? " (superseded)" : ""}: {v.content.slice(0, 140)}
                          </p>
                        ))
                      )}
                    </div>
                  ) : null}
                </div>
              </div>
              <div className="flex shrink-0 gap-1">
                <Button variant="ghost" size="sm" onClick={() => showHistory(record.id)} className="text-muted hover:text-ink">
                  <History className="h-3.5 w-3.5" />
                </Button>
                <Button variant="ghost" size="sm" onClick={() => forget(record.id)} className="text-muted hover:text-danger">
                  <Trash2 className="h-3.5 w-3.5" />
                </Button>
              </div>
            </CardBody>
          </Card>
        ))}
      </div>

      {activity && activity.length > 0 ? (
        <Card className="mt-4">
          <CardBody>
            <p className="mb-2 flex items-center gap-1.5 text-sm font-semibold text-ink">
              <RefreshCw className="h-4 w-4 text-muted" /> Recent activity
            </p>
            <ul className="space-y-1">
              {activity.slice(0, 10).map((row) => (
                <li key={row.id} className="text-[11px] text-muted">
                  <span className="text-ink/80">{row.action.replace(/_/g, " ")}</span> · {formatDate(row.created_at)}
                </li>
              ))}
            </ul>
          </CardBody>
        </Card>
      ) : null}
    </div>
  );
}
