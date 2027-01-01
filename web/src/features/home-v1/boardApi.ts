import { apiClient, createUuid, formatIfMatch } from '../../api/client';
import type { RelationEdge } from '../../models/home/types';

export interface FieldErrorItem {
  field: string;
  message: string;
}

export function toBackendField(field: string): string {
  const map: Record<string, string> = {
    planStart: 'plan_start', dueDate: 'due_date', actualDate: 'actual_date', needInfo: 'need_info',
    moduleId: 'module_id', stageId: 'stage_id', sourceProgress: 'source_progress',
    doneDate: 'done_date', completionTaskId: 'completion_task_id', completionTaskPending: 'completion_task_pending',
    resolvedAt: 'resolved_at', taskId: 'task_id', orderNo: 'order_no',
    type: 'type', desc: 'desc',
  };
  return map[field] || field;
}

export function fromBackendField(field: string, kind: string): string {
  const common: Record<string, string> = {
    module_id: 'module', stage_id: 'stage', title: 'title', status: 'status', owner: 'owner',
    detail: 'detail', desc: 'desc', action: 'action', note: 'note', due: 'due',
    conclusion: 'conclusion', result: 'result', task_id: 'task', progress: 'progress-body',
  };
  if (kind === 'task') {
    return ({
      plan_start: 'plan-start', due_date: 'due', actual_date: 'actual', need_info: 'owner',
      source_progress: 'detail',
    } as Record<string, string>)[field] || common[field] || field;
  }
  if (kind === 'agenda') {
    return ({
      due_date: 'due', done_date: 'date', agenda_type: 'type', completion_task_id: 'conclusion',
      completion_task_pending: 'status',
    } as Record<string, string>)[field] || common[field] || field;
  }
  return common[field] || field;
}

export function extractFieldErrors(err: unknown, kind: string): Record<string, string> {
  const out: Record<string, string> = {};
  const details = (err as { details?: Record<string, unknown> | null })?.details;
  const fields = Array.isArray(details?.fields) ? details?.fields as Array<{ field?: string; message?: string }> : [];
  for (const f of fields) {
    if (f?.field && f.message) out[fromBackendField(String(f.field), kind)] = String(f.message);
  }
  if (!Object.keys(out).length && typeof details?.field === 'string') {
    out[fromBackendField(details.field, kind)] = (err as Error)?.message || '字段校验未通过';
  }
  return out;
}

export interface RecordFormPayload {
  changes: Record<string, unknown>;
  progressAdd: Array<{ date: string; body: string }>;
}

export async function createRecord(kind: 'task' | 'risk' | 'agenda', data: Record<string, unknown>, progressAdd: Array<{ id?: string; date: string; body: string }>) {
  const res = await apiClient.post<{ id: number } & Record<string, unknown>>('/records', { kind, data }, { idempotencyKey: createUuid() });
  const createdId = Number((res.data as { id?: number })?.id ?? (res.data as unknown as { item?: { id: number } })?.item?.id);
  if (progressAdd.length && createdId) {
    const latest = await apiClient.get<unknown>('/home-board');
    const rev = latest.revision ?? res.revision ?? 0;
    await apiClient.patch(`/records/${kind}/${createdId}`, { changes: {}, progress_add: progressAdd }, { ifMatch: rev });
  }
  return res;
}

export async function updateRecord(
  kind: 'task' | 'risk' | 'agenda',
  id: number,
  changes: Record<string, unknown>,
  progressAdd: Array<{ date: string; body: string }>,
  ifMatch: number,
  acknowledgements?: Array<{ type: string; id: number }>,
) {
  const body: Record<string, unknown> = { changes };
  if (progressAdd.length) body.progress_add = progressAdd;
  if (acknowledgements?.length) body.acknowledgements = acknowledgements;
  return apiClient.patch(`/records/${kind}/${id}`, body, { ifMatch });
}

export async function deleteRecord(kind: 'task' | 'risk' | 'agenda', id: number, ifMatch: number) {
  return apiClient.post('/commands', { ops: [{ op: 'delete', type: kind, id }] }, { ifMatch });
}

export async function createStage(data: Record<string, unknown>) {
  return apiClient.post<{ id: number }>('/stages', data, { idempotencyKey: createUuid() });
}

export async function updateStage(id: number, changes: Record<string, unknown>, ifMatch: number) {
  return apiClient.patch(`/stages/${id}`, { changes }, { ifMatch });
}

export async function createModule(name: string) {
  return apiClient.post('/modules', { name }, { idempotencyKey: createUuid() });
}

export async function updateModule(id: number, changes: Record<string, unknown>, ifMatch: number) {
  return apiClient.patch(`/modules/${id}`, { changes }, { ifMatch });
}

export async function deleteModule(id: number, name: string, ifMatch: number) {
  return apiClient.post(`/modules/${id}/delete`, { name }, { ifMatch });
}

export async function deleteStage(id: number, name: string, ifMatch: number) {
  return apiClient.post(`/stages/${id}/delete`, { name }, { ifMatch });
}

export async function reorderModules(ids: number[], ifMatch: number) {
  return apiClient.post('/reorder', { kind: 'module', ids }, { ifMatch });
}

export async function createRelation(from: string, to: string, type: string, ifMatch: number) {
  return apiClient.post('/links', { from, to, type }, { ifMatch });
}

export async function deleteRelation(edge: RelationEdge, ifMatch: number) {
  return apiClient.post('/links/delete', { from: edge.from, to: edge.to, type: edge.type, progress_id: edge.progressId }, { ifMatch });
}

export async function commitRelationBatch(ops: Array<Record<string, unknown>>, ifMatch: number) {
  return apiClient.post('/commands', { ops }, {
    ifMatch,
    headers: { 'If-Match': formatIfMatch(ifMatch) },
    idempotencyKey: createUuid(),
  });
}
