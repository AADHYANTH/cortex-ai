"use client";

import { useEffect, useState } from "react";
import { Database, FileClock, LogOut, ShieldCheck } from "lucide-react";
import { PageHeader } from "@/components/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { ErrorPanel, LoadingPanel } from "@/components/ui/feedback";
import { api } from "@/lib/api";
import type { AuditEntry, User } from "@/lib/types";
import { formatDate, formatTime } from "@/lib/utils";

type Source = {
  id: string;
  kind: string;
  name: string;
  is_approved: boolean;
  config: Record<string, unknown>;
  last_synced_at: string | null;
};

type Job = {
  id: string;
  kind: string;
  status: string;
  result: Record<string, unknown>;
  error: string | null;
  created_at: string;
};

export default function SettingsPage() {
  const [user, setUser] = useState<User | null>(null);
  const [sources, setSources] = useState<Source[]>([]);
  const [audit, setAudit] = useState<AuditEntry[]>([]);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    Promise.all([
      api<User>("/auth/me"),
      api<Source[]>("/sources"),
      api<AuditEntry[]>("/audit?limit=60"),
      api<Job[]>("/jobs?limit=10"),
    ])
      .then(([u, s, a, j]) => {
        setUser(u);
        setSources(s);
        setAudit(a);
        setJobs(j);
      })
      .catch((err: Error) => setError(err.message));
  }, []);

  async function logout() {
    await fetch("/api/auth/logout", { method: "POST" });
    window.location.href = "/login";
  }

  if (error) return <ErrorPanel message={error} />;
  if (!user) return <LoadingPanel label="Loading workspace settings" />;

  return (
    <div>
      <PageHeader
        eyebrow="Workspace"
        title="Settings"
        description="Account, approved sources, ingestion jobs and the append-only audit trail."
      />

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader className="flex items-center gap-2">
            <ShieldCheck className="h-4 w-4 text-signal/80" />
            <p className="text-sm font-medium">Account</p>
          </CardHeader>
          <CardBody className="space-y-3 text-sm">
            <div className="flex justify-between gap-4">
              <span className="text-muted">Email</span>
              <span className="truncate text-ink">{user.email}</span>
            </div>
            <div className="flex justify-between gap-4">
              <span className="text-muted">Display name</span>
              <span className="text-ink">{user.display_name}</span>
            </div>
            <div className="flex justify-between gap-4">
              <span className="text-muted">Workspace</span>
              <span className="text-ink">{user.workspace_name}</span>
            </div>
            <div className="flex justify-between gap-4">
              <span className="text-muted">Workspace id</span>
              <span className="font-mono text-[11px] text-muted">{user.workspace_id}</span>
            </div>
            <div className="border-t border-line pt-3">
              <Button variant="secondary" size="sm" onClick={logout}>
                <LogOut className="h-3.5 w-3.5" /> Sign out
              </Button>
            </div>
          </CardBody>
        </Card>

        <Card>
          <CardHeader className="flex items-center gap-2">
            <Database className="h-4 w-4 text-signal/80" />
            <p className="text-sm font-medium">Approved sources</p>
          </CardHeader>
          <CardBody className="space-y-2">
            {sources.map((source) => (
              <div
                key={source.id}
                className="flex items-center justify-between gap-3 rounded-md border border-line bg-canvas/50 px-3 py-2"
              >
                <div className="min-w-0">
                  <p className="truncate text-sm text-ink">{source.name}</p>
                  <p className="text-[11px] text-muted">
                    {source.kind} · {source.last_synced_at ? formatDate(source.last_synced_at) : "no sync yet"}
                  </p>
                </div>
                <Badge tone={source.is_approved ? "ready" : "neutral"}>
                  {source.is_approved ? "approved" : "paused"}
                </Badge>
              </div>
            ))}
            <p className="pt-1 text-[11px] leading-relaxed text-muted">
              Only approved sources are indexed. GitHub and folder connectors arrive in Phase 5;
              this build ingests direct uploads.
            </p>
          </CardBody>
        </Card>
      </div>

      <div className="mt-4 grid gap-4 lg:grid-cols-[1fr_1.4fr]">
        <Card>
          <CardHeader className="flex items-center gap-2">
            <FileClock className="h-4 w-4 text-signal/80" />
            <p className="text-sm font-medium">Recent ingestion jobs</p>
          </CardHeader>
          <CardBody className="p-0">
            {jobs.length === 0 ? (
              <p className="px-5 py-6 text-xs text-muted">No jobs recorded.</p>
            ) : (
              <ul className="divide-y divide-line">
                {jobs.map((job) => (
                  <li key={job.id} className="px-5 py-2.5">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono text-[11px] text-ink">{job.kind}</span>
                      <Badge tone={job.status === "succeeded" ? "ready" : job.status === "failed" ? "failed" : "processing"}>
                        {job.status}
                      </Badge>
                    </div>
                    <p className="mt-1 text-[11px] text-muted">
                      {formatDate(job.created_at)} {formatTime(job.created_at)}
                      {typeof job.result?.chunk_count === "number"
                        ? ` · ${job.result.chunk_count} chunks`
                        : ""}
                      {job.error ? ` · ${job.error}` : ""}
                    </p>
                  </li>
                ))}
              </ul>
            )}
          </CardBody>
        </Card>

        <Card>
          <CardHeader className="flex items-center justify-between">
            <p className="text-sm font-medium">Audit log</p>
            <span className="text-[10px] uppercase tracking-wide text-muted">append-only</span>
          </CardHeader>
          <CardBody className="p-0">
            {audit.length === 0 ? (
              <p className="px-5 py-6 text-xs text-muted">No events recorded.</p>
            ) : (
              <div className="max-h-[420px] overflow-y-auto">
                <ul className="divide-y divide-line">
                  {audit.map((entry) => (
                    <li key={entry.id} className="px-5 py-2.5">
                      <div className="flex items-center justify-between gap-3">
                        <span className="font-mono text-[11px] text-ink">{entry.action}</span>
                        <span className="shrink-0 font-mono text-[10px] text-muted">
                          {formatDate(entry.created_at)} {formatTime(entry.created_at)}
                        </span>
                      </div>
                      <p className="mt-0.5 truncate text-[11px] text-muted">
                        {entry.resource_type}
                        {entry.resource_id ? ` · ${entry.resource_id.slice(0, 12)}` : ""}
                        {Object.keys(entry.detail ?? {}).length
                          ? ` · ${JSON.stringify(entry.detail).slice(0, 90)}`
                          : ""}
                      </p>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </CardBody>
        </Card>
      </div>

      <p className="mt-6 max-w-3xl text-[11px] leading-relaxed text-muted">
        Phase 1 security posture: workspace-scoped queries, scrypt password hashing, httpOnly
        session cookies, secret screening before storage, citation validation. Not yet
        implemented: rate limiting, token revocation, OAuth, workspace sharing — see
        SECURITY_MODEL.md.
      </p>
    </div>
  );
}
