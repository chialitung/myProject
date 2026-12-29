import { apiClient, type ApiResult } from './client';
import { trackWorkspaceRevision } from './modules';

export interface VersionBrief {
  id: number;
  version_label: string;
  version_seq: number;
  version_date: string;
  is_final: boolean;
  file_path: string;
  byte_size: number;
  mtime: number;
}

export interface VersionFull extends VersionBrief {
  material_id: number;
  sha256: string;
  note: string;
  tags: string[];
  created_at: string;
  updated_at: string;
  index_status: string | null;
  index_error: string | null;
  chunk_count: number;
}

export interface MaterialSummary {
  id: number;
  title: string;
  category_id: number | null;
  category_name: string | null;
  kind: string;
  note: string;
  qa_enabled: boolean;
  version_policy: 'all' | 'final' | string;
  created_at: string;
  updated_at: string;
  version_count: number;
  final_version: VersionBrief | null;
  latest_version: VersionBrief | null;
  tags: string[];
}

export interface BizLink {
  id: number;
  target_kind: string;
  target_id: string;
  version_mode: string;
  pinned_version_id: number | null;
  target_label: string;
}

export interface MaterialRelationOut {
  id: number;
  dst_material_id: number;
  dst_title: string;
  rel_type: string;
}

export interface MaterialRelationIn {
  id: number;
  src_material_id: number;
  src_title: string;
  rel_type: string;
}

export interface MaterialDetail extends MaterialSummary {
  versions: VersionFull[];
  biz_links: BizLink[];
  relations_out: MaterialRelationOut[];
  relations_in: MaterialRelationIn[];
}

export interface LibraryCategory {
  id: number;
  parent_id: number | null;
  name: string;
  sort_order: number;
  material_count: number;
}

export interface LibraryRoot {
  id: number;
  path: string;
  label: string;
}

export interface BrowseDir {
  name: string;
  path: string;
}

export interface BrowseFile {
  name: string;
  path: string;
  byte_size: number;
  mtime: number;
  ext: string;
}

export interface BrowseResult {
  path: string;
  parent: string | null;
  dirs: BrowseDir[];
  files: BrowseFile[];
  truncated: boolean;
}

export type FuzzySource = 'all' | 'file' | 'task' | 'risk' | 'agenda' | 'requirement' | 'progress';

export interface FuzzySearchItem {
  key: string;
  source: 'file' | 'task' | 'risk' | 'agenda' | 'requirement' | 'progress';
  source_label: string;
  material_id: number | null;
  version_id: number | null;
  title: string;
  version_label: string;
  is_final: boolean;
  is_latest: boolean;
  locator: string;
  heading_path: string;
  snippet: string;
  text: string;
  file_path: string;
  ref: string;
  module_name: string | null;
  status: string;
  hit_count: number;
  match_kind: 'content' | 'metadata' | 'both';
}

export interface FuzzySearchResponse {
  query: string;
  source: FuzzySource;
  total: number;
  took_ms: number;
  mode_used: string;
  degradation_reason: string | null;
  items: FuzzySearchItem[];
  keywords: string[];
  filter_applied: boolean;
  more_items: FuzzySearchItem[];
  filter_note: string;
}

export interface FuzzySearchParams {
  q: string;
  source: FuzzySource;
  limit: number;
}

export interface ListMaterialsParams {
  q?: string;
  category_id?: number | null;
  kind?: string;
  tag?: string;
  module_id?: number | string | null;
  stage_id?: number | string | null;
  qa_enabled?: boolean;
  limit?: number;
  offset?: number;
}

export interface CreateMaterialInput {
  title: string;
  category_id?: number | null;
  kind?: string;
  note?: string;
  qa_enabled?: boolean;
  version_policy?: 'all' | 'final' | string;
  file_paths?: string[];
}

export interface UpdateMaterialInput {
  title?: string;
  category_id?: number | null;
  kind?: string;
  note?: string;
  qa_enabled?: boolean;
  version_policy?: 'all' | 'final' | string;
}

export interface AddVersionInput {
  file_path: string;
  version_label?: string;
  version_seq?: number;
  version_date?: string;
  tags?: string[];
  note?: string;
  is_final?: boolean;
}

export interface UpdateVersionInput {
  version_label?: string;
  version_seq?: number;
  version_date?: string;
  tags?: string[];
  note?: string;
  is_final?: boolean;
}

export interface AddLinkInput {
  target_kind: 'module' | 'stage' | 'task' | 'risk' | 'agenda' | 'requirement';
  target_id: string;
  version_mode?: 'latest' | 'final' | 'pinned';
  pinned_version_id?: number | null;
}

