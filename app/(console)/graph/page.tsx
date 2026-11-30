"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Background,
  Controls,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
  type Edge,
  type EdgeMouseHandler,
  type Node,
  type NodeMouseHandler,
  type XYPosition,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import {
  Check,
  Expand,
  Filter,
  GitMerge,
  Plus,
  RotateCcw,
  Search,
  Share2,
  Tags,
  Trash2,
} from "lucide-react";
import { PageHeader } from "@/components/page-header";
import { Badge } from "@/components/ui/badge";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { EmptyState, ErrorPanel, LoadingPanel } from "@/components/ui/feedback";
import { api } from "@/lib/api";
import type {
  EdgeDetail,
  EntityDetail,
  GraphCorrection,
  GraphData,
  GraphEdge,
  GraphEvidence,
  GraphNode,
  GraphStats,
} from "@/lib/types";

const KIND_ORDER = [
  "project",
  "document",
  "technology",
  "language",
  "library",
  "api",
  "function",
  "class",
  "research_concept",
  "named_entity",
  "topic",
];

const KIND_META: Record<string, { label: string; color: string }> = {
  project: { label: "Projects", color: "#5eead4" },
  document: { label: "Documents", color: "#94a3b8" },
  technology: { label: "Technologies", color: "#93c5fd" },
  language: { label: "Languages", color: "#67e8f9" },
  library: { label: "Libraries", color: "#c4b5fd" },
  api: { label: "APIs", color: "#f5c66b" },
  function: { label: "Functions", color: "#86efac" },
  class: { label: "Classes", color: "#fca5a5" },
  research_concept: { label: "Research concepts", color: "#a3b3c2" },
  named_entity: { label: "Named entities", color: "#e2e8f0" },
  topic: { label: "Approved topics", color: "#f9a8d4" },
};

const RELATIONS = [
  "uses_technology",
  "depends_on",
  "references",
  "implements",
  "related_to",
  "derived_from",
  "discusses",
  "contradicts",
];

const RELATION_LABEL: Record<string, string> = {
  uses_technology: "uses technology",
  depends_on: "depends on",
  references: "references",
  implements: "implements",
  related_to: "related to",
  derived_from: "derived from",
  discusses: "discusses",
  contradicts: "contradicts",
};

const INITIAL_LIMIT = 120;

function kindColor(kind: string): string {
  return KIND_META[kind]?.color ?? "#94a3b8";
}

function relationLabel(relation: string): string {
  return RELATION_LABEL[relation] ?? relation;
}

function placeNodes(
  nodes: GraphNode[],
  store: Map<string, XYPosition>,
  anchor: string | null,
): Map<string, XYPosition> {
  const present = new Set(nodes.map((node) => node.id));
  for (const key of store.keys()) {
    if (!present.has(key)) store.delete(key);
  }

  const groups = new Map<string, GraphNode[]>();
  for (const node of nodes) {
    if (store.has(node.id)) continue;
    const list = groups.get(node.kind) ?? [];
    list.push(node);
    groups.set(node.kind, list);
  }

  const anchorPoint = anchor ? store.get(anchor) : undefined;
  let escape = 0;
  const place = (point: XYPosition): XYPosition => {
    let candidate = point;
    let guard = 0;
    while (
      [...store.values()].some(
        (existing) => Math.hypot(existing.x - candidate.x, existing.y - candidate.y) < 84,
      ) &&
      guard < 40
    ) {
      escape += 1;
      guard += 1;
      const angle = escape * 0.9;
      candidate = {
        x: point.x + Math.cos(angle) * (90 + escape * 6),
        y: point.y + Math.sin(angle) * (90 + escape * 6),
      };
    }
    return candidate;
  };

  const kinds = KIND_ORDER.filter((kind) => groups.has(kind) || nodes.some((n) => n.kind === kind));
  let anchorIndex = 0;
  for (const kind of kinds) {
    const group = groups.get(kind) ?? [];
    const kindIndex = kinds.indexOf(kind);
    const sectorWidth = (Math.PI * 2) / Math.max(kinds.length, 1);
    const sectorCenter = sectorWidth * kindIndex;
    for (const node of group) {
      let point: XYPosition;
      if (anchorPoint) {
        anchorIndex += 1;
        const angle = anchorIndex * 0.8;
        const radius = 130 + Math.floor(anchorIndex / 9) * 80;
        point = {
          x: anchorPoint.x + Math.cos(angle) * radius,
          y: anchorPoint.y + Math.sin(angle) * radius,
        };
      } else {
        const siblings = nodes.filter((item) => item.kind === kind);
        const index = siblings.findIndex((item) => item.id === node.id);
        const ring = Math.floor(index / 5);
        const slot = index % 5;
        const angle = sectorCenter + (slot / 5 - 0.4) * sectorWidth * 0.85 + ring * 0.16;
        const radius = 200 + ring * 130 + (node.mention_count > 5 ? 20 : 0);
        point = {
          x: 640 + Math.cos(angle) * radius,
          y: 380 + Math.sin(angle) * radius,
        };
      }
      store.set(node.id, place(point));
    }
  }
  return store;
}

