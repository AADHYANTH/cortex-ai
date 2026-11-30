export type Document = {
  id: string;
  title: string;
  original_filename: string;
  mime_type: string;
  byte_size: number;
  page_count: number;
  status: string;
  error: string | null;
  metadata: Record<string, unknown>;
  chunk_count: number;
  created_at: string;
  updated_at: string;
};

export type Chunk = {
  id: string;
  ordinal: number;
  content: string;
  heading_path: string;
  page_from: number | null;
  page_to: number | null;
  line_from: number | null;
  line_to: number | null;
  token_count: number;
};

export type SearchHit = {
  chunk_id: string;
  document_id: string;
  document_title: string;
  mime_type: string;
  ordinal: number;
  heading_path: string;
  page_from: number | null;
  page_to: number | null;
  line_from: number | null;
  line_to: number | null;
  location: string;
  space_id: string | null;
  space_name: string | null;
  source_id: string | null;
  source_name: string | null;
  score: number;
  vector_score: number | null;
  keyword_score: number | null;
  rerank_score: number | null;
  snippet: string;
  highlights: string[];
  matched_by: string[];
};

export type SearchResponse = {
  query: string;
  mode: string;
  fusion: string;
  total: number;
  took_ms: number;
  results: SearchHit[];
  plan: {
    original?: string;
    search_text?: string;
    intent?: string;
    expansions?: string[];
    followup?: boolean;
    rewrite?: string | null;
  };
  timings: Record<string, number>;
  candidates: number;
  stale_documents: number;
  note: string;
};

export type Space = {
  id: string;
  name: string;
  slug: string;
  description: string;
  is_private: boolean;
  document_count: number;
  granted_user_ids: string[];
  created_at: string;
};

export type Citation = {
  marker: number;
  chunk_id: string;
  document_id: string;
  document_title: string;
  heading_path: string;
  page: number | null;
  page_to: number | null;
  line_from: number | null;
  line_to: number | null;
  snippet: string;
  score: number;
};

export type ChatResponse = {
  conversation_id: string;
  message_id: string;
  answer: string;
  mode: string;
  model: string | null;
  citations: Citation[];
  degraded_reason: string | null;
  latency_ms: number;
};

export type Conversation = {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
};

export type Message = {
  id: string;
  role: "user" | "assistant";
  content: string;
  citations: Citation[];
  mode: string;
  created_at: string;
};

export type Stats = {
  documents: number;
  chunks: number;
  entities: number;
  conversations: number;
  sources: number;
  storage_bytes: number;
  last_ingested_at: string | null;
};

export type GraphNode = {
  id: string;
  name: string;
  kind: string;
  mention_count: number;
  degree?: number;
  origin?: string;
  confidence?: number;
  is_approved?: boolean;
  aliases?: string[];
  description?: string;
  document_id?: string | null;
};

export type GraphEdge = {
  id: string;
  source: string;
  target: string;
  relation: string;
  weight: number;
  origin: "confirmed" | "inferred";
  confidence: number;
  evidence_count: number;
};

export type GraphEvidence = {
  chunk_id: string;
  document_id: string;
  document_title: string;
  quote: string;
  char_start: number;
  char_end: number;
  location: string;
  origin: string;
  confidence: number;
};

export type GraphStats = {
  node_count: number;
  edge_count: number;
  by_kind: Record<string, number>;
  by_relation: Record<string, number>;
  confirmed_edges: number;
  inferred_edges: number;
  documents?: number;
  topics?: number;
  average_degree?: number;
  top_entities?: GraphNode[];
  truncated?: boolean;
  by_origin?: Record<string, number>;
  filters?: Record<string, unknown>;
};

export type GraphData = { nodes: GraphNode[]; edges: GraphEdge[]; stats: GraphStats };

export type EntityRelationship = GraphEdge & {
  direction: "incoming" | "outgoing";
  other: Pick<GraphNode, "id" | "name" | "kind" | "mention_count">;
  evidence: GraphEvidence[];
};

export type EntityDetail = GraphNode & {
  degree: number;
  relationships: EntityRelationship[];
  neighbours: GraphNode[];
  source_document: { id: string; title: string } | null;
};

export type EdgeDetail = GraphEdge & {
  source_node: GraphNode;
  target_node: GraphNode;
  evidence: GraphEvidence[];
};

