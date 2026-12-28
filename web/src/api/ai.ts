import { apiClient, createUuid, formatIfMatch, readCookie } from './client';
import type { RequestOptions } from './client';
import { trackWorkspaceRevision } from './modules';

export interface AiSettings {
  provider: string;
  model: string;
  base_url: string;
  enabled: boolean;
  configured: boolean;
  model_configured: boolean;
  has_api_key: boolean;
  key_source: string;
  source: string;
  allowed_hosts: string[];
  is_external: boolean;
  is_local: boolean;
  input_price_yuan_per_million: number;
  output_price_yuan_per_million: number;
}

export interface AiJobStep {
  step_key: string;
  status: string;
  attempt?: number;
  updated_at?: string;
  error_json?: string | null;
}

export interface MaterialEvidence {
  quote: string;
  start?: number | null;
  end?: number | null;
  evidence_id?: string | number;
  status?: string;
}

export interface MaterialTriage {
  document_type?: string;
  label?: string;
  document_type_label?: string;
  auto_document_type?: string;
  auto_label?: string;
  extract_enabled?: boolean;
  skip_reason?: string | null;
  document_summary?: string;
  summary?: string;
  extraction_mode?: string;
  [key: string]: unknown;
}

export interface MaterialRelevanceInfo {
  enabled?: boolean;
  skipped?: boolean;
  skip_reason?: string | null;
  total?: number;
  kept?: number;
  filtered_out?: number;
  high_signal_kept?: number;
  categories?: Record<string, number>;
  [key: string]: unknown;
}

export interface MaterialDedupInfo {
  before?: number;
  after?: number;
  merged?: number;
  merged_groups?: number;
  conflicts?: number;
  reduction?: number;
  [key: string]: unknown;
}

export interface MaterialEnrichInfo {
  attempted?: boolean;
  batches?: number;
  candidates_enriched?: number;
  fields_applied?: number;
  fields_rejected?: number;
  [key: string]: unknown;
}

export interface MaterialRelation {
  src?: string;
  dst?: string;
  type?: string;
  evidence_id?: string | null;
  evidence?: string | { quote?: string; [key: string]: unknown } | null;
  [key: string]: unknown;
}

export interface MaterialSourceEvidence extends MaterialEvidence {
  start_offset?: number | null;
  end_offset?: number | null;
  chunk_index?: number | null;
  verified?: boolean;
}

export interface MaterialSourceDocument {
  id?: string;
  source_text?: string;
  text_hash?: string;
  title?: string | null;
  filename?: string | null;
  media_type?: string;
  created_at?: string;
}

export interface MaterialSourceItem {
  application_id: string;
  job_id: string;
  document_id: string;
  candidate_id: string;
  target_kind: string;
  target_id: string;
  operation?: string;
  created_at?: string;
  candidate_snapshot?: MaterialCandidate | null;
  candidate?: MaterialCandidate | null;
  document?: MaterialSourceDocument | null;
  source_text?: string;
  evidences?: MaterialSourceEvidence[];
}

export interface MaterialSourceData {
  target_kind: string;
  target_id: string;
  items: MaterialSourceItem[];
  total: number;
  source_text: string;
  candidate_snapshot: MaterialCandidate | null;
  evidences: MaterialSourceEvidence[];
}

