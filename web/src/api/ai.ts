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
  start: number | null;
  end: number | null;
}

export interface MaterialCandidate {
  candidate_id: string;
  status: 'accepted' | 'needs_review' | 'rejected' | string;
  default_selected?: boolean;
  kind: string | null;
  title: string;
  data: Record<string, unknown>;
  evidence_quote: string;
  evidences?: MaterialEvidence[];
  evidence_start?: number | null;
  evidence_end?: number | null;
  reasons?: Array<{ code: string; message: string; severity?: string }>;
  reason_codes?: string[];
  cluster_id?: string | null;
  cluster_name?: string | null;
}

export interface MaterialApplyResult {
  candidate_id: string;
  status: 'applied' | 'failed' | string;
  id?: number;
  kind?: string;
  overridden_check?: boolean;
  error?: string;
  error_code?: string;
}

export interface MaterialApplyResponse {
  job_id: string;
  results: MaterialApplyResult[];
  applied_count: number;
  failed_count: number;
}

export interface AiJobData {
  job_id: string;
  kind: string;
  status: string;
  progress: number;
  progress_message: string;
  error: { message?: string; code?: string } | null;
  result: {
    text?: string;
    candidates?: MaterialCandidate[];
    rejected_candidates?: MaterialCandidate[];
    budget_details?: unknown;
    failed_chunks?: unknown[];
    [key: string]: unknown;
  } | null;
  candidates: MaterialCandidate[];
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

export function createMaterialJob(body: {
  text: string;
  module_id?: number | null;
  kinds?: string[] | null;
  allow_external: boolean;
  max_tokens?: number | null;
  max_cost_yuan?: number | null;
}) {
  return tracked(apiClient.post<{ job_id: string; status: string }>('/ai/material/jobs', body));
}

export function getAiJob(jobId: string) {
  return tracked(apiClient.get<AiJobData>(`/ai/jobs/${encodeURIComponent(jobId)}`));
}

export function cancelAiJob(jobId: string) {
  return tracked(apiClient.post<AiJobData>(`/ai/jobs/${encodeURIComponent(jobId)}/cancel`, {}));
}

export function resumeAiJob(jobId: string, body: { extra_cost_yuan?: number; extra_tokens?: number; extra_budget_yuan?: number }) {
  return tracked(apiClient.post<AiJobData>(`/ai/jobs/${encodeURIComponent(jobId)}/resume`, body));
}

export function applyMaterial(
  body: { job_id: string; selected: Array<{ candidate_id: string; overrides?: Record<string, unknown> }>; module_id?: number | null },
  ifMatch: number,
) {
  return tracked(apiClient.post<MaterialApplyResponse>('/ai/material/apply', body, revOpt(ifMatch)));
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