export type GraphCorrection = {
  id: string;
  action: string;
  resource_type: string;
  resource_id: string;
  detail: Record<string, unknown>;
  created_at: string | null;
};

export type AuditEntry = {
  id: string;
  action: string;
  resource_type: string;
  resource_id: string;
  detail: Record<string, unknown>;
  ip: string;
  created_at: string;
};

export type MemoryItem = {
  id: string;
  content: string;
  is_active: boolean;
  created_at: string;
};

export type User = {
  id: string;
  email: string;
  display_name: string;
  workspace_id: string;
  workspace_name: string;
};

export type ResearchStageStatus = "pending" | "running" | "completed" | "failed";

export type ResearchStage = {
  key: string;
  ordinal: number;
  status: ResearchStageStatus;
  attempt: number;
  duration_ms: number | null;
  error: string | null;
  output: Record<string, unknown> | null;
  skipped: boolean;
  started_at: string | null;
  finished_at: string | null;
};

export type ResearchRun = {
  id: string;
  project_id: string;
  mode: string;
  template: string;
  status: string;
  cursor: number;
  stage_count: number;
  progress: number;
  error: string | null;
  stats: Record<string, unknown> | null;
  plan: Record<string, unknown> | null;
  coverage: ResearchCoverage;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  question: string | null;
  title: string | null;
};

export type ResearchRunDetail = ResearchRun & {
  stages: ResearchStage[];
  findings: ResearchFinding[];
  gaps: ResearchGap[];
  report: ResearchReport | null;
  active: boolean;
};

export type ResearchCoverage = {
  coverage_ratio?: number;
  evidence_total?: number;
  relevant_total?: number;
  per_subquestion?: { subquestion: string; covered: boolean; evidence: number }[];
  gaps?: string[];
};

export type ResearchFinding = {
  subquestion?: string;
  statement?: string;
  insufficient?: boolean;
  markers?: number[];
  evidence_ids?: string[];
  confidence?: number;
  [key: string]: unknown;
};

export type ResearchProject = {
  id: string;
  title: string;
  question: string;
  mode: string;
  template: string;
  space_ids: string[];
  source_ids: string[];
  options: { depth?: number; comparison_criteria?: string[] } | null;
  status: string;
  created_at: string;
  updated_at: string;
  latest_run: { id: string; status: string; created_at: string } | null;
};

export type ResearchProjectDetail = ResearchProject & { runs: ResearchRun[] };

export type ResearchTemplate = { key: string; label: string; sections: string[] };
export type ResearchModeOption = { key: string; label: string; description: string };

export type ResearchEvidence = {
  id: string;
  marker: number;
  subquestion: string;
  document_id: string | null;
  document_title: string;
  heading_path: string;
  quote: string;
  snippet: string;
  location: string;
  page_from: number | null;
  page_to: number | null;
  line_from: number | null;
  line_to: number | null;
  score: number;
  retrieval_query: string;
  retrieval_mode: string;
};

export type ResearchComparisonCell = {
  entity: string;
  criterion: string;
  value: string;
  confidence: number;
  evidence_ids: string[];
  source: string;
};

export type ResearchComparison = {
  entities: string[];
  criteria: string[];
  filled_cells: number;
  cells: number;
  matrix: ResearchComparisonCell[];
};

export type ResearchContradiction = {
  id: string;
  topic: string;
  kind: string;
  severity: string;
  statement_a: string;
  statement_b: string;
  evidence_a_id: string | null;
  evidence_b_id: string | null;
  explanation: string;
  is_confirmed: boolean;
};

export type ResearchGap = {
  id: string;
  question: string;
  kind: string;
  severity: string;
  status: string;
  attempts: number;
  resolution: string | null;
};

export type ResearchReport = {
  id: string;
  run_id: string;
  template: string;
  title: string;
  markdown: string;
  sections: { title: string; kind: string; paragraphs: string[]; bullets: string[] }[];
  citation_audit: { markers_total?: number; markers_valid?: number; unsupported_claim_rate?: number };
  word_count: number;
  created_at: string;
  markers: number[];
};

export type ResearchCitationCheck = {
  marker: number;
  claim: string;
  evidence_id: string | null;
  status: string;
  semantic_support: number;
  overlap: number;
  detail: string;
};