function buildFlow(
  data: GraphData,
  positions: Map<string, XYPosition>,
  selectedNode: string | null,
  selectedEdge: string | null,
): { nodes: Node[]; edges: Edge[] } {
  const visible = new Set(data.nodes.map((node) => node.id));
  const nodes: Node[] = data.nodes.map((node) => {
    const color = kindColor(node.kind);
    const selected = node.id === selectedNode;
    return {
      id: node.id,
      position: positions.get(node.id) ?? { x: 0, y: 0 },
      data: {
        label: node.name,
        kind: node.kind,
        mentionCount: node.mention_count,
      },
      style: {
        background: selected ? "#17242b" : "#0f1419",
        border: `1px solid ${selected ? color : `${color}66`}`,
        color: "#dfe5eb",
        borderRadius: node.kind === "document" ? 4 : 8,
        padding: "6px 10px",
        fontSize: 11,
        width: "auto",
        maxWidth: 190,
        boxShadow: selected ? `0 0 0 2px ${color}66` : "none",
      },
    };
  });

  const edges: Edge[] = data.edges
    .filter((edge) => visible.has(edge.source) && visible.has(edge.target))
    .map((edge) => {
      const confirmed = edge.origin === "confirmed";
      const selected = edge.id === selectedEdge;
      return {
        id: edge.id,
        source: edge.source,
        target: edge.target,
        style: {
          stroke: selected
            ? "#5eead4"
            : confirmed
              ? `rgba(94, 234, 212, ${Math.min(0.25 + edge.confidence * 0.45, 0.7)})`
              : "rgba(148, 163, 184, 0.28)",
          strokeWidth: selected ? 2.4 : Math.min(0.8 + edge.weight * 0.25, 2),
          strokeDasharray: confirmed ? undefined : "4 4",
        },
        animated: false,
      };
    });
  return { nodes, edges };
}

function EvidenceList({ evidence }: { evidence: GraphEvidence[] }) {
  if (evidence.length === 0) {
    return (
      <p className="text-[11px] text-muted">
        No source evidence — this relationship was added manually.
      </p>
    );
  }
  return (
    <div className="space-y-2">
      {evidence.map((item) => (
        <a
          key={`${item.chunk_id}-${item.char_start}`}
          href={`/documents?focus=${item.document_id}`}
          className="block rounded-md border border-line bg-canvas/50 px-3 py-2 hover:border-signal/30"
        >
          <div className="mb-1 flex items-center justify-between gap-2">
            <span className="truncate text-[11px] text-ink">{item.document_title}</span>
            <Badge tone={item.origin === "confirmed" ? "ready" : "neutral"}>
              {item.origin}
            </Badge>
          </div>
          <p className="line-clamp-3 break-words text-[11px] leading-snug text-muted">
            “{item.quote}”
          </p>
          <p className="mt-1 text-[10px] text-muted">
            {item.location} · {Math.round(item.confidence * 100)}% confidence
          </p>
        </a>
      ))}
    </div>
  );
}

function StatisticsPanel({ stats }: { stats: GraphStats }) {
  const kindEntries = Object.entries(stats.by_kind ?? {}).sort((a, b) => b[1] - a[1]);
  const relationEntries = Object.entries(stats.by_relation ?? {}).sort((a, b) => b[1] - a[1]);
  const kindMax = Math.max(1, ...kindEntries.map(([, count]) => count));
  const relationMax = Math.max(1, ...relationEntries.map(([, count]) => count));
  return (
    <Card>
      <CardHeader className="flex items-center justify-between">
        <div>
          <p className="text-sm font-medium">Graph statistics</p>
          <p className="mt-0.5 text-[11px] text-muted">
            {stats.node_count} nodes · {stats.edge_count} relationships ·{" "}
            {stats.confirmed_edges} confirmed · {stats.inferred_edges} inferred
          </p>
        </div>
        {typeof stats.average_degree === "number" ? (
          <Badge tone="neutral">avg degree {stats.average_degree}</Badge>
        ) : null}
      </CardHeader>
      <CardBody className="grid gap-5 sm:grid-cols-2">
        <div>
          <p className="mb-2 text-[10px] uppercase tracking-[0.18em] text-muted">Nodes by type</p>
          <div className="space-y-1.5">
            {kindEntries.map(([kind, count]) => (
              <div key={kind} className="flex items-center gap-2 text-[11px]">
                <span className="w-28 shrink-0 truncate text-muted">
                  {KIND_META[kind]?.label ?? kind}
                </span>
                <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-line/60">
                  <div
                    className="h-full rounded-full"
                    style={{
                      width: `${(count / kindMax) * 100}%`,
                      background: kindColor(kind),
                    }}
                  />
                </div>
                <span className="w-8 text-right font-mono text-[10px] text-muted">{count}</span>
              </div>
            ))}
          </div>
        </div>
        <div>
          <p className="mb-2 text-[10px] uppercase tracking-[0.18em] text-muted">
            Relationships by type
          </p>
          <div className="space-y-1.5">
            {relationEntries.map(([relation, count]) => (
              <div key={relation} className="flex items-center gap-2 text-[11px]">
                <span className="w-28 shrink-0 truncate text-muted">
                  {relationLabel(relation)}
                </span>
                <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-line/60">
                  <div
                    className="h-full rounded-full bg-signal/60"
                    style={{ width: `${(count / relationMax) * 100}%` }}
                  />
                </div>
                <span className="w-8 text-right font-mono text-[10px] text-muted">{count}</span>
              </div>
            ))}
          </div>
        </div>
      </CardBody>
    </Card>
  );
}

