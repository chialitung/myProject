import { ApiError, apiClient, createUuid, readCookie, type ApiResult } from './client';
import { trackWorkspaceRevision } from './modules';

export interface QaEntityFlags {
  task: boolean;
  risk: boolean;
  agenda: boolean;
  requirement: boolean;
  progress: boolean;
}

export interface QaScope {
  entity_flags: QaEntityFlags;
  enabled_materials: Array<{
    material_id: number;
    title: string;
    version_policy: string;
    version_count_in_scope: number;
  }>;
  summary: {
    enabled_materials: number;
    enabled_versions: number;
  };
}

export interface QaScopeUpdate {
  entity_flags?: Partial<QaEntityFlags>;
  material_ids?: number[];
  material_enabled?: boolean;
  version_policy?: 'all' | 'final';
}

export interface QaIndexStatus {
  file_docs: number;
  entity_docs: number;
  chunk_count: number;
  vectorized_count: number;
  pending_versions: number;
  scanned_files: number;
  index_errors: number;
  vector_state: string;
  vector_model: string | null;
  semantic_enabled: boolean;
  mode: 'hybrid' | 'keyword' | string;
  ollama_state: 'ready' | 'unreachable' | string;
  ollama_models: string[];
  qa_model: string;
  degradation_reason: string | null;
}

export interface QaSourceItem {
  ref: string;
  chunk_id?: string;
  origin_kind: string;
  group_key: string;
  doc_id: string;
  title: string;
  version_label: string;
  version_seq: number | null;
  is_final: boolean;
  is_latest: boolean;
  locator: string;
  heading_path: string;
  snippet: string;
  text: string;
  module_name: string | null;
  score: number;
}

export interface QaSourcesPayload {
  search_ms: number;
  mode_used: string;
  degradation_reason: string | null;
  items: QaSourceItem[];
}

export interface QaFieldChange {
  field: string;
  label: string;
  from: string;
  to: string;
}

export interface QaEvolutionNode {
  ref: string;
  date?: string;
  version_id?: number;
  version_label?: string;
  version_seq?: number;
  is_final?: boolean;
  is_latest?: boolean;
  locator?: string;
  heading_path?: string;
  added?: string[];
  removed?: string[];
  preview_text?: string;
  collapsed_count?: number;
  kind?: string;
  text?: string;
  field_changes?: QaFieldChange[];
}

export interface QaEvolutionGroup {
  group_key: string;
  title: string;
  axis_type: 'version' | 'updated_at' | string;
  current_ref: string;
  nodes: QaEvolutionNode[];
}

export interface QaEvolutionPayload {
  groups: QaEvolutionGroup[];
}

export type KnowledgeMode = 'object' | 'relations' | 'upstream' | 'downstream' | 'versions';

export interface KnowledgeQuery {
  ref: string;
  mode?: KnowledgeMode;
  depth?: number;
  limit?: number;
  as_of?: string;
}

export interface ProjectKnowledge {
  root: string;
  mode: KnowledgeMode;
  revision: number;
  scope: 'indexed';
  truncated: boolean;
  nodes: Array<{ ref: string; title: string; kind: string; source: string;
    path?: string[]; distance?: number; [key: string]: unknown }>;
  edges: Array<{ src: string; dst: string; type: string; source: string;
    prerequisite_closed?: boolean; version_mode?: string; version_ref?: string }>;
  timeline?: {
    state: 'active' | 'unknown' | 'none' | 'invalid' | 'conflict';
    effective_ref: string | null;
    as_of: string;
    basis: string;
    versions: Array<{ ref: string; label: string; seq: number; state: string; start?: string;
      end?: string | null; supersedes?: string; superseded_by?: string[]; error?: string }>;
  };
}

export interface QaDonePayload {
  knowledge?: ProjectKnowledge | null;
  effectivity?: ProjectKnowledge['timeline'];
  answer_mode?: string;
  ok: boolean;
  conclusion: string;
  text: string;
  evolution_summary: string;
  current_basis_ref: string;
  refs: string[];
  hallucinated_refs: string[];
  cache_hit?: boolean;
  latency_ms?: number;
  search_ms?: number;
  error_code?: string;
  message?: string;
}

export interface QaAskRequest {
  question: string;
  context?: {
    module_id?: number;
    stage_id?: number;
    object_ref?: string;
    knowledge_mode?: KnowledgeMode;
    as_of?: string;
    depth?: number;
    limit?: number;
  };
  include_types?: string[];
}

export type QaStreamEventName = 'sources' | 'evolution' | 'done' | string;

