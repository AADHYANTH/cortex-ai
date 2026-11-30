"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  ArrowLeft,
  ArrowUpRight,
  CircleStop,
  Download,
  FileText,
  Pause,
  Play,
  RotateCcw,
} from "lucide-react";
import { PageHeader } from "@/components/page-header";
import { Markdown } from "@/components/markdown";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { EmptyState, ErrorPanel, LoadingPanel } from "@/components/ui/feedback";
import { apiGet, apiPost } from "@/lib/api";
import { cn } from "@/lib/utils";
import type {
  ResearchCitationCheck,
  ResearchComparison,
  ResearchContradiction,
  ResearchEvidence,
  ResearchGap,
  ResearchProjectDetail,
  ResearchReport,
  ResearchRun,
  ResearchRunDetail,
  ResearchStage,
} from "@/lib/types";

const ACTIVE = new Set(["queued", "running", "paused"]);
const TABS = ["Report", "Evidence", "Comparison", "Contradictions", "Gaps", "Citations"] as const;
type Tab = (typeof TABS)[number];

const statusTone: Record<string, string> = {
  completed: "ready",
  running: "processing",
  queued: "processing",
  paused: "processing",
  failed: "failed",
  cancelled: "neutral",
  pending: "neutral",
};

function duration(stage: ResearchStage): string {
  if (!stage.duration_ms) return stage.status === "pending" ? "" : "—";
  return stage.duration_ms < 1000
    ? `${stage.duration_ms} ms`
    : `${(stage.duration_ms / 1000).toFixed(1)} s`;
}

function StageRow({ stage }: { stage: ResearchStage }) {
  const [open, setOpen] = useState(false);
  const hasDetail = Boolean(stage.error || (stage.output && Object.keys(stage.output).length));
  return (
    <li className="border-b border-line/60 last:border-0">
      <button
        type="button"
        onClick={() => hasDetail && setOpen((value) => !value)}
        className={cn(
          "flex w-full items-center gap-3 px-4 py-2.5 text-left",
          hasDetail && "hover:bg-raised/40",
        )}
      >
        <span
          className={cn(
            "h-2 w-2 shrink-0 rounded-full",
            stage.status === "completed" && "bg-signal",
            stage.status === "running" && "animate-pulse bg-amber",
            stage.status === "failed" && "bg-danger",
            stage.status === "pending" && "bg-line",
          )}
        />
        <span className="min-w-0 flex-1 truncate text-sm capitalize">
          {stage.key.replace(/_/g, " ")}
          {stage.skipped ? <span className="ml-2 text-[11px] text-muted">skipped</span> : null}
        </span>
        <span className="text-[11px] tabular-nums text-muted">{duration(stage)}</span>
        <Badge tone={statusTone[stage.status] ?? "neutral"}>{stage.status}</Badge>
      </button>
      {open ? (
        <div className="space-y-2 px-9 pb-3 text-xs">
          {stage.error ? (
            <p className="rounded-md border border-danger/30 bg-danger/10 px-3 py-2 text-danger">
              {stage.error}
            </p>
          ) : null}
          {stage.output ? (
            <pre className="max-h-60 overflow-auto rounded-md border border-line bg-canvas/60 p-3 text-[11px] leading-relaxed text-muted">
              {JSON.stringify(stage.output, null, 2)}
            </pre>
          ) : null}
        </div>
      ) : null}
    </li>
  );
}