export type ReviewLayer = 'primary' | 'reference' | 'isolated';
export interface MaterialAnalysis {
  topics: Array<{ heading?: string; title: string; state: string; conclusion: string; fact_ids: string[]; reason: string }>;
  facts: Array<{ id: string; state: string; role: string; topic: string; evidence: MaterialEvidence }>;
  incomplete: boolean;
  quarantine: Array<{ reason: string; chunk: number }>;
}
export interface MaterialCandidate {
  change_type?: 'create' | 'status' | 'progress' | 'improve';
  layer?: ReviewLayer;
  layer_reason?: string;
  progress_only?: boolean;
  review?: string;
  candidate_id: string;
  status: 'accepted' | 'needs_review' | 'rejected' | string;
  default_selected?: boolean;
  kind: string | null;
  title: string;
  operation?: string;
  origin?: string;
  certainty?: string;
  fact_role?: string | null;
  conflict_fields?: string[];
  conflict_values?: Record<string, unknown>;
  merged_count?: number;
  data: Record<string, unknown>;
  evidence_quote: string;
  evidences?: MaterialEvidence[];
  evidence_start?: number | null;
  evidence_end?: number | null;
  reasons?: Array<{ code: string; message: string; severity?: string }>;
  reason_codes?: string[];
  cluster_id?: string | null;
  cluster_name?: string | null;
  [key: string]: unknown;
}

export interface MaterialApplyResult {
  candidate_id?: string;
  status: 'applied' | 'failed' | string;
  id?: number | string;
  kind?: string;
  overridden_check?: boolean;
  error?: string;
  error_code?: string;
  relation_type?: string;
  relation_id?: number | string;
  relation?: Record<string, unknown> | null;
  link_kind?: string;
  link_id?: string | number;
  src?: string;
  dst?: string;
  submitted_src?: string;
  submitted_dst?: string;
  type?: string;
  evidence_id?: string | null;
  ok?: boolean;
  from_id?: number | string;
  to_id?: number | string;
  source_id?: number | string;
  target_id?: number | string;
  target_kind?: string;
  requirement_id?: string;
  [key: string]: unknown;
}

export interface MaterialApplyResponse {
  job_id: string;
  results: MaterialApplyResult[];
  applied_count: number;
  failed_count: number;
  relations?: MaterialApplyResult[];
  relation_results?: MaterialApplyResult[];
  relation_applied_count?: number;
  relation_failed_count?: number;
  document_id?: string | null;
}

export interface AiJobData {
  source_text?: string;
  source_module?: number | null;
  applied_ids?: string[];
  job_id: string;
  kind: string;
  status: string;
  progress: number;
  progress_message: string;
  error: { message?: string; code?: string } | null;
  result: {
    text?: string;
    pipeline_version?: string;
    analysis?: MaterialAnalysis;
    candidates?: MaterialCandidate[];
    rejected_candidates?: MaterialCandidate[];
    relations?: MaterialRelation[];
    rejected_relations?: MaterialRelation[];
    document_summary?: string;
    triage?: MaterialTriage | null;
    relevance?: MaterialRelevanceInfo | null;
    dedup?: MaterialDedupInfo | null;
    enrich?: MaterialEnrichInfo | null;
    extraction_mode?: string;
    document_type?: string;
    force_extract?: boolean;
    do_infer_risk?: boolean;
    stats?: Record<string, unknown>;
    budget_details?: unknown;
    failed_chunks?: unknown[];
    [key: string]: unknown;
  } | null;
  candidates: MaterialCandidate[];
  triage?: MaterialTriage | null;
  relevance?: MaterialRelevanceInfo | null;
  dedup?: MaterialDedupInfo | null;
  enrich?: MaterialEnrichInfo | null;
  document_summary?: string;
  counts: { accepted: number; needs_review: number; rejected: number; total: number };
  failed_chunks: unknown[];
  steps: AiJobStep[];
  usage: { settled_calls: number; prompt_tokens: number; completion_tokens: number; tokens: number; cost_yuan: number };
}

export interface ActionPlanDiff {
  field: string;
  before: unknown;
  after: unknown;
}

export interface ActionPlanItem {
  plan_item_id: string;
  description: string;
  action_kind: string;
  change_kind?: string;
  command: Record<string, unknown>;
  target_ref?: string | null;
  depends_on?: string[];
  precheck_status: 'ready' | 'conflict' | 'invalid' | string;
  error_message?: string | null;
  error_code?: string | null;
  precheck_message?: string;
  diff: ActionPlanDiff[];
}

