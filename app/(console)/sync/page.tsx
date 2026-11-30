"use client";

import { useCallback, useEffect, useState } from "react";
import { FolderGit2, FolderOpen, Plus, RefreshCw, Trash2, XCircle } from "lucide-react";
import { PageHeader } from "@/components/page-header";
import { Button } from "@/components/ui/button";
import { Card, CardBody } from "@/components/ui/card";
import { EmptyState, ErrorPanel, LoadingPanel } from "@/components/ui/feedback";
import { Input } from "@/components/ui/input";
import { api, apiDelete, apiPost } from "@/lib/api";
import { formatDate } from "@/lib/utils";

type SyncSource = {
  id: string;
  connector: string;
  name: string;
  status: string;
  status_detail: string;
  last_synced_at: string | null;
  checkpoint: Record<string, unknown>;
};

type SyncJob = {
  id: string;
  source_id: string;
  status: string;
  attempt: number;
  progress: number;
  error: string | null;
  created_at: string;
  finished_at: string | null;
};

type Snapshot = { id: string; revision: string; added: number; changed: number; deleted: number; created_at: string };

const STATUS_STYLE: Record<string, string> = {
  active: "bg-emerald-400/10 text-emerald-300",
  pending: "bg-sky-400/10 text-sky-300",
  error: "bg-rose-400/10 text-rose-300",
  queued: "bg-sky-400/10 text-sky-300",
  running: "bg-amber-400/10 text-amber-300",
  succeeded: "bg-emerald-400/10 text-emerald-300",
  failed: "bg-rose-400/10 text-rose-300",
  cancelled: "bg-raised text-muted",
};

