"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { ArrowRight, FlaskConical, Plus, X } from "lucide-react";
import { PageHeader } from "@/components/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Input, Textarea } from "@/components/ui/input";
import { EmptyState, ErrorPanel, LoadingPanel } from "@/components/ui/feedback";
import { apiGet, apiPost } from "@/lib/api";
import { cn } from "@/lib/utils";
import type {
  ResearchModeOption,
  ResearchProject,
  ResearchTemplate,
  Space,
} from "@/lib/types";

const statusTone: Record<string, string> = {
  completed: "ready",
  running: "processing",
  queued: "processing",
  paused: "processing",
  failed: "failed",
  cancelled: "neutral",
};

type SourcesPayload = { id: string; name: string; is_approved: boolean; access_scope: string }[];

export default function ResearchPage() {
  const router = useRouter();
  const [projects, setProjects] = useState<ResearchProject[] | null>(null);
  const [templates, setTemplates] = useState<ResearchTemplate[]>([]);
  const [modes, setModes] = useState<ResearchModeOption[]>([]);
  const [spaces, setSpaces] = useState<Space[]>([]);
  const [sources, setSources] = useState<SourcesPayload>([]);
  const [error, setError] = useState("");
  const [formOpen, setFormOpen] = useState(false);

  const [question, setQuestion] = useState("");
  const [mode, setMode] = useState("quick");
  const [template, setTemplate] = useState("technical_report");
  const [depth, setDepth] = useState(3);
  const [criteria, setCriteria] = useState("");
  const [spaceIds, setSpaceIds] = useState<string[]>([]);
  const [sourceIds, setSourceIds] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState("");

  useEffect(() => {
    let alive = true;
    Promise.all([
      apiGet<{ projects: ResearchProject[] }>("/research/projects"),
      apiGet<{ templates: ResearchTemplate[]; modes: ResearchModeOption[] }>(
        "/research/templates",
      ),
      apiGet<Space[]>("/spaces"),
      apiGet<SourcesPayload>("/sources"),
    ])
      .then(([list, meta, spaceList, sourceList]) => {
        if (!alive) return;
        setProjects(list.projects);
        setTemplates(meta.templates);
        setModes(meta.modes);
        setSpaces(spaceList);
        setSources(sourceList.filter((source) => source.is_approved));
      })
      .catch((err: Error) => alive && setError(err.message));
    return () => {
      alive = false;
    };
  }, []);

  function toggle(list: string[], value: string): string[] {
    return list.includes(value) ? list.filter((item) => item !== value) : [...list, value];
  }

  async function start(event: React.FormEvent) {
    event.preventDefault();
    if (question.trim().length < 10) {
      setFormError("Ask a question of at least 10 characters.");
      return;
    }
    setBusy(true);
    setFormError("");
    try {
      const project = await apiPost<ResearchProject>("/research/projects", {
        question: question.trim(),
        mode,
        template,
        depth,
        space_ids: spaceIds,
        source_ids: sourceIds,
        comparison_criteria:
          mode === "comparative"
            ? criteria
                .split(",")
                .map((item) => item.trim())
                .filter(Boolean)
                .slice(0, 8)
            : [],
      });
      await apiPost(`/research/projects/${project.id}/runs`);
      router.push(`/research/${project.id}`);
    } catch (err) {
      setFormError((err as Error).message);
      setBusy(false);
    }
  }

  return (
    <div className="mx-auto w-full max-w-5xl">
      <PageHeader
        eyebrow="Phase 5 · Research"
        title="Research workspace"
        description="Ask a question across your spaces, watch the engine plan, retrieve, compare and write, then read the cited report."
        actions={
          <Button onClick={() => setFormOpen((open) => !open)} variant={formOpen ? "secondary" : "primary"}>
            {formOpen ? <X size={16} /> : <Plus size={16} />}
            {formOpen ? "Close" : "New research"}
          </Button>
        }
      />

      {error ? <ErrorPanel message={error} /> : null}

      {formOpen ? (
        <Card className="mb-6">
          <CardHeader>
            <h2 className="text-sm font-semibold">New research run</h2>
            <p className="mt-1 text-xs text-muted">
              The question, mode and source scope are saved with the project so later runs reuse them.
            </p>
          </CardHeader>
          <CardBody>
            <form className="space-y-5" onSubmit={start}>
              <div>
                <label className="mb-1.5 block text-xs font-medium text-muted" htmlFor="question">
                  Research question
                </label>
                <Textarea
                  id="question"
                  rows={4}
                  value={question}
                  onChange={(event) => setQuestion(event.target.value)}
                  placeholder="What constant does reciprocal rank fusion use, and how is it weighted against the keyword score?"
                />
              </div>

              <div className="grid gap-2 sm:grid-cols-3">
                {modes.map((option) => (
                  <button
                    key={option.key}
                    type="button"
                    onClick={() => setMode(option.key)}
                    aria-pressed={mode === option.key}
                    className={cn(
                      "focus-ring rounded-lg border px-3 py-2.5 text-left transition-colors",
                      mode === option.key
                        ? "border-signal/50 bg-signal/5"
                        : "border-line bg-canvas/40 hover:border-[#333a44]",
                    )}
                  >
                    <span className="block text-sm font-medium">{option.label}</span>
                    <span className="mt-0.5 block text-[11px] leading-relaxed text-muted">
                      {option.description}
                    </span>
                  </button>
                ))}
              </div>

              <div className="grid gap-4 sm:grid-cols-3">
                <div>
                  <label className="mb-1.5 block text-xs font-medium text-muted" htmlFor="template">
                    Report template
                  </label>
                  <select
                    id="template"
                    value={template}
                    onChange={(event) => setTemplate(event.target.value)}
                    className="focus-ring h-10 w-full rounded-md border border-line bg-canvas/70 px-2 text-sm"
                  >
                    {templates.map((item) => (
                      <option key={item.key} value={item.key}>
                        {item.label}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="mb-1.5 block text-xs font-medium text-muted" htmlFor="depth">
                    Depth ({depth} subquestions)
                  </label>
                  <input
                    id="depth"
                    type="range"
                    min={1}
                    max={6}
                    value={depth}
                    onChange={(event) => setDepth(Number(event.target.value))}
                    className="mt-3 w-full accent-[#66e3cd]"
                  />
                </div>
                <div>
                  <label className="mb-1.5 block text-xs font-medium text-muted" htmlFor="criteria">
                    Comparison criteria
                  </label>
                  <Input
                    id="criteria"
                    value={criteria}
                    disabled={mode !== "comparative"}
                    onChange={(event) => setCriteria(event.target.value)}
                    placeholder="latency, memory, cost"
                  />
                </div>
              </div>

              <div className="grid gap-4 sm:grid-cols-2">
                <fieldset>
                  <legend className="mb-1.5 text-xs font-medium text-muted">
                    Spaces (all accessible when empty)
                  </legend>
                  <div className="max-h-36 space-y-1 overflow-y-auto rounded-md border border-line p-2">
                    {spaces.length === 0 ? (
                      <p className="text-xs text-muted">No spaces yet.</p>
                    ) : (
                      spaces.map((space) => (
                        <label key={space.id} className="flex items-center gap-2 text-sm">
                          <input
                            type="checkbox"
                            checked={spaceIds.includes(space.id)}
                            onChange={() => setSpaceIds((list) => toggle(list, space.id))}
                          />
                          <span className="truncate">{space.name}</span>
                        </label>
                      ))
                    )}
                  </div>
                </fieldset>
                <fieldset>
                  <legend className="mb-1.5 text-xs font-medium text-muted">
                    Sources (all approved when empty)
                  </legend>
                  <div className="max-h-36 space-y-1 overflow-y-auto rounded-md border border-line p-2">
                    {sources.length === 0 ? (
                      <p className="text-xs text-muted">No approved sources yet.</p>
                    ) : (
                      sources.map((source) => (
                        <label key={source.id} className="flex items-center gap-2 text-sm">
                          <input
                            type="checkbox"
                            checked={sourceIds.includes(source.id)}
                            onChange={() => setSourceIds((list) => toggle(list, source.id))}
                          />
                          <span className="truncate">{source.name}</span>
                          <span className="ml-auto text-[10px] uppercase text-muted">
                            {source.access_scope}
                          </span>
                        </label>
                      ))
                    )}
                  </div>
                </fieldset>
              </div>

              {formError ? <ErrorPanel message={formError} /> : null}

              <div className="flex items-center gap-2">
                <Button type="submit" disabled={busy}>
                  <FlaskConical size={16} />
                  {busy ? "Starting…" : "Start research"}
                </Button>
                <span className="text-xs text-muted">
                  Runs in the background; you can pause or cancel from the run view.
                </span>
              </div>
            </form>
          </CardBody>
        </Card>
      ) : null}

      <Card>
        <CardHeader className="flex items-center justify-between">
          <h2 className="text-sm font-semibold">Projects</h2>
          <span className="text-xs text-muted">{projects?.length ?? 0} total</span>
        </CardHeader>
        <CardBody className="p-0">
          {error ? null : projects === null ? (
            <LoadingPanel label="Loading projects…" />
          ) : projects.length === 0 ? (
            <EmptyState
              title="No research yet"
              description="Start one with a question — the engine plans, retrieves and writes a cited report."
            />
          ) : (
            <ul className="divide-y divide-line">
              {projects.map((project) => (
                <li key={project.id}>
                  <Link
                    href={`/research/${project.id}`}
                    className="flex items-center gap-3 px-5 py-3 transition-colors hover:bg-raised/50"
                  >
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-sm font-medium">{project.title || project.question}</p>
                      <p className="mt-0.5 truncate text-xs text-muted">
                        {project.mode} · {project.template.replace(/_/g, " ")}
                      </p>
                    </div>
                    {project.latest_run ? (
                      <Badge tone={statusTone[project.latest_run.status] ?? "neutral"}>
                        {project.latest_run.status}
                      </Badge>
                    ) : (
                      <Badge tone="neutral">not started</Badge>
                    )}
                    <ArrowRight size={15} className="shrink-0 text-muted" />
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </CardBody>
      </Card>
    </div>
  );
}
