import Link from "next/link";
import { FileText, Search as SearchIcon, SlidersHorizontal } from "lucide-react";
import { PageHeader } from "@/components/page-header";
import { Badge } from "@/components/ui/badge";
import { Card, CardBody } from "@/components/ui/card";
import { EmptyState, ErrorPanel } from "@/components/ui/feedback";
import type { SearchResponse, Space } from "@/lib/types";
import { serverApi } from "@/lib/server-api";
import { locationLabel } from "@/lib/utils";

export const dynamic = "force-dynamic";

type Params = {
  q?: string;
  mode?: string;
  fusion?: string;
  rerank?: string;
  space?: string;
  mime?: string;
  heading?: string;
};

const MODES = [
  { value: "hybrid", label: "Hybrid" },
  { value: "vector", label: "Vector" },
  { value: "keyword", label: "Keyword" },
];

export default async function SearchPage({
  searchParams,
}: {
  searchParams: Promise<Params>;
}) {
  const params = await searchParams;
  const query = (params.q ?? "").trim();
  const mode = ["vector", "keyword"].includes(params.mode ?? "") ? params.mode! : "hybrid";
  const fusion = params.fusion === "weighted" ? "weighted" : "rrf";
  const rerank = ["off", "lexical", "llm"].includes(params.rerank ?? "")
    ? params.rerank!
    : "off";
  const spaceId = params.space ?? "";
  const mime = params.mime ?? "";
  const heading = (params.heading ?? "").trim();

  let spaces: Space[] = [];
  try {
    spaces = await serverApi<Space[]>("/spaces");
  } catch {
    spaces = [];
  }

  let data: SearchResponse | null = null;
  let error: string | null = null;
  if (query) {
    try {
      data = await serverApi<SearchResponse>("/search", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          query,
          mode,
          fusion,
          rerank,
          limit: 12,
          filters: {
            ...(spaceId ? { space_ids: [spaceId] } : {}),
            ...(mime ? { mime_types: [mime] } : {}),
            ...(heading ? { heading } : {}),
          },
        }),
      });
    } catch (err) {
      error = (err as Error).message;
    }
  }

  return (
    <div>
      <PageHeader
        eyebrow="Retrieval"
        title="Search"
        description="PostgreSQL full-text and pgvector results fused with reciprocal rank fusion, filtered by permissions before ranking."
      />

      <form
        action="/search"
        method="get"
        className="mb-4 rounded-lg border border-line bg-panel/60 p-3"
      >
        <div className="flex flex-col gap-2 sm:flex-row">
          <div className="relative flex-1">
            <SearchIcon className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted" />
            <input
              name="q"
              defaultValue={query}
              placeholder='e.g. "reciprocal rank fusion" or "candidate pool size"'
              className="focus-ring h-11 w-full rounded-md border border-line bg-canvas/70 pl-9 pr-3 text-sm text-ink placeholder:text-muted"
            />
          </div>
          <select
            name="mode"
            defaultValue={mode}
            className="focus-ring h-11 rounded-md border border-line bg-canvas/70 px-3 text-sm"
          >
            {MODES.map((item) => (
              <option key={item.value} value={item.value}>
                {item.label}
              </option>
            ))}
          </select>
          <button
            type="submit"
            className="focus-ring inline-flex h-11 items-center justify-center rounded-md bg-signal px-4 text-sm font-medium text-[#04110e] hover:bg-[#7ff0dc]"
          >
            Search
          </button>
        </div>

        <details className="mt-2" open>
          <summary className="flex cursor-pointer items-center gap-1.5 text-[11px] uppercase tracking-wide text-muted">
            <SlidersHorizontal className="h-3 w-3" /> Filters and ranking
          </summary>
          <div className="mt-2 grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
            <label className="block text-[11px] text-muted">
              Fusion
              <select
                name="fusion"
                defaultValue={fusion}
                className="focus-ring mt-1 h-9 w-full rounded-md border border-line bg-canvas/70 px-2 text-xs text-ink"
              >
                <option value="rrf">RRF (k=60)</option>
                <option value="weighted">Weighted (0.6/0.4)</option>
              </select>
            </label>
            <label className="block text-[11px] text-muted">
              Rerank
              <select
                name="rerank"
                defaultValue={rerank}
                className="focus-ring mt-1 h-9 w-full rounded-md border border-line bg-canvas/70 px-2 text-xs text-ink"
              >
                <option value="off">Off</option>
                <option value="lexical">Lexical</option>
                <option value="llm">Model rerank</option>
              </select>
            </label>
            <label className="block text-[11px] text-muted">
              Space
              <select
                name="space"
                defaultValue={spaceId}
                className="focus-ring mt-1 h-9 w-full rounded-md border border-line bg-canvas/70 px-2 text-xs text-ink"
              >
                <option value="">All spaces</option>
                {spaces.map((space) => (
                  <option key={space.id} value={space.id}>
                    {space.name}
                    {space.is_private ? " (private)" : ""}
                  </option>
                ))}
              </select>
            </label>
            <label className="block text-[11px] text-muted">
              MIME type
              <input
                name="mime"
                defaultValue={mime}
                placeholder="text/markdown"
                className="focus-ring mt-1 h-9 w-full rounded-md border border-line bg-canvas/70 px-2 font-mono text-xs text-ink"
              />
            </label>
            <label className="block text-[11px] text-muted sm:col-span-2">
              Heading contains
              <input
                name="heading"
                defaultValue={heading}
                placeholder="Security › Tokens"
                className="focus-ring mt-1 h-9 w-full rounded-md border border-line bg-canvas/70 px-2 text-xs text-ink"
              />
            </label>
          </div>
        </details>
      </form>

      {error ? <ErrorPanel message={error} /> : null}

      {data ? (
        <div className="mb-3 space-y-2">
          <div className="flex flex-wrap items-center gap-3 text-[11px] text-muted">
            <span className="font-mono">{data.total} passages</span>
            <span>·</span>
            <span className="font-mono">{data.took_ms} ms</span>
            <Badge tone={data.mode === "hybrid" ? "ready" : "neutral"}>{data.mode}</Badge>
            <span className="font-mono uppercase">{data.fusion}</span>
            {data.plan?.intent ? (
              <span className="rounded bg-panel px-1.5 py-0.5 font-mono text-[10px]">
                intent: {data.plan.intent}
              </span>
            ) : null}
            {data.candidates !== undefined ? (
              <span className="font-mono">pool {data.candidates}</span>
            ) : null}
          </div>
          {data.plan?.expansions?.length ? (
            <p className="text-[11px] text-muted">
              <span className="uppercase tracking-wide">Expanded with</span>{" "}
              {data.plan.expansions.map((term) => (
                <span
                  key={term}
                  className="mr-1 inline-block rounded border border-line px-1.5 py-0.5 font-mono text-[10px] text-ink/80"
                >
                  {term}
                </span>
              ))}
            </p>
          ) : null}
          {data.timings && Object.keys(data.timings).length ? (
            <p className="font-mono text-[10px] text-muted">
              {Object.entries(data.timings)
                .filter(([, value]) => value > 0)
                .map(([stage, value]) => `${stage.replace("_ms", "")} ${value}ms`)
                .join(" · ")}
            </p>
          ) : null}
          {data.stale_documents ? (
            <p className="rounded-md border border-amber/25 bg-amber/10 px-3 py-2 text-[11px] text-amber">
              {data.stale_documents} document(s) were indexed with a different embedding
              model and are excluded from the vector branch until re-indexed.
            </p>
          ) : null}
        </div>
      ) : null}

      {!data && !error && !query ? (
        <EmptyState
          title="Search your indexed sources"
          description="Results are passages with exact locations, highlights and the score breakdown that produced them. Permissions are applied before ranking."
        />
      ) : null}

      <div className="space-y-2">
        {data?.results.map((hit) => (
          <Card key={hit.chunk_id}>
            <CardBody>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <Link
                  href={`/documents?focus=${hit.document_id}`}
                  className="flex min-w-0 items-center gap-2 text-sm text-ink hover:text-signal"
                >
                  <FileText className="h-3.5 w-3.5 shrink-0 text-muted" />
                  <span className="truncate">{hit.document_title}</span>
                  {hit.space_name ? (
                    <span className="shrink-0 rounded bg-panel px-1.5 py-0.5 text-[10px] text-muted">
                      {hit.space_name}
                    </span>
                  ) : null}
                </Link>
                <span className="font-mono text-[10px] text-muted">
                  score {hit.score.toFixed(4)}
                  {hit.vector_score !== null ? ` · vec ${hit.vector_score.toFixed(3)}` : ""}
                  {hit.keyword_score !== null ? ` · kw ${hit.keyword_score.toFixed(3)}` : ""}
                  {hit.rerank_score !== null ? ` · rr ${hit.rerank_score.toFixed(3)}` : ""}
                </span>
              </div>
              <p
                className="mt-2 whitespace-pre-wrap text-[13px] leading-relaxed text-[#c5ccd4] [&_mark]:rounded [&_mark]:bg-signal/20 [&_mark]:px-0.5 [&_mark]:text-signal"
                dangerouslySetInnerHTML={{ __html: hit.snippet }}
              />
              <div className="mt-2 flex flex-wrap items-center gap-2 text-[10px] uppercase tracking-wide text-muted">
                <span>
                  {hit.heading_path || `chunk #${hit.ordinal + 1}`}
                  {locationLabel(hit) !== hit.heading_path ? ` · ${locationLabel(hit)}` : ""}
                </span>
                {hit.matched_by?.length ? (
                  <span className="rounded border border-line px-1.5 py-0.5 font-mono normal-case">
                    {hit.matched_by.join(" + ")}
                  </span>
                ) : null}
              </div>
            </CardBody>
          </Card>
        ))}
      </div>

      {data && data.results.length === 0 ? (
        <EmptyState
          title="No passages matched"
          description="Try fewer or different words, widen the filters, or switch the retrieval mode. Cortex never falls back to unindexed knowledge."
        />
      ) : null}
    </div>
  );
}