export interface ActionPlan {
  plan_id: string;
  summary: string;
  items: ActionPlanItem[];
  base_revision: number;
  created_at: string;
}

export interface CopilotApplyResultItem {
  plan_item_id: string;
  status: 'applied' | 'skipped' | 'failed' | string;
  entity_kind?: string;
  entity_id?: number | string;
  id?: number | string;
  error?: string;
  error_code?: string;
  audit_ids?: number[];
}

export interface CopilotApplyResponse {
  apply_batch_id: string;
  plan_id: string;
  results: CopilotApplyResultItem[];
  applied_count: number;
  failed_count: number;
  skipped_count: number;
  unselected_count: number;
  audit_ids?: number[];
}

export interface PrecheckFinding {
  type: string;
  target_ref?: string | null;
  message: string;
  evidence_quote?: string | null;
  suggestion?: string | null;
  field_patch?: Record<string, unknown> | null;
  change_kind?: string | null;
  polish_only?: boolean;
}

export interface AiPrecheckResponse {
  local: { issues?: Array<{ field: string; severity: string; code: string; message: string }>; can_save?: boolean; duplicates?: unknown[] };
  ai: {
    verdict: 'ok' | 'warning' | 'risk' | string;
    findings: PrecheckFinding[];
    field_patch?: Record<string, unknown> | null;
    change_kind?: string;
  } | null;
  cached: boolean;
}

export interface CopilotStreamEvent {
  event: string;
  data: Record<string, unknown>;
}

function revOpt(ifMatch: number | string): RequestOptions {
  return { ifMatch, headers: { 'If-Match': formatIfMatch(ifMatch) } };
}

function tracked<T>(promise: ReturnType<typeof apiClient.get<T>>) {
  return promise.then((res) => {
    trackWorkspaceRevision(res.revision);
    return res;
  });
}

export async function freshWorkspaceRevision(): Promise<number> {
  const res = await apiClient.get<Record<string, unknown>>('/session', { params: { _t: Date.now() } });
  trackWorkspaceRevision(res.revision);
  return res.revision ?? trackWorkspaceRevision(res.data?.revision as number | undefined) ?? Date.now();
}

export function getAiSettings() {
  return tracked(apiClient.get<AiSettings>('/settings/ai'));
}

export function saveAiSettings(body: Record<string, unknown>, ifMatch: number) {
  return tracked(apiClient.put<AiSettings>('/settings/ai', body, revOpt(ifMatch)));
}

export function testAiConnection(confirmExternal: boolean) {
  return tracked(apiClient.post<{ ok: boolean; model: string; latency_ms: number; reply?: unknown }>(
    '/settings/ai/test',
    { confirm_external: confirmExternal },
    { timeoutMs: 30000 },
  ));
}

export function getAiUsage() {
  return tracked(apiClient.get<Record<string, unknown>>('/ai/usage'));
}

export interface MaterialJobV5Params {
  filename?: string;
  pipeline_version?: 'layered' | 'v11';
  extraction_mode?: 'balanced' | 'high_recall' | string;
  document_type?: string | null;
  force_extract?: boolean;
  do_infer_risk?: boolean;
}

export function createMaterialJob(body: {
  text: string;
  module_id?: number | null;
  kinds?: string[] | null;
  allow_external: boolean;
  max_tokens?: number | null;
  max_cost_yuan?: number | null;
} & MaterialJobV5Params) {
  return tracked(apiClient.post<{ job_id: string; status: string }>('/ai/material/jobs', body));
}

export function runMaterialSync(
  body: {
    text: string;
    module_id?: number | null;
    kinds?: string[] | null;
    allow_external: boolean;
    max_tokens?: number | null;
  } & MaterialJobV5Params,
  ifMatch?: number,
) {
  return tracked(apiClient.post<Record<string, unknown> & {
    candidates?: MaterialCandidate[];
    document_summary?: string;
    triage?: MaterialTriage;
  }>('/ai/material/run-sync', body, ifMatch ? revOpt(ifMatch) : undefined));
}

