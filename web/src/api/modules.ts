import { ApiClient, apiClient, formatIfMatch } from './client';
import type { LinkType, PrecheckResult, RecordDetail, RecordKind, RecordSummary } from './types';
import type { RequestOptions } from './client';

type QueryParams = RequestOptions['params'];
function qp(obj: object): QueryParams {
  const out: Record<string, string | number | boolean | null | undefined> = {};
  for (const [k, v] of Object.entries(obj)) {
    if (v === undefined || v === null || v === '') continue;
    if (Array.isArray(v)) { if (v.length) out[k] = v.map(String).join(','); }
    else if (typeof v === 'string' || typeof v === 'number' || typeof v === 'boolean') out[k] = v;
  }
  return out;
}

export interface ModuleTreeNode {
  id: number;
  project_id?: number;
  name: string;
  order_no: number;
  archived?: number | boolean;
  stages: StageTreeNode[];
  total_count?: number;
  done_count?: number;
  [key: string]: unknown;
}

export interface StageTreeNode {
  id: number;
  module_id: number;
  stage_key: string;
  name: string;
  status: string;
  plan_start?: string | null;
  plan_end?: string | null;
  progress?: number;
  order_no?: number;
  archived?: number | boolean;
  total_count?: number;
  done_count?: number;
  [key: string]: unknown;
}

export interface ListRecordsParams {
  kind?: string | string[];
  agenda_type?: string | string[];
  module_id?: number | null;
  stage_id?: number | null;
  status?: string | string[];
  owner?: string | null;
  q?: string | null;
  date_from?: string | null;
  date_to?: string | null;
  sort?: string;
  order?: 'asc' | 'desc' | string;
  group_by?: string;
  cursor?: string | null;
  limit?: number;
  include_facets?: boolean | string | number;
  need_info?: number | null;
  archived?: number | null;
}

export interface RecordsPageData {
  items: RecordSummary[];
  page: { next_cursor: string | null; has_more: boolean };
  facets: Record<string, Record<string, number>>;
  groups?: Array<{ key: string | number | null; count: number }>;
}

export interface PatchRecordExtras {
  progress_add?: Array<{ id: string; date: string; body: string }>;
  progress_update?: Array<Record<string, unknown>>;
  acknowledgements?: Array<{ type: string; id: number; name?: string }>;
  ifMatch?: number | string;
}

export interface PatchRecordResult {
  item: RecordDetail;
  changed_fields: string[];
}

export interface GanttRowData {
  key: string;
  kind: 'module' | 'stage' | 'task' | string;
  id: number;
  parent_key: string | null;
  module_id?: number | null;
  stage_id?: number | null;
  title: string;
  status?: string;
  owner?: string | null;
  start: string | null;
  end: string | null;
  plan_start?: string | null;
  plan_end?: string | null;
  due_date?: string | null;
  actual_date?: string | null;
  progress?: number;
  order_no?: number;
}

export interface GanttDataResult {
  rows: GanttRowData[];
  dependencies: Array<{ id: number; from: string; to: string }>;
  range: { start: string; end: string };
}

export interface GraphNodeData {
  key: string;
  id: number;
  kind: string;
  label: string;
  title: string;
  status?: string;
  module_id?: number | null;
  stage_id?: number | null;
}

export interface GraphEdgeData {
  id: number;
  from: string;
  to: string;
  type: LinkType | string;
  progress_id?: string | null;
}

export interface GraphDataResult {
  nodes: GraphNodeData[];
  edges: GraphEdgeData[];
  truncated: boolean;
}

export interface DashboardSummaryData {
  health: {
    total: number;
    task_count: number;
    done_task_count: number;
    completion_rate: number;
    doing_count: number;
    overdue_count: number;
    open_risk_count: number;
    open_agenda_count: number;
  };
  stage_status: Array<{ status: string; count: number }>;
  risk_status: Array<{ status: string; count: number }>;
  owner_load: Array<{ owner: string; count: number; doing_count: number }>;
  due_trend: Array<{ date: string; count: number }>;
  recent_audit: Array<{
    id: number;
    workspace_revision: number;
    actor?: string;
    source?: string;
    command_type: string;
    entity_kind: string;
    entity_id: string;
    created_at: string;
  }>;
}

export interface SavedViewData {
  id: string;
  name: string;
  view_kind: string;
  config: Record<string, unknown>;
  is_default?: number | boolean;
  updated_at?: string;
}

export interface CommandOp {
  op: 'create' | 'update' | 'delete' | 'link' | 'unlink' | 'reorder';
  type: string;
  id?: number;
  data?: Record<string, unknown>;
  temp_id?: string;
  from?: string;
  to?: string;
  progress_id?: string | null;
  acknowledgements?: Array<{ type: string; id: number; name?: string }>;
}

let lastWorkspaceRevision = 0;

export function getWorkspaceRevision(): number {
  return lastWorkspaceRevision;
}

export function trackWorkspaceRevision(rev: number | null | undefined): number {
  if (typeof rev === 'number' && rev > lastWorkspaceRevision) lastWorkspaceRevision = rev;
  return lastWorkspaceRevision;
}

function withRev<T>(res: { data: T; revision: number | null }) {
  trackWorkspaceRevision(res.revision);
  return res;
}

export function ifMatchHeaderOptions(rev: number | string) {
  return { ifMatch: rev, headers: { 'If-Match': formatIfMatch(rev) } };
}

