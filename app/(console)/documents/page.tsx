"use client";

import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import {
  ChevronDown,
  Download,
  FileText,
  RefreshCw,
  Search,
  Trash2,
  Upload,
} from "lucide-react";
import { PageHeader } from "@/components/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody } from "@/components/ui/card";
import { EmptyState, ErrorPanel, LoadingPanel, Spinner } from "@/components/ui/feedback";
import { Input } from "@/components/ui/input";
import { api, apiDelete, apiPost } from "@/lib/api";
import type { Chunk, Document } from "@/lib/types";
import { formatBytes, formatDate, locationLabel } from "@/lib/utils";

function DocumentsView() {
  const params = useSearchParams();
  const focus = params.get("focus");
  const fileRef = useRef<HTMLInputElement>(null);
  const [documents, setDocuments] = useState<Document[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const [filter, setFilter] = useState("");
  const [status, setStatus] = useState("");
  const [expanded, setExpanded] = useState<string | null>(focus);
  const [chunks, setChunks] = useState<Record<string, Chunk[]>>({});
  const [chunkLoading, setChunkLoading] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setError(null);
      const docs = await api<Document[]>("/documents");
      setDocuments(docs);
    } catch (err) {
      setError((err as Error).message);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (focus) setExpanded(focus);
  }, [focus]);

  const visible = useMemo(() => {
    if (!documents) return [];
    const term = filter.trim().toLowerCase();
    return documents.filter((doc) => {
      const matchesTerm =
        !term ||
        doc.title.toLowerCase().includes(term) ||
        doc.original_filename.toLowerCase().includes(term);
      const matchesStatus = !status || doc.status === status;
      return matchesTerm && matchesStatus;
    });
  }, [documents, filter, status]);

  async function upload(event: React.ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    if (!file) return;
    setUploading(true);
    setNotice(null);
    setActionError(null);
    const form = new FormData();
    form.append("file", file);
    try {
      const doc = await api<Document>("/documents", { method: "POST", body: form });
      setNotice(`Indexed "${doc.title}" — ${doc.chunk_count} chunks.`);
      await load();
      setExpanded(doc.id);
      setChunks((prev) => {
        const next = { ...prev };
        delete next[doc.id];
        return next;
      });
    } catch (err) {
      setActionError((err as Error).message);
    } finally {
      setUploading(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  }

  async function toggleChunks(id: string) {
    if (expanded === id) {
      setExpanded(null);
      return;
    }
    setExpanded(id);
    if (chunks[id]) return;
    setChunkLoading(id);
    try {
      const data = await api<Chunk[]>(`/documents/${id}/chunks`);
      setChunks((prev) => ({ ...prev, [id]: data }));
    } catch (err) {
      setActionError((err as Error).message);
    } finally {
      setChunkLoading(null);
    }
  }

  async function reindex(doc: Document) {
    if (!window.confirm(`Rebuild the index for "${doc.title}"? Chunks and embeddings are regenerated.`)) {
      return;
    }
    setBusyId(doc.id);
    setActionError(null);
    try {
      const updated = await apiPost<Document>(`/documents/${doc.id}/reindex`);
      setNotice(`Reindexed "${updated.title}" — ${updated.chunk_count} chunks.`);
      setChunks((prev) => {
        const next = { ...prev };
        delete next[doc.id];
        return next;
      });
      await load();
    } catch (err) {
      setActionError((err as Error).message);
    } finally {
      setBusyId(null);
    }
  }

  async function remove(doc: Document) {
    if (
      !window.confirm(
        `Delete "${doc.title}"? Chunks, embeddings, graph links and the stored file are removed.`,
      )
    ) {
      return;
    }
    setBusyId(doc.id);
    setActionError(null);
    try {
      await apiDelete(`/documents/${doc.id}`);
      setNotice(`Deleted "${doc.title}".`);
      setDocuments((prev) => (prev ? prev.filter((d) => d.id !== doc.id) : prev));
    } catch (err) {
      setActionError((err as Error).message);
    } finally {
      setBusyId(null);
    }
  }

  return (
    <div>
      <PageHeader
        eyebrow="Sources"
        title="Documents"
        description="Approved content only. Every upload is screened for secrets, hashed for dedupe, and chunked with page or line provenance."
        actions={
          <>
            <input
              ref={fileRef}
              type="file"
              className="hidden"
              onChange={upload}
              accept=".md,.markdown,.txt,.pdf,.docx,.json,.yaml,.yml,.toml,.csv,.py,.ts,.tsx,.js,.jsx,.go,.rs,.java,.sql,.log,.rst"
            />
            <Button onClick={() => fileRef.current?.click()} disabled={uploading}>
              {uploading ? <Spinner className="h-4 w-4 text-[#04110e]" /> : <Upload className="h-4 w-4" />}
              {uploading ? "Indexing…" : "Upload document"}
            </Button>
          </>
        }
      />

      {notice ? (
        <div className="mb-4 rounded-lg border border-signal/25 bg-signal/10 px-4 py-2.5 text-xs text-signal">
          {notice}
        </div>
      ) : null}
      {actionError ? (
        <div className="mb-4">
          <ErrorPanel message={actionError} />
        </div>
      ) : null}

      <div className="mb-4 flex flex-col gap-2 sm:flex-row">
        <div className="relative flex-1">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted" />
          <Input
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            placeholder="Filter by title or filename"
            className="pl-9"
          />
        </div>
        <select
          value={status}
          onChange={(e) => setStatus(e.target.value)}
          className="focus-ring h-10 rounded-md border border-line bg-canvas/70 px-3 text-sm text-ink"
        >
          <option value="">All statuses</option>
          <option value="ready">Ready</option>
          <option value="failed">Failed</option>
          <option value="processing">Processing</option>
        </select>
      </div>

      {error ? <ErrorPanel message={error} /> : null}
      {!error && documents === null ? <LoadingPanel label="Loading documents" /> : null}

      {documents && visible.length === 0 ? (
        <EmptyState
          title={documents.length === 0 ? "Nothing indexed yet" : "No documents match"}
          description={
            documents.length === 0
              ? "Upload Markdown, text, PDF, DOCX or source files. Scanned PDFs without a text layer are rejected rather than guessed at."
              : "Adjust the filter or upload another source."
          }
          action={
            documents.length === 0 ? (
              <Button onClick={() => fileRef.current?.click()}>Choose a file</Button>
            ) : undefined
          }
        />
      ) : null}

      <div className="space-y-2">
        {visible.map((doc) => {
          const isOpen = expanded === doc.id;
          return (
            <Card key={doc.id} className={focus === doc.id ? "border-signal/40" : undefined}>
              <CardBody className="py-0">
                <div className="flex flex-col gap-3 py-3.5 sm:flex-row sm:items-center sm:justify-between">
                  <div className="flex min-w-0 items-start gap-3">
                    <FileText className="mt-0.5 h-4 w-4 shrink-0 text-muted" />
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <p className="truncate text-sm font-medium text-ink">{doc.title}</p>
                        <Badge tone={doc.status}>{doc.status}</Badge>
                      </div>
                      <p className="mt-1 truncate text-[11px] text-muted">
                        {doc.original_filename || "deleted original"} · {formatBytes(doc.byte_size)} ·{" "}
                        {doc.chunk_count} chunks · {formatDate(doc.created_at)}
                        {doc.page_count > 1 ? ` · ${doc.page_count} pages` : ""}
                      </p>
                      {doc.error ? (
                        <p className="mt-1 text-[11px] text-danger">{doc.error}</p>
                      ) : null}
                    </div>
                  </div>
                  <div className="flex shrink-0 flex-wrap items-center gap-1">
                    <Button variant="ghost" size="sm" onClick={() => toggleChunks(doc.id)}>
                      <ChevronDown
                        className={`h-3.5 w-3.5 transition-transform ${isOpen ? "rotate-180" : ""}`}
                      />
                      {isOpen ? "Hide chunks" : "Chunks"}
                    </Button>
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => reindex(doc)}
                      disabled={busyId === doc.id}
                    >
                      <RefreshCw className="h-3.5 w-3.5" /> Reindex
                    </Button>
                    <a href={`/api/backend/documents/${doc.id}/export`} download>
                      <Button variant="ghost" size="sm">
                        <Download className="h-3.5 w-3.5" /> Export
                      </Button>
                    </a>
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => remove(doc)}
                      disabled={busyId === doc.id}
                      className="text-muted hover:text-danger"
                    >
                      <Trash2 className="h-3.5 w-3.5" /> Delete
                    </Button>
                  </div>
                </div>

                {isOpen ? (
                  <div className="border-t border-line py-3">
                    {chunkLoading === doc.id ? (
                      <p className="flex items-center gap-2 text-xs text-muted">
                        <Spinner /> Loading chunks…
                      </p>
                    ) : (
                      <div className="max-h-80 space-y-2 overflow-y-auto pr-1">
                        {(chunks[doc.id] ?? []).map((chunk) => (
                          <div
                            key={chunk.id}
                            className="rounded-md border border-line bg-canvas/50 px-3 py-2"
                          >
                            <div className="mb-1 flex items-center justify-between text-[10px] uppercase tracking-wide text-muted">
                              <span>
                                #{chunk.ordinal} · {locationLabel(chunk)}
                              </span>
                              <span className="font-mono normal-case">
                                {chunk.token_count} tok · {chunk.id.slice(0, 8)}
                              </span>
                            </div>
                            <p className="whitespace-pre-wrap text-[12px] leading-relaxed text-[#c2c8d0]">
                              {chunk.content.length > 700
                                ? `${chunk.content.slice(0, 700)}…`
                                : chunk.content}
                            </p>
                          </div>
                        ))}
                        {chunks[doc.id]?.length === 0 ? (
                          <p className="text-xs text-muted">No chunks for this document.</p>
                        ) : null}
                      </div>
                    )}
                  </div>
                ) : null}
              </CardBody>
            </Card>
          );
        })}
      </div>
    </div>
  );
}

export default function DocumentsPage() {
  return (
    <Suspense fallback={<LoadingPanel label="Loading documents" />}>
      <DocumentsView />
    </Suspense>
  );
}