export interface QaStreamEvent {
  event: QaStreamEventName;
  data: unknown;
}

function track<T>(p: Promise<ApiResult<T>>): Promise<ApiResult<T>> {
  return p.then((res) => {
    trackWorkspaceRevision(res.revision);
    return res;
  });
}

export function getProjectKnowledge(query: KnowledgeQuery) {
  return track(apiClient.get<ProjectKnowledge>('/qa/knowledge', { params: { ...query } }));
}

export function getQaScope() {
  return track(apiClient.get<QaScope>('/qa/scope'));
}

export function updateQaScope(body: QaScopeUpdate) {
  return track(apiClient.put<QaScope & { job_id?: number | string }>('/qa/scope', body, { skipIfMatch: true }));
}

export function syncQaIndex(body: { full?: boolean; wait?: boolean } = { full: false, wait: false }) {
  return track(apiClient.post<Record<string, unknown>>('/qa/index/sync', body, { timeoutMs: 180000 }));
}

export function getQaIndexStatus(signal?: AbortSignal) {
  return track(apiClient.get<QaIndexStatus>('/qa/index/status', { signal }));
}

export interface SseFrame {
  event: string;
  data: string;
}

export function parseSseFrame(rawFrame: string): SseFrame | null {
  const lines = rawFrame.split('\n');
  let event = 'message';
  const dataLines: string[] = [];
  for (const rawLine of lines) {
    const line = rawLine.endsWith('\r') ? rawLine.slice(0, -1) : rawLine;
    if (!line || line.startsWith(':')) continue;
    if (line.startsWith('event:')) event = line.slice(6).trim() || 'message';
    else if (line.startsWith('data:')) dataLines.push(line.slice(5).replace(/^ /, ''));
  }
  if (!dataLines.length) return null;
  return { event, data: dataLines.join('\n') };
}

export class SseParser {
  private buffer = '';
  private readonly onFrame: (frame: SseFrame) => void;

  constructor(onFrame: (frame: SseFrame) => void) {
    this.onFrame = onFrame;
  }

  push(chunk: string): void {
    this.buffer += chunk;
    const trailingCr = this.buffer.endsWith('\r');
    if (trailingCr) this.buffer = this.buffer.slice(0, -1);
    this.buffer = this.buffer.replace(/\r\n/g, '\n');
    if (trailingCr) this.buffer += '\r';
    let idx = this.buffer.indexOf('\n\n');
    while (idx >= 0) {
      const raw = this.buffer.slice(0, idx);
      this.buffer = this.buffer.slice(idx + 2);
      if (raw.trim()) {
        const frame = parseSseFrame(raw);
        if (frame) this.onFrame(frame);
      }
      idx = this.buffer.indexOf('\n\n');
    }
  }

  flush(): void {
    this.buffer = this.buffer.replace(/\r/g, '');
    if (this.buffer.trim()) {
      const frame = parseSseFrame(this.buffer);
      if (frame) this.onFrame(frame);
    }
    this.buffer = '';
  }
}

export async function askQaStream(
  body: QaAskRequest,
  onEvent: (ev: QaStreamEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const session = await apiClient.ensureSession();
  const csrf = readCookie('tm2_csrf') ?? session.csrf_token ?? '';
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    Accept: 'text/event-stream',
    'X-Requested-With': 'XMLHttpRequest',
    'Idempotency-Key': createUuid(),
  };
  if (csrf) headers['X-CSRF-Token'] = csrf;

  const response = await fetch(`${apiClient.baseUrl}/qa/ask`, {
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
      const parsed = (await response.json()) as { error?: { code?: string; message?: string }; detail?: string };
      if (parsed.error?.message) message = parsed.error.message;
      if (parsed.error?.code) code = parsed.error.code;
      else if (parsed.detail) message = parsed.detail;
    } catch {
      // keep status fallback
    }
    throw new ApiError(response.status, code, message);
  }

  const reader = response.body?.getReader();
  if (!reader) throw new Error('浏览器不支持流式响应');
  const decoder = new TextDecoder('utf-8');
  const parser = new SseParser((frame) => {
    let data: unknown = {};
    try {
      data = JSON.parse(frame.data);
    } catch {
      data = { text: frame.data };
    }
    onEvent({ event: frame.event, data });
  });

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      parser.push(decoder.decode(value, { stream: true }));
    }
    parser.push(decoder.decode());
    parser.flush();
  } finally {
    if (signal?.aborted) {
      try { await reader.cancel(); } catch { /* ignore */ }
    }
  }
}