export async function fetchRecords(params: ListRecordsParams = {}, signal?: AbortSignal, client: ApiClient = apiClient) {
  const res = await client.get<RecordsPageData>('/records', { params: qp(params), signal });
  return withRev(res);
}

export async function fetchRecordDetail(kind: RecordKind | string, id: number, force = false, client: ApiClient = apiClient) {
  const res = await client.get<RecordDetail>(`/records/${kind}/${id}`, {
    signal: undefined,
    params: force ? { _ts: Date.now() } : undefined,
  });
  trackWorkspaceRevision(res.revision);
  return { item: res.data, workspaceRevision: res.revision ?? getWorkspaceRevision() };
}

export async function createRecord(kind: RecordKind, data: Record<string, unknown>, client: ApiClient = apiClient) {
  const res = await client.post<RecordDetail>('/records', { kind, data });
  return withRev(res);
}

export async function updateRecord(
  kind: string,
  id: number,
  changes: Record<string, unknown>,
  extras: PatchRecordExtras = {},
  client: ApiClient = apiClient,
) {
  const body: Record<string, unknown> = { changes };
  if (extras.progress_add?.length) body.progress_add = extras.progress_add;
  if (extras.progress_update?.length) body.progress_update = extras.progress_update;
  if (extras.acknowledgements?.length) body.acknowledgements = extras.acknowledgements;
  const ifMatch = extras.ifMatch ?? getWorkspaceRevision();
  const res = await client.patch<PatchRecordResult>(`/records/${kind}/${id}`, body, { ifMatch });
  return withRev(res);
}

export async function createModule(data: Record<string, unknown>) {
  return withRev(await apiClient.post<Record<string, unknown>>('/modules', data));
}

export async function createStage(data: Record<string, unknown>) {
  return withRev(await apiClient.post<Record<string, unknown>>('/stages', data));
}

export async function updateModule(id: number, changes: Record<string, unknown>, ifMatch?: number | string) {
  return withRev(await apiClient.patch<Record<string, unknown>>(`/modules/${id}`, changes, { ifMatch: ifMatch ?? getWorkspaceRevision() }));
}

export async function runCommands(
  ops: CommandOp[],
  options: { acknowledgements?: Array<{ type: string; id: number; name?: string }>; ifMatch?: number | string; source?: string } = {},
) {
  const ifMatch = options.ifMatch ?? getWorkspaceRevision();
  const body: Record<string, unknown> = { ops };
  if (options.acknowledgements?.length) body.acknowledgements = options.acknowledgements;
  if (options.source) body.source = options.source;
  const res = await apiClient.post<{ results: Array<Record<string, unknown>>; aliases: Record<string, number> }>(
    '/commands',
    body,
    { ifMatch, headers: { 'If-Match': formatIfMatch(ifMatch) } },
  );
  return withRev(res);
}

export async function precheckLocal(
  kind: RecordKind,
  candidate: Record<string, unknown>,
  excludeId?: number | null,
  signal?: AbortSignal,
) {
  const body: Record<string, unknown> = { kind, candidate };
  if (excludeId !== undefined && excludeId !== null) body.exclude_id = excludeId;
  const res = await apiClient.post<PrecheckResult>('/precheck/local', body, { signal, timeoutMs: 8000 });
  return withRev(res);
}

export async function fetchGantt(
  params: { start?: string; end?: string; module_id?: number | null; status?: string } = {},
  signal?: AbortSignal,
) {
  const clean: Record<string, string | number> = {};
  if (params.start) clean.start = params.start;
  if (params.end) clean.end = params.end;
  if (params.module_id) clean.module_id = params.module_id;
  if (params.status) clean.status = params.status;
  const res = await apiClient.get<GanttDataResult>('/gantt', { params: qp(clean), signal });
  return withRev(res);
}

export async function fetchGraph(params: { module_id?: number | null; limit?: number } = {}, signal?: AbortSignal) {
  const clean: Record<string, number> = {};
  if (params.module_id) clean.module_id = params.module_id;
  if (params.limit) clean.limit = params.limit;
  const res = await apiClient.get<GraphDataResult>('/graph', { params: qp(clean), signal });
  return withRev(res);
}

export async function fetchNeighborhood(
  root: string,
  depth: 1 | 2 = 1,
  types?: string,
  signal?: AbortSignal,
) {
  const params: Record<string, string | number> = { root, depth };
  if (types) params.types = types;
  const res = await apiClient.get<GraphDataResult>('/graph/neighborhood', { params: qp(params), signal });
  return withRev(res);
}

export async function fetchDashboardSummary() {
  return withRev(await apiClient.get<DashboardSummaryData>('/dashboard-summary'));
}

export async function fetchViews(viewKind?: string) {
  return withRev(await apiClient.get<SavedViewData[]>('/views', { params: viewKind ? { view_kind: viewKind } : undefined }));
}

export async function createSavedView(body: { name: string; view_kind: string; config: Record<string, unknown>; is_default?: boolean }) {
  return withRev(await apiClient.post<SavedViewData>('/views', body));
}

export async function updateSavedView(
  id: string,
  changes: Record<string, unknown>,
  ifMatch?: number | string,
) {
  return withRev(await apiClient.patch<SavedViewData>(`/views/${id}`, changes, { ifMatch: ifMatch ?? getWorkspaceRevision() }));
}

export async function deleteSavedView(id: string, ifMatch?: number | string) {
  const rev = ifMatch ?? getWorkspaceRevision();
  return withRev(await apiClient.post<Record<string, unknown>>(`/views/${id}/delete`, {}, ifMatchHeaderOptions(rev)));
}