export function getAiJob(jobId: string, compact = false) {
  return tracked(apiClient.get<AiJobData>(`/ai/jobs/${encodeURIComponent(jobId)}${compact ? '?compact=true' : ''}`));
}

export function cancelAiJob(jobId: string) {
  return tracked(apiClient.post<AiJobData>(`/ai/jobs/${encodeURIComponent(jobId)}/cancel`, {}));
}

export function resumeAiJob(jobId: string, body: { extra_cost_yuan?: number; extra_tokens?: number; extra_budget_yuan?: number }) {
  return tracked(apiClient.post<AiJobData>(`/ai/jobs/${encodeURIComponent(jobId)}/resume`, body));
}

export function recordMaterialDecisions(job_id: string, items: Array<{
  candidate_id: string;
  decision: 'accepted' | 'pending' | 'rejected' | 'merged';
  merged_into?: string;
  reviewed_fields?: Record<string, unknown>;
}>) {
  return apiClient.post<{ recorded: boolean }>('/ai/material/decisions', { job_id, items });
}

export function applyMaterial(
  body: {
    job_id: string;
    selected: Array<{ candidate_id: string; overrides?: Record<string, unknown>; review_merged?: boolean }>;
    relations: MaterialRelation[];
    module_id?: number | null;
  },
  ifMatch: number,
) {
  return tracked(apiClient.post<MaterialApplyResponse>('/ai/material/apply', body, revOpt(ifMatch)));
}

export interface MaterialReviewTarget {
  kind: string;
  id: string | number;
  title: string;
}

export interface MaterialReviewDiffItem {
  field: string;
  label: string;
  before: unknown;
  after: unknown;
}

export interface MaterialReviewExistingRelation {
  src: string;
  dst: string;
  type: string;
  src_label: string;
  dst_label: string;
}

export interface MaterialReviewIssue {
  field: string;
  severity: string;
  code: string;
  message: string;
}

export interface MaterialReviewItem {
  match?: {
    options: Array<{ id: number | string; title: string; module_id?: number; status: string }>;
    operation: string; reason: string; target_id: number | string | null;
    total: number; truncated: boolean; suggested_fields: string[];
  };
  available_fields?: string[];
  field_options?: Record<string, { before: unknown; value: string }>;
  preview_token?: string;
  candidate_id: string;
  kind: string;
  operation: string;
  target: MaterialReviewTarget | null;
  before: Record<string, unknown>;
  after: Record<string, unknown>;
  diff: MaterialReviewDiffItem[];
  existing_relations: MaterialReviewExistingRelation[];
  issues: MaterialReviewIssue[];
  duplicates: unknown[];
  can_apply: boolean;
}

export interface MaterialReviewRelation extends MaterialRelation {
  src_label?: string;
  dst_label?: string;
  exists?: boolean;
}

export interface MaterialReviewPreviewData {
  job_id: string;
  items: MaterialReviewItem[];
  relations: MaterialReviewRelation[];
}

export function previewMaterialReview(body: {
  job_id: string;
  selected?: Array<{ candidate_id: string; overrides?: Record<string, unknown> }>;
}) {
  return tracked(apiClient.post<MaterialReviewPreviewData>('/ai/material/review-preview', body));
}

export function getMaterialSources(targetKind: string, targetId: number | string) {
  return tracked(apiClient.get<MaterialSourceData>(
    `/ai/material/sources/${encodeURIComponent(targetKind)}/${encodeURIComponent(String(targetId))}`,
  ));
}

export function aiPrecheck(body: {
  kind: string;
  candidate: Record<string, unknown>;
  use_ai: boolean;
  allow_external: boolean;
  exclude_id?: number | null;
}) {
  return tracked(apiClient.post<AiPrecheckResponse>('/ai/precheck', body, { timeoutMs: 60000 }));
}