export default function SyncPage() {
  const [sources, setSources] = useState<SyncSource[] | null>(null);
  const [jobs, setJobs] = useState<SyncJob[] | null>(null);
  const [snapshots, setSnapshots] = useState<Record<string, Snapshot[]>>({});
  const [connector, setConnector] = useState("folder");
  const [name, setName] = useState("");
  const [root, setRoot] = useState("");
  const [repoUrl, setRepoUrl] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    const [sources, jobs] = await Promise.all([
      api<SyncSource[]>("/sync/sources"),
      api<SyncJob[]>("/sync/jobs"),
    ]);
    setSources(sources);
    setJobs(jobs);
  }, []);

  useEffect(() => {
    load().catch((err: Error) => setError(err.message));
  }, [load]);

  async function create(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const config = connector === "folder" ? { root } : { repo_url: repoUrl };
      await apiPost("/sync/sources", { connector, name, config });
      setName("");
      setRoot("");
      setRepoUrl("");
      await load();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function syncNow(sourceId: string) {
    setError(null);
    try {
      await apiPost(`/sync/sources/${sourceId}/jobs`, {});
      setTimeout(() => {
        load().catch(() => undefined);
      }, 800);
      await load();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function cancel(jobId: string) {
    setError(null);
    try {
      await apiPost(`/sync/jobs/${jobId}/cancel`, {});
      await load();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function remove(sourceId: string) {
    setError(null);
    try {
      await apiDelete(`/sync/sources/${sourceId}`);
      await load();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function showSnapshots(sourceId: string) {
    try {
      const rows = await api<Snapshot[]>(`/sync/sources/${sourceId}/snapshots`);
      setSnapshots((prev) => ({ ...prev, [sourceId]: rows }));
    } catch (err) {
      setError((err as Error).message);
    }
  }

  return (
    <div>
      <PageHeader
        eyebrow="Knowledge synchronization"
        title="Sources"
        description="Connect server-side folders and Git repositories. Syncs are incremental (content-hash based), locked per source, retried on failure and fully versioned."
      />

      <Card className="mb-4">
        <CardBody>
          <form onSubmit={create} className="flex flex-col gap-2">
            <div className="flex gap-2">
              <select
                value={connector}
                onChange={(e) => setConnector(e.target.value)}
                aria-label="Connector type"
                className="rounded-md border border-line bg-canvas px-2 text-sm text-ink"
              >
                <option value="folder">Folder (server-side)</option>
                <option value="git">Git repository (https)</option>
              </select>
              <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="Name, e.g. docs-repo" className="flex-1" />
            </div>
            {connector === "folder" ? (
              <Input value={root} onChange={(e) => setRoot(e.target.value)} placeholder="Server path, e.g. /data/corpus" />
            ) : (
              <Input value={repoUrl} onChange={(e) => setRepoUrl(e.target.value)} placeholder="https://github.com/org/repo.git" />
            )}
            <Button type="submit" disabled={busy || !name.trim()} className="self-start">
              <Plus className="h-4 w-4" /> Add source
            </Button>
            <p className="text-[11px] text-muted">
              On this cloud deployment, folder paths are paths on the server (mounted volumes or uploaded archives) — the
              browser&apos;s machine is not reachable. Hidden files, credential files and symlinks are skipped.
            </p>
          </form>
        </CardBody>
      </Card>

      {error ? <ErrorPanel message={error} /> : null}
      {sources === null && !error ? <LoadingPanel label="Loading sources" /> : null}

      {sources && sources.length === 0 ? (
        <EmptyState title="No sources connected" description="Add a folder or repository above to keep the knowledge base up to date." />
      ) : null}

      <div className="space-y-3">
        {(sources ?? []).map((source) => (
          <Card key={source.id}>
            <CardBody className="py-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex min-w-0 items-center gap-2">
                  {source.connector === "git" ? (
                    <FolderGit2 className="h-4 w-4 shrink-0 text-muted" />
                  ) : (
                    <FolderOpen className="h-4 w-4 shrink-0 text-muted" />
                  )}
                  <div className="min-w-0">
                    <p className="truncate text-sm font-medium text-ink">{source.name}</p>
                    <p className="text-[11px] text-muted">
                      {source.connector}
                      {source.last_synced_at ? ` · last sync ${formatDate(source.last_synced_at)}` : " · never synced"}
                    </p>
                  </div>
                  <span className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${STATUS_STYLE[source.status] ?? "bg-raised text-muted"}`}>
                    {source.status}
                  </span>
                </div>
                <div className="flex gap-1">
                  <Button size="sm" onClick={() => syncNow(source.id)}>
                    <RefreshCw className="h-3.5 w-3.5" /> Sync now
                  </Button>
                  <Button size="sm" variant="ghost" onClick={() => showSnapshots(source.id)}>
                    History
                  </Button>
                  <Button size="sm" variant="ghost" onClick={() => remove(source.id)} className="text-muted hover:text-danger">
                    <Trash2 className="h-3.5 w-3.5" />
                  </Button>
                </div>
              </div>
              {source.status_detail ? <p className="mt-1 text-[11px] text-rose-300">{source.status_detail}</p> : null}
              {snapshots[source.id] ? (
                <div className="mt-2 rounded-md border border-line bg-raised/40 p-2">
                  {snapshots[source.id].length === 0 ? (
                    <p className="text-[11px] text-muted">No sync runs yet.</p>
                  ) : (
                    snapshots[source.id].slice(0, 5).map((snap) => (
                      <p key={snap.id} className="text-[11px] text-muted">
                        rev {snap.revision.slice(0, 8) || "—"} · +{snap.added} ~{snap.changed} −{snap.deleted} ·{" "}
                        {formatDate(snap.created_at)}
                      </p>
                    ))
                  )}
                </div>
              ) : null}
            </CardBody>
          </Card>
        ))}
      </div>

      {jobs && jobs.length > 0 ? (
        <Card className="mt-4">
          <CardBody>
            <p className="mb-2 text-sm font-semibold text-ink">Sync jobs</p>
            <div className="space-y-1">
              {jobs.slice(0, 10).map((job) => (
                <div key={job.id} className="flex items-center justify-between gap-2 text-[11px]">
                  <span className="text-muted">
                    <span className={`mr-2 rounded px-1 py-0.5 font-medium ${STATUS_STYLE[job.status] ?? "bg-raised text-muted"}`}>
                      {job.status}
                    </span>
                    attempt {job.attempt}/{3} · {job.progress}% · {formatDate(job.created_at)}
                    {job.error ? ` · ${job.error.slice(0, 80)}` : ""}
                  </span>
                  {job.status === "running" || job.status === "queued" ? (
                    <Button size="sm" variant="ghost" onClick={() => cancel(job.id)} className="text-muted hover:text-danger">
                      <XCircle className="h-3 w-3" /> Cancel
                    </Button>
                  ) : null}
                </div>
              ))}
            </div>
          </CardBody>
        </Card>
      ) : null}
    </div>
  );
}
