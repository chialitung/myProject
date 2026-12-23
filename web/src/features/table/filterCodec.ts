import type { LocationQuery, LocationQueryRaw } from 'vue-router';
import type { ListRecordsParams } from '../../api/modules';
import { addDays, localToday } from '../records/format';

export interface TableFilterState {
  kind: string;
  status: string;
  module_id: number | null;
  stage_id: number | null;
  owner: string;
  q: string;
  date_from: string;
  date_to: string;
  need_info: number | null;
  overdue: boolean;
  sort: string;
  order: 'asc' | 'desc';
}

export const TABLE_SORT_FIELDS = ['order_no', 'due_date', 'plan_start', 'title', 'updated_at', 'status', 'created_at'] as const;

export function defaultTableFilters(): TableFilterState {
  return {
    kind: '',
    status: '',
    module_id: null,
    stage_id: null,
    owner: '',
    q: '',
    date_from: '',
    date_to: '',
    need_info: null,
    overdue: false,
    sort: 'order_no',
    order: 'asc',
  };
}

function firstString(value: unknown): string {
  if (Array.isArray(value)) return typeof value[0] === 'string' ? value[0] : '';
  return typeof value === 'string' ? value : '';
}

function toIntOrNull(value: unknown): number | null {
  const text = firstString(value);
  if (!text) return null;
  const n = Number(text);
  return Number.isInteger(n) && n > 0 ? n : null;
}

export function parseTableQuery(query: LocationQuery | Record<string, unknown>): TableFilterState {
  const base = defaultTableFilters();
  const q = query as Record<string, unknown>;
  const sort = firstString(q.sort);
  const order = firstString(q.order).toLowerCase();
  const needInfoRaw = firstString(q.need_info);
  base.kind = firstString(q.kind);
  base.status = firstString(q.status);
  base.module_id = toIntOrNull(q.module_id);
  base.stage_id = toIntOrNull(q.stage_id);
  base.owner = firstString(q.owner);
  base.q = firstString(q.q);
  base.date_from = firstString(q.date_from);
  base.date_to = firstString(q.date_to);
  base.need_info = needInfoRaw === '0' || needInfoRaw === '1' ? Number(needInfoRaw) : null;
  base.overdue = ['1', 'true'].includes(firstString(q.overdue));
  if (TABLE_SORT_FIELDS.includes(sort as (typeof TABLE_SORT_FIELDS)[number])) base.sort = sort;
  if (order === 'desc' || order === 'asc') base.order = order;

  const dueLt = firstString(q.due_date_lt);
  if (dueLt === 'today' || dueLt) {
    const cutoff = dueLt === 'today' ? localToday() : dueLt;
    if (/^\d{4}-\d{2}-\d{2}$/.test(cutoff)) base.date_to = addDays(cutoff, -1);
  }
  if (firstString(q.status_ne) === 'done' && !base.status) base.status = 'todo,doing';
  return base;
}

export function serializeTableQuery(filters: TableFilterState): LocationQueryRaw {
  const out: LocationQueryRaw = {};
  if (filters.kind) out.kind = filters.kind;
  if (filters.status) out.status = filters.status;
  if (filters.module_id !== null) out.module_id = String(filters.module_id);
  if (filters.stage_id !== null) out.stage_id = String(filters.stage_id);
  if (filters.owner) out.owner = filters.owner;
  if (filters.q) out.q = filters.q;
  if (filters.date_from) out.date_from = filters.date_from;
  if (filters.date_to) out.date_to = filters.date_to;
  if (filters.need_info === 0 || filters.need_info === 1) out.need_info = String(filters.need_info);
  if (filters.overdue) out.overdue = '1';
  if (filters.sort !== 'order_no') out.sort = filters.sort;
  if (filters.order !== 'asc') out.order = filters.order;
  return out;
}

export function filtersToApiParams(filters: TableFilterState): ListRecordsParams {
  const params: ListRecordsParams = {
    sort: filters.sort,
    order: filters.order,
  };
  if (filters.kind) params.kind = filters.kind;
  if (filters.status) params.status = filters.status;
  if (filters.module_id !== null) params.module_id = filters.module_id;
  if (filters.stage_id !== null) params.stage_id = filters.stage_id;
  if (filters.owner) params.owner = filters.owner;
  if (filters.q) params.q = filters.q;
  if (filters.date_from) params.date_from = filters.date_from;
  if (filters.date_to) params.date_to = filters.date_to;
  if (filters.need_info === 0 || filters.need_info === 1) params.need_info = filters.need_info;
  if (filters.overdue) {
    params.kind = 'task';
    params.status = 'todo,doing';
    params.date_to = addDays(localToday(), -1);
    delete params.date_from;
  }
  return params;
}

export function mergeTableQuery(
  current: LocationQuery,
  filters: TableFilterState,
  extra?: Record<string, string | null>,
): LocationQueryRaw {
  const merged: LocationQueryRaw = { ...serializeTableQuery(filters) };
  const rec = current.rec;
  if (rec !== undefined && rec !== null && rec !== '') merged.rec = rec as string | string[];
  if (current.view !== undefined && current.view !== null && current.view !== '') merged.view = current.view as string | string[];
  for (const [k, v] of Object.entries(extra ?? {})) {
    if (v === null) delete merged[k];
    else merged[k] = v;
  }
  return merged;
}