export function copilotPlan(body: { instruction: string; allow_external: boolean; context?: Record<string, unknown> }) {
  return tracked(apiClient.post<ActionPlan>('/ai/copilot/plan', body, { timeoutMs: 60000 }));
}

export function copilotApply(
  body: { plan_id: string; selected_item_ids: string[]; overrides?: Record<string, Record<string, unknown>> },
  ifMatch: number,
) {
  return tracked(apiClient.post<CopilotApplyResponse>('/ai/copilot/apply', body, revOpt(ifMatch)));
}

export function copilotUndo(body: { apply_batch_id?: string; audit_ids?: number[] }) {
  return tracked(apiClient.post<{ results: Array<{ status: string; error?: string }>; undone_count: number }>('/ai/copilot/undo', body));
}

export async function streamCopilotChat(
  body: { message: string; history?: Array<{ role: string; content: string }>; allow_external: boolean },
  onEvent: (ev: CopilotStreamEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  await apiClient.ensureSession();
  const csrf = readCookie('tm2_csrf') ?? '';
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    Accept: 'text/event-stream',
    'X-Requested-With': 'XMLHttpRequest',
    'Idempotency-Key': createUuid(),
  };
  if (csrf) headers['X-CSRF-Token'] = csrf;
  const response = await fetch(`${apiClient.baseUrl}/ai/copilot/chat`, {
    method: 'POST',
    credentials: 'same-origin',
    headers,
    body: JSON.stringify(body),
    signal,
  });
  if (!response.ok) {
    let message = `请求失败（${response.status}）`;
    let code = `http_${response.status}`;
    try {
      const parsed = await response.json() as { error?: { code?: string; message?: string } };
      if (parsed.error?.message) message = parsed.error.message;
      if (parsed.error?.code) code = parsed.error.code;
    } catch {
      // keep status fallback
    }
    const { ApiError } = await import('./client');
    throw new ApiError(response.status, code, message);
  }
  const reader = response.body?.getReader();
  if (!reader) throw new Error('浏览器不支持流式响应');
  const decoder = new TextDecoder('utf-8');
  let buffer = '';
  const dispatchFrame = (frame: string) => {
    const lines = frame.split(/\r?\n/);
    let eventName = 'message';
    const dataLines: string[] = [];
    for (const line of lines) {
      if (line.startsWith('event:')) eventName = line.slice(6).trim();
      else if (line.startsWith('data:')) dataLines.push(line.slice(5).replace(/^ /, ''));
    }
    if (!dataLines.length) return;
    let data: Record<string, unknown> = {};
    try {
      const parsed = JSON.parse(dataLines.join('\n'));
      if (parsed && typeof parsed === 'object') data = parsed as Record<string, unknown>;
    } catch {
      data = { text: dataLines.join('\n') };
    }
    onEvent({ event: eventName, data });
  };
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, '\n');
    let idx = buffer.indexOf('\n\n');
    while (idx >= 0) {
      const frame = buffer.slice(0, idx);
      buffer = buffer.slice(idx + 2);
      if (frame.trim()) dispatchFrame(frame);
      idx = buffer.indexOf('\n\n');
    }
  }
  buffer += decoder.decode();
  if (buffer.trim()) dispatchFrame(buffer);
}

export interface FieldReviewItem {
  issue: string;
  quote: string;
  replacement: string;
  reason: string;
  effect?: string;
  question?: string;
}

export function aiFieldReview(body: {
  kind: string;
  field: string;
  text: string;
  context?: Record<string, string>;
  allow_external: boolean;
}) {
  return tracked(apiClient.post<{ items: FieldReviewItem[]; model: string; cached: boolean }>(
    '/ai/field-review',
    body,
    { timeoutMs: 75000 },
  ));
}