const NO_IF_MATCH = { skipIfMatch: true } as const;

function track<T>(p: Promise<ApiResult<T>>): Promise<ApiResult<T>> {
  return p.then((res) => {
    trackWorkspaceRevision(res.revision);
    return res;
  });
}

export function listMaterials(params: ListMaterialsParams = {}, signal?: AbortSignal) {
  return track(apiClient.get<{ items: MaterialSummary[]; total: number }>('/library/materials', {
    params: params as Record<string, string | number | boolean | null | undefined>,
    signal,
  }));
}

export function createMaterial(body: CreateMaterialInput) {
  return track(apiClient.post<MaterialDetail>('/library/materials', body));
}

export function getMaterial(id: number) {
  return track(apiClient.get<MaterialDetail>(`/library/materials/${id}`));
}

export function updateMaterial(id: number, body: UpdateMaterialInput) {
  return track(apiClient.put<MaterialDetail>(`/library/materials/${id}`, body, NO_IF_MATCH));
}

export function deleteMaterial(id: number) {
  return track(apiClient.del<{ id: number; deleted: boolean }>(`/library/materials/${id}`, undefined, NO_IF_MATCH));
}

export function addMaterialVersion(id: number, body: AddVersionInput) {
  return track(apiClient.post<MaterialDetail>(`/library/materials/${id}/versions`, body));
}

export function scanMaterialFolder(id: number, body: { folder_path: string; recursive?: boolean }) {
  return track(apiClient.post<{ material: MaterialDetail; added_version_ids: number[]; skipped_count: number }>(
    `/library/materials/${id}/scan`,
    body,
    { timeoutMs: 120000 },
  ));
}

export function updateVersion(vid: number, body: UpdateVersionInput) {
  return track(apiClient.put<MaterialDetail>(`/library/versions/${vid}`, body, NO_IF_MATCH));
}

export function deleteVersion(vid: number) {
  return track(apiClient.del<MaterialDetail>(`/library/versions/${vid}`, undefined, NO_IF_MATCH));
}

export function revealVersion(vid: number, action: 'reveal' | 'open') {
  return track(apiClient.post<{ ok: boolean; action: string; path: string }>(
    `/library/versions/${vid}/reveal`,
    { action },
    { timeoutMs: 20000 },
  ));
}

export function listCategories() {
  return track(apiClient.get<{ items: LibraryCategory[] }>('/library/categories'));
}

export function createCategory(body: { name: string; parent_id?: number | null; sort_order?: number }) {
  return track(apiClient.post<LibraryCategory>('/library/categories', body));
}

export function updateCategory(id: number, body: { name?: string; parent_id?: number | null; sort_order?: number }) {
  return track(apiClient.put<LibraryCategory>(`/library/categories/${id}`, body, NO_IF_MATCH));
}

export function deleteCategory(id: number) {
  return track(apiClient.del<{ id: number; deleted?: boolean }>(`/library/categories/${id}`, undefined, NO_IF_MATCH));
}

export function addMaterialLink(id: number, body: AddLinkInput) {
  return track(apiClient.post<MaterialDetail>(`/library/materials/${id}/links`, body));
}

export function deleteMaterialLink(linkId: number) {
  return track(apiClient.del<{ id: number; deleted: boolean }>(`/library/links/${linkId}`, undefined, NO_IF_MATCH));
}

export function addMaterialRelation(id: number, body: { dst_material_id: number; rel_type?: string }) {
  return track(apiClient.post<MaterialDetail>(`/library/materials/${id}/relations`, body));
}

export function deleteMaterialRelation(relId: number) {
  return track(apiClient.del<{ id: number; deleted: boolean }>(`/library/relations/${relId}`, undefined, NO_IF_MATCH));
}

export function listRoots() {
  return track(apiClient.get<{ items: LibraryRoot[] }>('/library/roots'));
}

export function createRoot(body: { path: string; label?: string }) {
  return track(apiClient.post<LibraryRoot>('/library/roots', body));
}

export function deleteRoot(id: number) {
  return track(apiClient.del<{ id: number; deleted?: boolean }>(`/library/roots/${id}`, undefined, NO_IF_MATCH));
}

export function browseLibrary(params: { path?: string; ext?: string } = {}, signal?: AbortSignal) {
  return track(apiClient.get<BrowseResult>('/library/browse', { params, signal }));
}

export function searchLibraryFuzzy(params: FuzzySearchParams, signal?: AbortSignal) {
  return track(apiClient.get<FuzzySearchResponse>('/library/search', {
    params: { q: params.q, source: params.source, limit: params.limit },
    signal,
    timeoutMs: 60000,
  }));
}