function GraphExplorer() {
  const [graph, setGraph] = useState<GraphData | null>(null);
  const [stats, setStats] = useState<GraphStats | null>(null);
  const [corrections, setCorrections] = useState<GraphCorrection[]>([]);
  const [detail, setDetail] = useState<EntityDetail | null>(null);
  const [edgeDetail, setEdgeDetail] = useState<EdgeDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const [filterQuery, setFilterQuery] = useState("");
  const [debouncedQuery, setDebouncedQuery] = useState("");
  const [kinds, setKinds] = useState<string[]>([]);
  const [relation, setRelation] = useState("");
  const [origin, setOrigin] = useState("all");
  const [minConfidence, setMinConfidence] = useState(0);
  const [limit, setLimit] = useState(INITIAL_LIMIT);

  const [finder, setFinder] = useState("");
  const [results, setResults] = useState<GraphNode[]>([]);
  const [focusId, setFocusId] = useState<string | null>(null);
  const [anchorId, setAnchorId] = useState<string | null>(null);

  const [mergeTarget, setMergeTarget] = useState("");
  const [deleteReason, setDeleteReason] = useState("");
  const [topicName, setTopicName] = useState("");

  const positionsRef = useRef<Map<string, XYPosition>>(new Map());
  const { setCenter } = useReactFlow();

  useEffect(() => {
    const timer = setTimeout(() => setDebouncedQuery(filterQuery.trim()), 300);
    return () => clearTimeout(timer);
  }, [filterQuery]);

  const load = useCallback(async () => {
    const params = new URLSearchParams();
    params.set("limit", String(limit));
    if (debouncedQuery) params.set("q", debouncedQuery);
    if (kinds.length) params.set("kinds", kinds.join(","));
    if (relation) params.set("relations", relation);
    if (origin !== "all") params.set("origin", origin);
    if (minConfidence > 0) params.set("min_confidence", String(minConfidence));
    try {
      const data = await api<GraphData>(`/graph?${params.toString()}`);
      setGraph(data);
      setError(null);
    } catch (err) {
      setError((err as Error).message);
    }
  }, [debouncedQuery, kinds, relation, origin, minConfidence, limit]);

  useEffect(() => {
    void load();
  }, [load]);

  const refreshMeta = useCallback(async () => {
    try {
      const [nextStats, log] = await Promise.all([
        api<GraphStats>("/graph/stats"),
        api<{ items: GraphCorrection[] }>("/graph/corrections?limit=8"),
      ]);
      setStats(nextStats);
      setCorrections(log.items);
    } catch {
      /* statistics are supplementary; the graph itself already reported any error */
    }
  }, []);

  useEffect(() => {
    void refreshMeta();
  }, [refreshMeta]);

  useEffect(() => {
    if (!finder.trim()) {
      setResults([]);
      return;
    }
    const timer = setTimeout(() => {
      api<{ nodes: GraphNode[] }>(`/graph/search?q=${encodeURIComponent(finder.trim())}`)
        .then((payload) => setResults(payload.nodes))
        .catch(() => setResults([]));
    }, 250);
    return () => clearTimeout(timer);
  }, [finder]);

  const positions = useMemo(() => {
    if (!graph) return new Map<string, XYPosition>();
    return placeNodes(graph.nodes, positionsRef.current, anchorId);
  }, [graph, anchorId]);

  const flow = useMemo(
    () => (graph ? buildFlow(graph, positions, detail?.id ?? null, edgeDetail?.id ?? null) : null),
    [graph, positions, detail?.id, edgeDetail?.id],
  );

  useEffect(() => {
    if (!focusId) return;
    const point = positions.get(focusId);
    if (point) setCenter(point.x + 70, point.y + 20, { zoom: 1.15, duration: 450 });
  }, [focusId, positions, setCenter]);

  const selectEntity = useCallback(async (entityId: string) => {
    setEdgeDetail(null);
    setMergeTarget("");
    try {
      const payload = await api<EntityDetail>(`/graph/entities/${entityId}`);
      setDetail(payload);
      setFocusId(entityId);
    } catch (err) {
      setError((err as Error).message);
    }
  }, []);

  const openSearchResult = useCallback(
    async (node: GraphNode) => {
      setFinder("");
      setResults([]);
      setDetail(null);
      if (graph && !graph.nodes.some((item) => item.id === node.id)) {
        try {
          const extra = await api<{ nodes: GraphNode[]; edges: GraphEdge[] }>(
            `/graph/entities/${node.id}/expand?limit=40`,
          );
          setGraph((previous) => {
            if (!previous) return previous;
            const nodeIds = new Set(previous.nodes.map((item) => item.id));
            const edgeIds = new Set(previous.edges.map((item) => item.id));
            return {
              ...previous,
              nodes: [...previous.nodes, ...extra.nodes.filter((item) => !nodeIds.has(item.id))],
              edges: [...previous.edges, ...extra.edges.filter((item) => !edgeIds.has(item.id))],
            };
          });
          setAnchorId(node.id);
        } catch {
          /* node can still be shown without its neighbours */
        }
      }
      await selectEntity(node.id);
    },
    [graph, selectEntity],
  );

  const selectEdge = useCallback(
    async (edgeId: string, sourceId: string) => {
      try {
        const payload = await api<EdgeDetail>(`/graph/edges/${edgeId}`);
        setEdgeDetail(payload);
        if (!detail || detail.id !== payload.source) {
          const entity = await api<EntityDetail>(`/graph/entities/${sourceId}`);
          setDetail(entity);
        }
      } catch (err) {
        setError((err as Error).message);
      }
    },
    [detail],
  );

  const onNodeClick: NodeMouseHandler = useCallback(
    (_, node) => {
      void selectEntity(node.id);
    },
    [selectEntity],
  );

  const onEdgeClick: EdgeMouseHandler = useCallback(
    (_, edge) => {
      void selectEdge(edge.id, edge.source);
    },
    [selectEdge],
  );

  const onNodeDoubleClick: NodeMouseHandler = useCallback(
    async (_, node) => {
      try {
        setBusy(true);
        const extra = await api<{ nodes: GraphNode[]; edges: GraphEdge[] }>(
          `/graph/entities/${node.id}/expand?limit=40`,
        );
        setGraph((previous) => {
          if (!previous) return previous;
          const nodeIds = new Set(previous.nodes.map((item) => item.id));
          const edgeIds = new Set(previous.edges.map((item) => item.id));
          return {
            ...previous,
            nodes: [...previous.nodes, ...extra.nodes.filter((item) => !nodeIds.has(item.id))],
            edges: [...previous.edges, ...extra.edges.filter((item) => !edgeIds.has(item.id))],
          };
        });
        setAnchorId(node.id);
        setNotice(`Expanded ${node.data.label as string}: ${extra.nodes.length} neighbours`);
      } catch (err) {
        setError((err as Error).message);
      } finally {
        setBusy(false);
      }
    },
    [],
  );

  const afterCorrection = useCallback(
    async (message: string) => {
      setNotice(message);
      await Promise.all([load(), refreshMeta()]);
      if (detail) await selectEntity(detail.id);
    },
    [load, refreshMeta, detail, selectEntity],
  );

  const confirmEdge = useCallback(async () => {
    if (!edgeDetail) return;
    try {
      setBusy(true);
      await api(`/graph/edges/${edgeDetail.id}`, {
        method: "PATCH",
        body: JSON.stringify({
          origin: "confirmed",
          confidence: Math.max(edgeDetail.confidence, 0.95),
        }),
      });
      setEdgeDetail(null);
      await afterCorrection("Relationship marked confirmed");
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }, [edgeDetail, afterCorrection]);

  const deleteEdge = useCallback(async () => {
    if (!edgeDetail) return;
    try {
      setBusy(true);
      const suffix = deleteReason.trim()
        ? `?reason=${encodeURIComponent(deleteReason.trim())}`
        : "";
      await api(`/graph/edges/${edgeDetail.id}${suffix}`, { method: "DELETE" });
      setEdgeDetail(null);
      setDeleteReason("");
      await afterCorrection("Relationship deleted; it will not be recreated on re-index");
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }, [edgeDetail, deleteReason, afterCorrection]);

  const approveTopic = useCallback(async () => {
    if (!detail) return;
    try {
      setBusy(true);
      await api(`/graph/entities/${detail.id}/approve-topic`, {
        method: "POST",
        body: JSON.stringify({}),
      });
      await Promise.all([load(), refreshMeta()]);
      setNotice(`Approved “${detail.name}” as a topic`);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }, [detail, load, refreshMeta]);

  const mergeEntity = useCallback(async () => {
    if (!detail || !mergeTarget) return;
    try {
      setBusy(true);
      await api(`/graph/entities/${detail.id}/merge`, {
        method: "POST",
        body: JSON.stringify({ into_id: mergeTarget }),
      });
      setMergeTarget("");
      await Promise.all([load(), refreshMeta()]);
      await selectEntity(mergeTarget);
      setNotice("Nodes merged; aliases and evidence moved to the target");
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }, [detail, mergeTarget, load, refreshMeta, selectEntity]);

  const createTopic = useCallback(async () => {
    if (!topicName.trim()) return;
    try {
      setBusy(true);
      await api("/graph/topics", {
        method: "POST",
        body: JSON.stringify({
          name: topicName.trim(),
          related_entity_id: detail?.id ?? null,
        }),
      });
      setTopicName("");
      await Promise.all([load(), refreshMeta()]);
      setNotice("Topic approved and added to the graph");
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }, [topicName, detail, load, refreshMeta]);

  const resetFilters = useCallback(() => {
    setFilterQuery("");
    setKinds([]);
    setRelation("");
    setOrigin("all");
    setMinConfidence(0);
  }, []);

  const activeFilters =
    Boolean(debouncedQuery) ||
    kinds.length > 0 ||
    Boolean(relation) ||
    origin !== "all" ||
    minConfidence > 0;

  return (
    <div>
      <PageHeader
        eyebrow="Connections"
        title="Knowledge graph"
        description="Source-grounded nodes and relationships. Every confirmed edge keeps the sentence that stated it; inferred links are marked and never presented as facts."
        actions={
          <div className="flex items-center gap-2">
            <select
              value={limit}
              onChange={(event) => setLimit(Number(event.target.value))}
              className="focus-ring h-9 rounded-md border border-line bg-canvas/70 px-2.5 text-xs"
            >
              <option value={80}>80 nodes</option>
              <option value={120}>120 nodes</option>
              <option value={200}>200 nodes</option>
              <option value={300}>300 nodes</option>
            </select>
          </div>
        }
      />

      {error ? <ErrorPanel message={error} /> : null}

      <div className="mt-4 space-y-3">
        <div className="flex flex-wrap items-center gap-2 rounded-xl border border-line bg-panel/60 px-3 py-2">
          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted" />
            <input
              value={finder}
              onChange={(event) => setFinder(event.target.value)}
              placeholder="Find a node…"
              aria-label="Find a node"
              className="focus-ring h-8 w-48 rounded-md border border-line bg-canvas/70 pl-8 pr-2 text-xs text-ink placeholder:text-muted"
            />
            {results.length > 0 ? (
              <div className="absolute left-0 top-9 z-20 w-72 overflow-hidden rounded-md border border-line bg-panel shadow-xl">
                {results.map((node) => (
                  <button
                    key={node.id}
                    onClick={() => void openSearchResult(node)}
                    className="flex w-full items-center justify-between gap-2 border-b border-line/60 px-3 py-2 text-left text-[11px] last:border-0 hover:bg-raised"
                  >
                    <span className="truncate text-ink">{node.name}</span>
                    <span className="shrink-0 text-[10px] text-muted">{node.kind}</span>
                  </button>
                ))}
              </div>
            ) : null}
          </div>

          <div className="relative">
            <Filter className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted" />
            <input
              value={filterQuery}
              onChange={(event) => setFilterQuery(event.target.value)}
              placeholder="Filter by name…"
              aria-label="Filter graph by name"
              className="focus-ring h-8 w-44 rounded-md border border-line bg-canvas/70 pl-8 pr-2 text-xs text-ink placeholder:text-muted"
            />
          </div>

          <select
            value={relation}
            onChange={(event) => setRelation(event.target.value)}
            aria-label="Filter by relationship"
            className="focus-ring h-8 rounded-md border border-line bg-canvas/70 px-2 text-xs text-ink"
          >
            <option value="">All relationships</option>
            {RELATIONS.map((item) => (
              <option key={item} value={item}>
                {relationLabel(item)}
              </option>
            ))}
          </select>

          <select
            value={origin}
            onChange={(event) => setOrigin(event.target.value)}
            aria-label="Filter by evidence origin"
            className="focus-ring h-8 rounded-md border border-line bg-canvas/70 px-2 text-xs text-ink"
          >
            <option value="all">Confirmed + inferred</option>
            <option value="confirmed">Confirmed only</option>
            <option value="inferred">Inferred only</option>
          </select>

          <label className="flex items-center gap-2 text-[10px] uppercase tracking-[0.12em] text-muted">
            min conf
            <input
              type="range"
              min={0}
              max={0.9}
              step={0.05}
              value={minConfidence}
              onChange={(event) => setMinConfidence(Number(event.target.value))}
              className="accent-signal"
            />
            <span className="w-8 font-mono text-[10px] text-ink">
              {Math.round(minConfidence * 100)}%
            </span>
          </label>

          {activeFilters ? (
            <button
              onClick={resetFilters}
              className="focus-ring ml-auto inline-flex items-center gap-1 rounded-md border border-line px-2 py-1 text-[11px] text-muted hover:text-ink"
            >
              <RotateCcw className="h-3 w-3" /> Reset
            </button>
          ) : null}
        </div>

        <div className="flex flex-wrap gap-1.5">
          {KIND_ORDER.map((kind) => {
            const active = kinds.includes(kind);
            return (
              <button
                key={kind}
                onClick={() =>
                  setKinds((previous) =>
                    previous.includes(kind)
                      ? previous.filter((item) => item !== kind)
                      : [...previous, kind],
                  )
                }
                aria-pressed={active}
                className="focus-ring inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[10px] uppercase tracking-wide"
                style={{
                  borderColor: active ? kindColor(kind) : "#2a3138",
                  color: active ? kindColor(kind) : "#8b97a3",
                  background: active ? `${kindColor(kind)}12` : "transparent",
                }}
              >
                <span
                  className="h-1.5 w-1.5 rounded-full"
                  style={{ background: kindColor(kind) }}
                />
                {KIND_META[kind]?.label ?? kind}
              </button>
            );
          })}
        </div>
      </div>

      {notice ? (
        <p className="mt-3 rounded-md border border-signal/20 bg-signal/5 px-3 py-2 text-[11px] text-signal">
          {notice}
        </p>
      ) : null}

      {!graph ? <div className="mt-4"><LoadingPanel label="Building graph" /></div> : null}

      {graph && graph.nodes.length === 0 ? (
        <div className="mt-4">
          <EmptyState
            title={activeFilters ? "No nodes match these filters" : "No graph yet"}
            description={
              activeFilters
                ? "Relax the filters or clear the name search to see the rest of the graph."
                : "Index documents that mention technologies, projects, symbols or people. Cortex extracts nodes and relationships from the text."
            }
            action={
              activeFilters ? (
                <button
                  onClick={resetFilters}
                  className="focus-ring rounded-md border border-line px-3 py-1.5 text-xs text-ink hover:border-signal/40"
                >
                  Reset filters
                </button>
              ) : undefined
            }
          />
        </div>
      ) : null}

      {graph && graph.nodes.length > 0 && flow ? (
        <div className="mt-4 grid gap-4 xl:grid-cols-[minmax(0,1fr)_370px]">
          <div className="space-y-4">
            <Card className="overflow-hidden">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-line px-4 py-2 text-[11px] text-muted">
                <span className="inline-flex items-center gap-1.5">
                  <Share2 className="h-3.5 w-3.5 text-signal/70" />
                  {graph.nodes.length} nodes · {graph.edges.length} relationships
                </span>
                <span className="text-muted">click a node or relationship · double-click a node to expand</span>
                {graph.stats.truncated ? (
                  <Badge tone="neutral">node limit reached</Badge>
                ) : null}
                {busy ? <span className="text-signal">working…</span> : null}
              </div>
              <div className="h-[460px] w-full flow sm:h-[620px]">
                <ReactFlow
                  nodes={flow.nodes}
                  edges={flow.edges}
                  fitView
                  minZoom={0.15}
                  maxZoom={1.8}
                  proOptions={{ hideAttribution: true }}
                  onNodeClick={onNodeClick}
                  onEdgeClick={onEdgeClick}
                  onNodeDoubleClick={onNodeDoubleClick}
                  nodesDraggable
                  nodesConnectable={false}
                  elementsSelectable
                  colorMode="dark"
                >
                  <Background color="#1b2027" gap={28} size={1} />
                  <Controls showInteractive={false} />
                </ReactFlow>
              </div>
            </Card>

            {stats ? <StatisticsPanel stats={stats} /> : null}

            {corrections.length > 0 ? (
              <Card>
                <CardHeader>
                  <p className="text-sm font-medium">Recent corrections</p>
                  <p className="mt-0.5 text-[11px] text-muted">
                    Every human change to the graph is recorded and kept across re-indexing.
                  </p>
                </CardHeader>
                <CardBody className="space-y-2">
                  {corrections.map((item) => (
                    <div key={item.id} className="flex items-start justify-between gap-3 text-[11px]">
                      <div>
                        <p className="text-ink">{item.action}</p>
                        <p className="text-muted">
                          {String(item.detail.source ?? item.detail.name ?? item.resource_id)}
                          {item.detail.target ? ` → ${String(item.detail.target)}` : ""}
                          {item.detail.into ? ` → ${String(item.detail.into)}` : ""}
                        </p>
                      </div>
                      <span className="shrink-0 font-mono text-[10px] text-muted">
                        {item.created_at ? item.created_at.slice(0, 16).replace("T", " ") : ""}
                      </span>
                    </div>
                  ))}
                </CardBody>
              </Card>
            ) : null}
          </div>

          <div className="flex flex-col gap-4">
            <Card className="order-last h-fit">
              <CardHeader>
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <p className="text-sm font-medium">{detail ? detail.name : "Select a node"}</p>
                    <p className="mt-0.5 text-[11px] text-muted">
                      {detail
                        ? `${detail.kind} · ${detail.mention_count} mentions · ${detail.degree} connections`
                        : "Node details, evidence and corrections appear here."}
                    </p>
                  </div>
                  {detail ? (
                    <Badge tone={detail.origin === "manual" ? "processing" : "neutral"}>
                      {detail.origin ?? "extracted"}
                    </Badge>
                  ) : null}
                </div>
              </CardHeader>
              <CardBody className="space-y-4">
                {!detail ? (
                  <p className="text-xs leading-relaxed text-muted">
                    Every node is backed by indexed content. Choose one on the canvas or use the
                    finder above.
                  </p>
                ) : (
                  <>
                    {detail.aliases && detail.aliases.length > 0 ? (
                      <p className="text-[11px] text-muted">
                        Also known as: <span className="text-ink">{detail.aliases.join(", ")}</span>
                      </p>
                    ) : null}
                    {detail.description ? (
                      <p className="text-[11px] leading-relaxed text-muted">{detail.description}</p>
                    ) : null}
                    {detail.source_document ? (
                      <a
                        href={`/documents?focus=${detail.source_document.id}`}
                        className="inline-block text-[11px] text-signal hover:underline"
                      >
                        Open source document · {detail.source_document.title}
                      </a>
                    ) : null}

                    <div className="flex flex-wrap gap-1.5">
                      <button
                        onClick={async () => {
                          try {
                            setBusy(true);
                            const extra = await api<{ nodes: GraphNode[]; edges: GraphEdge[] }>(
                              `/graph/entities/${detail.id}/expand?limit=40`,
                            );
                            setGraph((previous) => {
                              if (!previous) return previous;
                              const nodeIds = new Set(previous.nodes.map((item) => item.id));
                              const edgeIds = new Set(previous.edges.map((item) => item.id));
                              return {
                                ...previous,
                                nodes: [
                                  ...previous.nodes,
                                  ...extra.nodes.filter((item) => !nodeIds.has(item.id)),
                                ],
                                edges: [
                                  ...previous.edges,
                                  ...extra.edges.filter((item) => !edgeIds.has(item.id)),
                                ],
                              };
                            });
                            setAnchorId(detail.id);
                            setNotice(`Added ${extra.nodes.length} neighbours`);
                          } catch (err) {
                            setError((err as Error).message);
                          } finally {
                            setBusy(false);
                          }
                        }}
                        className="focus-ring inline-flex items-center gap-1 rounded-md border border-line px-2 py-1 text-[11px] text-muted hover:text-ink"
                      >
                        <Expand className="h-3 w-3" /> Expand
                      </button>
                      <button
                        onClick={() => void approveTopic()}
                        className="focus-ring inline-flex items-center gap-1 rounded-md border border-line px-2 py-1 text-[11px] text-muted hover:text-ink"
                      >
                        <Tags className="h-3 w-3" /> Approve as topic
                      </button>
                    </div>

                    {detail.neighbours.length > 0 ? (
                      <div className="space-y-1.5">
                        <p className="text-[10px] uppercase tracking-[0.18em] text-muted">
                          Merge duplicate into
                        </p>
                        <div className="flex gap-1.5">
                          <select
                            value={mergeTarget}
                            onChange={(event) => setMergeTarget(event.target.value)}
                            className="focus-ring h-8 min-w-0 flex-1 rounded-md border border-line bg-canvas/70 px-2 text-[11px] text-ink"
                          >
                            <option value="">Choose target node…</option>
                            {detail.neighbours.map((neighbour) => (
                              <option key={neighbour.id} value={neighbour.id}>
                                {neighbour.name}
                              </option>
                            ))}
                          </select>
                          <button
                            onClick={() => void mergeEntity()}
                            disabled={!mergeTarget || busy}
                            className="focus-ring inline-flex items-center gap-1 rounded-md border border-line px-2 py-1 text-[11px] text-muted hover:text-ink disabled:opacity-40"
                          >
                            <GitMerge className="h-3 w-3" /> Merge
                          </button>
                        </div>
                        <p className="text-[10px] text-muted">
                          Merging moves aliases, mentions and evidence into the target; this node is
                          hidden afterwards.
                        </p>
                      </div>
                    ) : null}

                    <div>
                      <p className="mb-2 text-[10px] uppercase tracking-[0.18em] text-muted">
                        Relationships
                      </p>
                      <div className="space-y-1.5">
                        {detail.relationships.map((item) => (
                          <button
                            key={item.id}
                            onClick={() => void selectEdge(item.id, detail.id)}
                            className={`block w-full rounded-md border px-2.5 py-2 text-left text-[11px] transition-colors ${
                              edgeDetail?.id === item.id
                                ? "border-signal/50 bg-signal/5"
                                : "border-line hover:border-signal/30"
                            }`}
                          >
                            <div className="flex items-center justify-between gap-2">
                              <span className="truncate text-ink">
                                {item.direction === "outgoing" ? "→ " : "← "}
                                {item.other.name}
                              </span>
                              <span className="shrink-0 text-[10px] text-muted">
                                {relationLabel(item.relation)}
                              </span>
                            </div>
                            <p className="mt-0.5 text-[10px] text-muted">
                              {item.origin} · {Math.round(item.confidence * 100)}% ·{" "}
                              {item.evidence_count} evidence
                            </p>
                          </button>
                        ))}
                        {detail.relationships.length === 0 ? (
                          <p className="text-xs text-muted">No relationships yet.</p>
                        ) : null}
                      </div>
                    </div>
                  </>
                )}
              </CardBody>
            </Card>

            {edgeDetail ? (
              <Card className="order-first h-fit border-signal/30">
                <CardHeader>
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <p className="text-sm font-medium">
                        {edgeDetail.source_node.name} → {edgeDetail.target_node.name}
                      </p>
                      <p className="mt-0.5 text-[11px] text-muted">
                        {relationLabel(edgeDetail.relation)} · {edgeDetail.origin} ·{" "}
                        {Math.round(edgeDetail.confidence * 100)}% confidence
                      </p>
                    </div>
                    <Badge tone={edgeDetail.origin === "confirmed" ? "ready" : "processing"}>
                      {edgeDetail.origin}
                    </Badge>
                  </div>
                </CardHeader>
                <CardBody className="space-y-3">
                  <p className="text-[10px] uppercase tracking-[0.18em] text-muted">
                    Source evidence
                  </p>
                  <EvidenceList evidence={edgeDetail.evidence} />

                  <div className="flex flex-wrap gap-1.5">
                    <button
                      onClick={() => void confirmEdge()}
                      disabled={busy}
                      className="focus-ring inline-flex items-center gap-1 rounded-md border border-signal/40 bg-signal/10 px-2 py-1 text-[11px] text-signal disabled:opacity-40"
                    >
                      <Check className="h-3 w-3" /> Mark confirmed
                    </button>
                  </div>

                  <div className="space-y-1.5 border-t border-line pt-3">
                    <p className="text-[10px] uppercase tracking-[0.18em] text-muted">
                      Delete relationship
                    </p>
                    <input
                      value={deleteReason}
                      onChange={(event) => setDeleteReason(event.target.value)}
                      placeholder="Reason (stored in the audit log)"
                      className="focus-ring h-8 w-full rounded-md border border-line bg-canvas/70 px-2 text-[11px] text-ink placeholder:text-muted"
                    />
                    <button
                      onClick={() => void deleteEdge()}
                      disabled={busy}
                      className="focus-ring inline-flex items-center gap-1 rounded-md border border-danger/40 bg-danger/10 px-2 py-1 text-[11px] text-danger disabled:opacity-40"
                    >
                      <Trash2 className="h-3 w-3" /> Delete and suppress
                    </button>
                    <p className="text-[10px] text-muted">
                      A deleted relationship is remembered and will not come back when the
                      document is re-indexed.
                    </p>
                  </div>
                </CardBody>
              </Card>
            ) : (
              <Card className="order-first">
                <CardHeader>
                  <p className="text-sm font-medium">Add an approved topic</p>
                  <p className="mt-0.5 text-[11px] text-muted">
                    Topics are human-approved nodes. Optionally link the topic to the selected
                    node.
                  </p>
                </CardHeader>
                <CardBody className="flex gap-1.5">
                  <input
                    value={topicName}
                    onChange={(event) => setTopicName(event.target.value)}
                    placeholder="e.g. Release readiness"
                    className="focus-ring h-8 min-w-0 flex-1 rounded-md border border-line bg-canvas/70 px-2 text-[11px] text-ink placeholder:text-muted"
                  />
                  <button
                    onClick={() => void createTopic()}
                    disabled={!topicName.trim() || busy}
                    className="focus-ring inline-flex items-center gap-1 rounded-md border border-line px-2 py-1 text-[11px] text-muted hover:text-ink disabled:opacity-40"
                  >
                    <Plus className="h-3 w-3" /> Add
                  </button>
                </CardBody>
              </Card>
            )}
          </div>
        </div>
      ) : null}
    </div>
  );
}

export default function GraphPage() {
  return (
    <ReactFlowProvider>
      <GraphExplorer />
    </ReactFlowProvider>
  );
}
