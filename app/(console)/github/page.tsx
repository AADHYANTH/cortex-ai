"use client";

import { useCallback, useEffect, useState } from "react";
import { Check, Plus, RefreshCw, Trash2 } from "lucide-react";
import { PageHeader } from "@/components/page-header";
import { Button } from "@/components/ui/button";
import { Card, CardBody } from "@/components/ui/card";
import { EmptyState, ErrorPanel, LoadingPanel } from "@/components/ui/feedback";
import { Input } from "@/components/ui/input";
import { api, apiDelete, apiPost } from "@/lib/api";
import { formatDate } from "@/lib/utils";

type Connection = {
  id: string;
  name: string;
  kind: string;
  account_login: string;
  scopes: string[];
  status: string;
  status_detail: string;
  credential_fingerprint: string;
};

type Repo = {
  id: string;
  connection_id: string;
  full_name: string;
  branch: string;
  approved: boolean;
  language: string;
  description: string;
  head_commit: string;
  index_status: string;
  index_detail: string;
  index_stats: Record<string, unknown>;
  last_indexed_at: string | null;
};

const INDEX_STYLE: Record<string, string> = {
  indexed: "bg-emerald-400/10 text-emerald-300",
  running: "bg-sky-400/10 text-sky-300",
  queued: "bg-sky-400/10 text-sky-300",
  never: "bg-slate-400/10 text-slate-300",
  error: "bg-rose-400/10 text-rose-300",
};

export default function GithubPage() {
  const [connections, setConnections] = useState<Connection[] | null>(null);
  const [repos, setRepos] = useState<Repo[] | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [token, setToken] = useState("");
  const [name, setName] = useState("");

  const load = useCallback(async () => {
    try {
      const connData = await api<{ connections: Connection[] }>("/github/connections");
      setConnections(connData.connections);
      if (connData.connections.length > 0) {
        const all = await Promise.all(
          connData.connections.map((c) =>
            api<{ repos: Repo[] }>(`/github/connections/${c.id}/repos`).then((r) => r.repos),
          ),
        );
        setRepos(all.flat());
      } else {
        setRepos([]);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load GitHub connections");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const connect = async () => {
    if (!token.trim() || !name.trim()) return;
    setBusy(true);
    setError("");
    try {
      await apiPost("/github/connections", { name: name.trim(), token: token.trim(), kind: "pat" });
      setToken("");
      setName("");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Connection failed");
    } finally {
      setBusy(false);
    }
  };

  const approve = async (repo: Repo) => {
    await apiPost(`/github/connections/${repo.connection_id}/repos/${repo.id}/approve`, {});
    await load();
  };

  const revoke = async (repo: Repo) => {
    await apiPost(`/github/connections/${repo.connection_id}/repos/${repo.id}/revoke`, {});
    await load();
  };

  const index = async (repo: Repo) => {
    setBusy(true);
    setError("");
    try {
      await apiPost(`/github/connections/${repo.connection_id}/repos/${repo.id}/index`, {});
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Index failed");
    } finally {
      setBusy(false);
    }
  };

  const disconnect = async (connection: Connection) => {
    await apiDelete(`/github/connections/${connection.id}`);
    await load();
  };

  if (connections === null) return <LoadingPanel label="Loading GitHub connections" />;
  if (error && connections.length === 0) return <ErrorPanel message={error} />;

  return (
    <div className="space-y-6">
      <PageHeader
        title="GitHub"
        description="Connect repositories, approve them for indexing, and build repo intelligence with real code symbols."
      />

      {error ? <ErrorPanel message={error} /> : null}

      <Card>
        <CardBody className="space-y-3">
          <h2 className="text-sm font-semibold">Add a connection</h2>
          <div className="flex flex-col gap-2 sm:flex-row">
            <Input
              aria-label="Connection name"
              placeholder="Connection name"
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
            <Input
              aria-label="Personal access token"
              placeholder="ghp_… personal access token"
              type="password"
              value={token}
              onChange={(e) => setToken(e.target.value)}
            />
            <Button onClick={connect} disabled={busy || !token.trim() || !name.trim()}>
              <Plus className="h-4 w-4" aria-hidden /> Connect
            </Button>
          </div>
          <p className="text-xs text-slate-400">
            Tokens are encrypted at rest; only a fingerprint is ever shown back.
          </p>
        </CardBody>
      </Card>

      {connections.length === 0 ? (
        <EmptyState
          title="No GitHub connections"
          description="Add a fine-grained personal access token to discover and index repositories."
        />
      ) : (
        <section className="space-y-3">
          <h2 className="text-sm font-semibold">Connections</h2>
          {connections.map((connection) => (
            <Card key={connection.id}>
              <CardBody className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <p className="font-medium">
                    {connection.name}{" "}
                    <span className="text-xs text-slate-400">
                      @{connection.account_login} · {connection.kind}
                    </span>
                  </p>
                  <p className="text-xs text-slate-400">
                    fingerprint {connection.credential_fingerprint.slice(0, 12)} · scopes{" "}
                    {connection.scopes.join(", ") || "—"}
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  <span className={`rounded-full px-2 py-0.5 text-xs ${INDEX_STYLE[connection.status] ?? INDEX_STYLE.never}`}>
                    {connection.status}
                  </span>
                  <Button variant="ghost" onClick={() => disconnect(connection)} aria-label={`Disconnect ${connection.name}`}>
                    <Trash2 className="h-4 w-4" aria-hidden /> Disconnect
                  </Button>
                </div>
              </CardBody>
            </Card>
          ))}
        </section>
      )}

      {repos && repos.length > 0 ? (
        <section className="space-y-3">
          <h2 className="text-sm font-semibold">Repositories</h2>
          {repos.map((repo) => (
            <Card key={repo.id}>
              <CardBody className="flex flex-wrap items-center justify-between gap-3">
                <div className="min-w-0">
                  <p className="truncate font-medium">{repo.full_name}</p>
                  <p className="text-xs text-slate-400">
                    {repo.branch || "default"} · {repo.language || "unknown language"}
                    {repo.head_commit ? ` · ${repo.head_commit.slice(0, 7)}` : ""}
                    {repo.last_indexed_at ? ` · indexed ${formatDate(repo.last_indexed_at)}` : ""}
                  </p>
                  {repo.index_detail ? <p className="mt-1 text-xs text-rose-300">{repo.index_detail}</p> : null}
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <span className={`rounded-full px-2 py-0.5 text-xs ${INDEX_STYLE[repo.index_status] ?? INDEX_STYLE.never}`}>
                    {repo.index_status}
                  </span>
                  {repo.approved ? (
                    <>
                      <Button variant="ghost" onClick={() => revoke(repo)}>
                        Revoke
                      </Button>
                      <Button variant="ghost" onClick={() => index(repo)} disabled={busy} aria-label={`Index ${repo.full_name}`}>
                        <RefreshCw className="h-4 w-4" aria-hidden /> Index
                      </Button>
                    </>
                  ) : (
                    <Button onClick={() => approve(repo)} aria-label={`Approve ${repo.full_name}`}>
                      <Check className="h-4 w-4" aria-hidden /> Approve
                    </Button>
                  )}
                </div>
              </CardBody>
            </Card>
          ))}
        </section>
      ) : null}
    </div>
  );
}
