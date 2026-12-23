import { apiClient } from './client';
import { trackWorkspaceRevision } from './modules';

export interface KnowledgeDoc {
  id: string;
  title: string;
  source_type: string;
  source_ref?: string;
  byte_size: number;
  chunk_count: number;
  created_at: string;
}

export interface KnowledgeStatus {
  active_generation: number;
  building_generation: number | null;
  doc_count: number;
  chunk_count: number;
  vector_status: string;
  model_status: string;
  model_name: string | null;
  semantic_enabled: boolean;
  mode: string;
  degradation_reason: string | null;
  vector: { state?: string; model?: string | null; configured?: boolean; [key: string]: unknown };
}

export interface KnowledgeSearchHit {
  chunk_id: string;
  doc_id: string;
  title: string;
  text: string;
  snippet: string;
  score: number;
  source_ref?: string;
  source_type?: string;
}

export interface KnowledgeSearchResult {
  hits: KnowledgeSearchHit[];
  mode_used: string;
  degradation_reason: string | null;
  query: string;
}

function track<T>(p: Promise<import('./client').ApiResult<T>>) {
  return p.then((res) => {
    trackWorkspaceRevision(res.revision);
    return res;
  });
}

export function listKnowledgeDocuments() {
  return track(apiClient.get<{ items: KnowledgeDoc[]; total: number }>('/knowledge/documents', { params: { include_sources: false } }));
}

export function addKnowledgeDocument(title: string, text: string) {
  return track(apiClient.post<KnowledgeDoc>('/knowledge/documents', { title, text }));
}

export function deleteKnowledgeDocument(docId: string) {
  return track(apiClient.post<Record<string, unknown>>(`/knowledge/documents/${encodeURIComponent(docId)}/delete`, {}));
}

export function reindexKnowledge(mode: 'full' | 'incremental' | 'async' = 'full') {
  return track(apiClient.post<Record<string, unknown>>('/knowledge/reindex', { mode }, { timeoutMs: 60000 }));
}

export function getKnowledgeStatus() {
  return track(apiClient.get<KnowledgeStatus>('/knowledge/status'));
}

export function searchKnowledge(query: string, mode: 'hybrid' | 'keyword' = 'hybrid', limit = 10) {
  return track(apiClient.post<KnowledgeSearchResult>('/knowledge/search', { query, mode, limit }));
}