export default function ResearchRunPage() {
  const params = useParams<{ projectId: string }>();
  const projectId = params.projectId;

  const [project, setProject] = useState<ResearchProjectDetail | null>(null);
  const [runId, setRunId] = useState<string | null>(null);
  const [run, setRun] = useState<ResearchRunDetail | null>(null);
  const [tab, setTab] = useState<Tab>("Report");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const [evidence, setEvidence] = useState<ResearchEvidence[] | null>(null);
  const [comparison, setComparison] = useState<ResearchComparison | null>(null);
  const [contradictions, setContradictions] = useState<ResearchContradiction[] | null>(null);
  const [gaps, setGaps] = useState<ResearchGap[] | null>(null);
  const [citations, setCitations] = useState<ResearchCitationCheck[] | null>(null);

  const loadProject = useCallback(async () => {
    const detail = await apiGet<ResearchProjectDetail>(`/research/projects/${projectId}`);
    setProject(detail);
    setRunId((current) => current ?? detail.runs[0]?.id ?? null);
  }, [projectId]);

  const loadRun = useCallback(async (id: string) => {
    const detail = await apiGet<ResearchRunDetail>(`/research/runs/${id}`);
    setRun(detail);
  }, []);

  useEffect(() => {
    loadProject().catch((err: Error) => setError(err.message));
  }, [loadProject]);

  useEffect(() => {
    if (runId) {
      loadRun(runId).catch((err: Error) => setError(err.message));
    }
  }, [runId, loadRun]);

  useEffect(() => {
    if (!runId || !run || !ACTIVE.has(run.status)) return;
    const timer = setInterval(() => {
      loadRun(runId).catch(() => undefined);
      loadProject().catch(() => undefined);
    }, 2500);
    return () => clearInterval(timer);
  }, [runId, run, loadRun, loadProject]);

  const finished = run && !ACTIVE.has(run.status);

  useEffect(() => {
    if (!runId || !finished) return;
    let alive = true;
    const base = `/research/runs/${runId}`;
    Promise.all([
      apiGet<{ evidence: ResearchEvidence[] }>(`${base}/evidence`),
      apiGet<ResearchComparison>(`${base}/comparison`),
      apiGet<{ contradictions: ResearchContradiction[] }>(`${base}/contradictions`),
      apiGet<{ gaps: ResearchGap[] }>(`${base}/gaps`),
      apiGet<{ checks: ResearchCitationCheck[] }>(`${base}/citations`),
    ])
      .then(([ev, cmp, ctr, gap, cit]) => {
        if (!alive) return;
        setEvidence(ev.evidence);
        setComparison(cmp);
        setContradictions(ctr.contradictions);
        setGaps(gap.gaps);
        setCitations(cit.checks);
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, [runId, finished]);

  async function control(action: "pause" | "resume" | "cancel") {
    if (!runId) return;
    setBusy(true);
    try {
      await apiPost(`/research/runs/${runId}/${action}`);
      await loadRun(runId);
      await loadProject();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function startAgain() {
    setBusy(true);
    try {
      const created = await apiPost<ResearchRun>(`/research/projects/${projectId}/runs`);
      setRunId(created.id);
      setEvidence(null);
      setComparison(null);
      setContradictions(null);
      setGaps(null);
      setCitations(null);
      await loadProject();
      await loadRun(created.id);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const matrix = useMemo(() => {
    if (!comparison) return null;
    const byEntity = new Map<string, Map<string, ResearchComparison["matrix"][number]>>();
    for (const cell of comparison.matrix) {
      const row = byEntity.get(cell.entity) ?? new Map();
      row.set(cell.criterion, cell);
      byEntity.set(cell.entity, row);
    }
    return { byEntity, criteria: comparison.criteria };
  }, [comparison]);

  const report: ResearchReport | null = run?.report ?? null;
  const active = run ? ACTIVE.has(run.status) : false;

  return (
    <div className="mx-auto w-full max-w-5xl">
      <Link
        href="/research"
        className="mb-4 inline-flex items-center gap-1.5 text-xs text-muted hover:text-ink"
      >
        <ArrowLeft size={14} /> All research
      </Link>

      <PageHeader
        eyebrow={project ? `Phase 5 · ${project.mode} · ${project.template.replace(/_/g, " ")}` : "Phase 5"}
        title={project?.title || project?.question || "Research"}
        description={project?.question}
        actions={
          <>
            {run?.status === "running" ? (
              <Button variant="secondary" size="sm" onClick={() => control("pause")} disabled={busy}>
                <Pause size={14} /> Pause
              </Button>
            ) : null}
            {run?.status === "paused" ? (
              <Button variant="secondary" size="sm" onClick={() => control("resume")} disabled={busy}>
                <Play size={14} /> Resume
              </Button>
            ) : null}
            {active ? (
              <Button variant="danger" size="sm" onClick={() => control("cancel")} disabled={busy}>
                <CircleStop size={14} /> Cancel
              </Button>
            ) : (
              <Button size="sm" onClick={startAgain} disabled={busy || !project}>
                <RotateCcw size={14} /> Run again
              </Button>
            )}
          </>
        }
      />

      {error ? <ErrorPanel message={error} /> : null}

      {!project ? (
        <LoadingPanel label="Loading research…" />
      ) : (
        <div className="space-y-5">
          <Card>
            <CardBody className="flex flex-wrap items-center gap-4">
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2">
                  {run ? <Badge tone={statusTone[run.status] ?? "neutral"}>{run.status}</Badge> : null}
                  <span className="text-xs text-muted">
                    {run ? `${run.progress}% · ${run.mode}` : "No run yet"}
                  </span>
                </div>
                <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-line/60">
                  <div
                    className="h-full rounded-full bg-signal transition-all"
                    style={{ width: `${run?.progress ?? 0}%` }}
                  />
                </div>
              </div>
              {project.runs.length > 1 ? (
                <label className="text-xs text-muted">
                  Run{" "}
                  <select
                    value={runId ?? ""}
                    onChange={(event) => setRunId(event.target.value)}
                    className="focus-ring ml-1 rounded border border-line bg-canvas/70 px-2 py-1 text-xs"
                  >
                    {project.runs.map((item, index) => (
                      <option key={item.id} value={item.id}>
                        #{project.runs.length - index} · {item.status}
                      </option>
                    ))}
                  </select>
                </label>
              ) : null}
              {run?.error ? (
                <p className="w-full rounded-md border border-danger/30 bg-danger/10 px-3 py-2 text-xs text-danger">
                  {run.error}
                </p>
              ) : null}
            </CardBody>
          </Card>

          <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_320px]">
            <Card className="min-w-0">
              <CardHeader className="flex flex-wrap items-center gap-2">
                {TABS.map((item) => (
                  <button
                    key={item}
                    type="button"
                    onClick={() => setTab(item)}
                    aria-pressed={tab === item}
                    className={cn(
                      "focus-ring rounded-md px-2.5 py-1 text-xs font-medium transition-colors",
                      tab === item ? "bg-raised text-ink" : "text-muted hover:text-ink",
                    )}
                  >
                    {item}
                  </button>
                ))}
              </CardHeader>
              <CardBody className="min-w-0">
                {tab === "Report" ? (
                  !report ? (
                    <EmptyState
                      title={active ? "Report is being written" : "No report"}
                      description={
                        active
                          ? "The engine drafts the report after evidence review and gap detection."
                          : run?.status === "failed"
                            ? "This run failed before a report was produced."
                            : "This run has not produced a report."
                      }
                    />
                  ) : (
                    <div className="min-w-0">
                      <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
                        <div>
                          <h3 className="text-base font-semibold">{report.title}</h3>
                          <p className="mt-0.5 text-xs text-muted">
                            {report.word_count} words · {report.markers.length} cited sources ·{" "}
                            {report.template.replace(/_/g, " ")}
                          </p>
                        </div>
                        <div className="flex flex-wrap gap-2">
                          {["markdown", "docx", "pdf"].map((format) => (
                            <a
                              key={format}
                              href={`/api/backend/research/runs/${run?.id}/report/export?format=${format}`}
                              className="focus-ring inline-flex h-8 items-center gap-1.5 rounded-md border border-line bg-raised px-2.5 text-[13px] hover:border-[#39414c]"
                            >
                              <Download size={13} /> {format.toUpperCase()}
                            </a>
                          ))}
                        </div>
                      </div>
                      <div className="min-w-0 overflow-x-auto">
                        <Markdown content={report.markdown} />
                      </div>
                    </div>
                  )
                ) : null}

                {tab === "Evidence" ? (
                  evidence === null ? (
                    <LoadingPanel label="Loading evidence…" />
                  ) : evidence.length === 0 ? (
                    <EmptyState title="No evidence" description="Nothing was retrieved for this run." />
                  ) : (
                    <ul className="space-y-3">
                      {evidence.map((item) => (
                        <li key={item.id} className="rounded-lg border border-line bg-canvas/40 p-3">
                          <div className="flex flex-wrap items-center gap-2 text-[11px] text-muted">
                            <span className="rounded bg-raised px-1.5 py-0.5 font-mono text-signal">
                              [{item.marker}]
                            </span>
                            <span className="truncate font-medium text-ink">{item.document_title}</span>
                            <span className="truncate">{item.heading_path || item.location}</span>
                            <span className="ml-auto tabular-nums">{item.score.toFixed(3)}</span>
                          </div>
                          <p className="mt-2 whitespace-pre-wrap text-xs leading-relaxed text-muted">
                            {item.quote || item.snippet}
                          </p>
                          <p className="mt-2 text-[10px] uppercase tracking-wide text-muted">
                            {item.retrieval_mode}
                          </p>
                        </li>
                      ))}
                    </ul>
                  )
                ) : null}

                {tab === "Comparison" ? (
                  !matrix || matrix.byEntity.size === 0 ? (
                    <EmptyState
                      title="No comparison matrix"
                      description="Comparative runs fill a matrix from evidence; quick runs skip it."
                    />
                  ) : (
                    <div className="min-w-0 overflow-x-auto">
                      <table className="w-full border-collapse text-xs">
                        <thead>
                          <tr>
                            <th className="border-b border-line px-3 py-2 text-left text-muted">Entity</th>
                            {matrix.criteria.map((criterion) => (
                              <th
                                key={criterion}
                                className="border-b border-line px-3 py-2 text-left text-muted"
                              >
                                {criterion}
                              </th>
                            ))}
                          </tr>
                        </thead>
                        <tbody>
                          {[...matrix.byEntity.entries()].map(([entity, cells]) => (
                            <tr key={entity}>
                              <td className="border-b border-line/60 px-3 py-2 font-medium">{entity}</td>
                              {matrix.criteria.map((criterion) => {
                                const cell = cells.get(criterion);
                                return (
                                  <td
                                    key={criterion}
                                    className="max-w-[220px] border-b border-line/60 px-3 py-2 align-top text-muted"
                                  >
                                    {cell?.value ?? "—"}
                                    {cell?.evidence_ids.length ? (
                                      <span className="ml-1 text-[10px] text-signal/80">
                                        ({cell.evidence_ids.length})
                                      </span>
                                    ) : null}
                                  </td>
                                );
                              })}
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )
                ) : null}

                {tab === "Contradictions" ? (
                  contradictions === null ? (
                    <LoadingPanel label="Loading contradictions…" />
                  ) : contradictions.length === 0 ? (
                    <EmptyState title="No contradictions" description="Sources agree on every checked topic." />
                  ) : (
                    <ul className="space-y-3">
                      {contradictions.map((item) => (
                        <li key={item.id} className="rounded-lg border border-line bg-canvas/40 p-3">
                          <div className="flex flex-wrap items-center gap-2">
                            <Badge tone={item.severity === "high" ? "failed" : "processing"}>
                              {item.severity}
                            </Badge>
                            <span className="text-xs font-medium">{item.topic}</span>
                            <span className="text-[11px] text-muted">{item.kind}</span>
                          </div>
                          <p className="mt-2 text-xs leading-relaxed text-muted">
                            {item.statement_a} ↔ {item.statement_b}
                          </p>
                          {item.explanation ? (
                            <p className="mt-1.5 text-[11px] text-muted">{item.explanation}</p>
                          ) : null}
                        </li>
                      ))}
                    </ul>
                  )
                ) : null}

                {tab === "Gaps" ? (
                  gaps === null ? (
                    <LoadingPanel label="Loading gaps…" />
                  ) : gaps.length === 0 ? (
                    <EmptyState title="No gaps" description="Every subquestion found supporting evidence." />
                  ) : (
                    <ul className="space-y-3">
                      {gaps.map((item) => (
                        <li key={item.id} className="rounded-lg border border-line bg-canvas/40 p-3">
                          <div className="flex flex-wrap items-center gap-2">
                            <Badge tone={item.severity === "high" ? "failed" : "processing"}>
                              {item.severity}
                            </Badge>
                            <span className="text-[11px] text-muted">
                              {item.kind} · {item.status} · {item.attempts} attempt(s)
                            </span>
                          </div>
                          <p className="mt-2 text-xs leading-relaxed text-muted">{item.question}</p>
                          {item.resolution ? (
                            <p className="mt-1.5 text-[11px] text-signal/80">{item.resolution}</p>
                          ) : null}
                        </li>
                      ))}
                    </ul>
                  )
                ) : null}

                {tab === "Citations" ? (
                  citations === null ? (
                    <LoadingPanel label="Loading citation checks…" />
                  ) : citations.length === 0 ? (
                    <EmptyState title="No citation checks" description="No markers were verified for this run." />
                  ) : (
                    <ul className="divide-y divide-line/60">
                      {citations.map((item) => (
                        <li key={item.marker} className="flex gap-3 py-2 text-xs">
                          <span className="w-8 shrink-0 font-mono text-signal">[{item.marker}]</span>
                          <span className="min-w-0 flex-1">
                            <span className="block truncate text-muted">{item.claim}</span>
                            <span className="mt-0.5 block text-[10px] uppercase tracking-wide text-muted">
                              {item.status} · overlap {item.overlap}
                            </span>
                          </span>
                        </li>
                      ))}
                    </ul>
                  )
                ) : null}
              </CardBody>
            </Card>

            <Card className="h-fit">
              <CardHeader className="flex items-center justify-between">
                <h3 className="text-sm font-semibold">Stages</h3>
                <span className="text-[11px] text-muted">{run ? `${run.cursor}/${run.stage_count}` : "—"}</span>
              </CardHeader>
              <CardBody className="p-0">
                {run?.stages?.length ? (
                  <ul>
                    {run.stages.map((stage) => (
                      <StageRow key={stage.key} stage={stage} />
                    ))}
                  </ul>
                ) : (
                  <p className="px-4 py-4 text-xs text-muted">No stages yet.</p>
                )}
              </CardBody>
            </Card>
          </div>

          {run?.findings?.length ? (
            <Card>
              <CardHeader className="flex items-center justify-between">
                <h3 className="text-sm font-semibold">Findings</h3>
                <span className="text-[11px] text-muted">
                  coverage {Math.round((run.coverage?.coverage_ratio ?? 0) * 100)}%
                </span>
              </CardHeader>
              <CardBody className="space-y-3">
                {run.findings.map((finding, index) => (
                  <div key={index} className="rounded-lg border border-line bg-canvas/40 p-3">
                    <div className="flex items-center gap-2 text-[11px] text-muted">
                      {finding.insufficient ? (
                        <Badge tone="processing">insufficient</Badge>
                      ) : (
                        <Badge tone="ready">supported</Badge>
                      )}
                      <span className="truncate">{finding.subquestion}</span>
                    </div>
                    <p className="mt-1.5 text-xs leading-relaxed text-muted">{finding.statement}</p>
                    {finding.markers?.length ? (
                      <p className="mt-1 font-mono text-[10px] text-signal/80">
                        {finding.markers.map((marker) => `[${marker}]`).join(" ")}
                      </p>
                    ) : null}
                  </div>
                ))}
              </CardBody>
            </Card>
          ) : null}

          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] text-muted">
            <span className="inline-flex items-center gap-1">
              <FileText size={12} /> {project.template.replace(/_/g, " ")}
            </span>
            <span>{project.mode}</span>
            <span>
              {project.space_ids.length} space(s) · {project.source_ids.length || "all"} source(s)
            </span>
            <Link href="/search" className="ml-auto inline-flex items-center gap-1 text-signal/80 hover:text-signal">
              Search the same corpus <ArrowUpRight size={12} />
            </Link>
          </div>
        </div>
      )}
    </div>
  );
}
