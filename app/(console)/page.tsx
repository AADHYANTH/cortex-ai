"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import {
  ArrowUpRight,
  Boxes,
  FileText,
  Fingerprint,
  MessageSquare,
  Search,
  Share2,
} from "lucide-react";
import { PageHeader } from "@/components/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { EmptyState, ErrorPanel, LoadingPanel } from "@/components/ui/feedback";
import { api } from "@/lib/api";
import type { AuditEntry, Document, Stats } from "@/lib/types";
import { formatBytes, relativeTime } from "@/lib/utils";

export default function OverviewPage() {
  const [stats, setStats] = useState<Stats | null>(null);
  const [documents, setDocuments] = useState<Document[]>([]);
  const [audit, setAudit] = useState<AuditEntry[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");

  useEffect(() => {
    Promise.all([
      api<Stats>("/stats"),
      api<Document[]>("/documents?limit=6"),
      api<AuditEntry[]>("/audit?limit=8"),
    ])
      .then(([s, docs, log]) => {
        setStats(s);
        setDocuments(docs);
        setAudit(log);
      })
      .catch((err: Error) => setError(err.message));
  }, []);

  if (error) return <ErrorPanel message={error} />;
  if (!stats) return <LoadingPanel label="Reading workspace state" />;

  const cards = [
    { label: "Documents", value: stats.documents, icon: FileText, href: "/documents" },
    { label: "Indexed chunks", value: stats.chunks, icon: Boxes, href: "/documents" },
    { label: "Graph entities", value: stats.entities, icon: Share2, href: "/graph" },
    { label: "Conversations", value: stats.conversations, icon: MessageSquare, href: "/chat" },
  ];

  return (
    <div>
      <PageHeader
        eyebrow="Workspace overview"
        title="Knowledge state"
        description="What Cortex has indexed, what it connects, and what changed recently. Answers only come from these sources."
        actions={
          <Link href="/documents">
            <Button variant="secondary">Add source</Button>
          </Link>
        }
      />

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {cards.map((card) => {
          const Icon = card.icon;
          return (
            <Link key={card.label} href={card.href} className="group">
              <Card className="transition-colors group-hover:border-[#333b45]">
                <CardBody className="flex items-start justify-between">
                  <div>
                    <p className="text-[11px] uppercase tracking-[0.16em] text-muted">{card.label}</p>
                    <p className="mt-2 font-mono text-2xl text-ink">{card.value}</p>
                  </div>
                  <Icon className="h-4 w-4 text-muted transition-colors group-hover:text-signal" />
                </CardBody>
              </Card>
            </Link>
          );
        })}
      </div>

      <div className="mt-4 grid gap-4 lg:grid-cols-[1.4fr_1fr]">
        <Card>
          <CardHeader className="flex items-center justify-between">
            <div>
              <p className="text-sm font-medium">Ask across this workspace</p>
              <p className="mt-0.5 text-xs text-muted">
                Hybrid retrieval over {stats.chunks} chunks · citations required
              </p>
            </div>
            <Search className="h-4 w-4 text-muted" />
          </CardHeader>
          <CardBody>
            <form
              onSubmit={(e) => {
                e.preventDefault();
                if (query.trim()) window.location.href = `/chat?q=${encodeURIComponent(query.trim())}`;
              }}
              className="flex flex-col gap-2 sm:flex-row"
            >
              <input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="How does hybrid retrieval fuse vector and keyword ranks?"
                className="focus-ring h-11 flex-1 rounded-md border border-line bg-canvas/70 px-3 text-sm placeholder:text-muted"
              />
              <Button type="submit" disabled={!query.trim()}>
                Ask <ArrowUpRight className="h-4 w-4" />
              </Button>
            </form>
            <div className="mt-4 grid gap-2 text-[11px] text-muted sm:grid-cols-3">
              <span className="flex items-center gap-1.5">
                <Fingerprint className="h-3.5 w-3.5 text-signal/70" /> chunk-level citations
              </span>
              <span className="flex items-center gap-1.5">
                <Boxes className="h-3.5 w-3.5 text-signal/70" /> pgvector + full-text
              </span>
              <span className="flex items-center gap-1.5">
                <FileText className="h-3.5 w-3.5 text-signal/70" /> page &amp; line provenance
              </span>
            </div>
          </CardBody>
        </Card>

        <Card>
          <CardHeader className="flex items-center justify-between">
            <p className="text-sm font-medium">Recent activity</p>
            <Link href="/settings" className="text-[11px] text-muted hover:text-ink">
              Audit log →
            </Link>
          </CardHeader>
          <CardBody className="p-0">
            {audit.length === 0 ? (
              <p className="px-5 py-8 text-center text-xs text-muted">No activity recorded yet.</p>
            ) : (
              <ul className="divide-y divide-line">
                {audit.map((entry) => (
                  <li key={entry.id} className="flex items-center justify-between gap-3 px-5 py-2.5">
                    <div className="min-w-0">
                      <p className="truncate font-mono text-[11px] text-ink">{entry.action}</p>
                      <p className="truncate text-[11px] text-muted">
                        {entry.resource_type}
                        {entry.resource_id ? ` · ${entry.resource_id.slice(0, 8)}` : ""}
                      </p>
                    </div>
                    <span className="shrink-0 text-[11px] text-muted">
                      {relativeTime(entry.created_at)}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </CardBody>
        </Card>
      </div>

      <div className="mt-4 flex items-center justify-between">
        <h2 className="text-sm font-medium">Recent documents</h2>
        <span className="text-[11px] text-muted">
          {formatBytes(stats.storage_bytes)} stored · synced {relativeTime(stats.last_ingested_at)}
        </span>
      </div>
      <div className="mt-3">
        {documents.length === 0 ? (
          <EmptyState
            title="No sources indexed yet"
            description="Upload a Markdown note, a PDF or a code file. Cortex parses it, chunks it with provenance, and makes it searchable."
            action={
              <Link href="/documents">
                <Button>Upload your first document</Button>
              </Link>
            }
          />
        ) : (
          <div className="grid gap-2">
            {documents.map((doc) => (
              <Link key={doc.id} href={`/documents?focus=${doc.id}`}>
                <Card className="transition-colors hover:border-[#333b45]">
                  <CardBody className="flex flex-wrap items-center justify-between gap-3 py-3">
                    <div className="flex min-w-0 items-center gap-3">
                      <FileText className="h-4 w-4 shrink-0 text-muted" />
                      <div className="min-w-0">
                        <p className="truncate text-sm text-ink">{doc.title}</p>
                        <p className="truncate text-[11px] text-muted">
                          {doc.chunk_count} chunks · {formatBytes(doc.byte_size)} ·{" "}
                          {doc.mime_type}
                        </p>
                      </div>
                    </div>
                    <div className="flex items-center gap-3">
                      <span className="text-[11px] text-muted">{relativeTime(doc.created_at)}</span>
                      <Badge tone={doc.status}>{doc.status}</Badge>
                    </div>
                  </CardBody>
                </Card>
              </Link>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
