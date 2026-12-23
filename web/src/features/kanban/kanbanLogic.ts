import type { ModuleNode, RecordKind, RecordSummary, StageNode } from '../../api/types';
import { STATUS_LABELS, statusesForKind } from '../records/format';

export type KanbanGroupBy = 'stage' | 'status' | 'owner' | 'module';

export interface KanbanColumnSpec {
  key: string;
  label: string;
  sublabel?: string;
  count?: number;
}

export interface KanbanColumnData extends KanbanColumnSpec {
  items: RecordSummary[];
  nextCursor: string | null;
  hasMore: boolean;
  loading: boolean;
  loaded: boolean;
  error?: string;
  renderLimit: number;
}

export const TASK_STATUS_ORDER = ['todo', 'doing', 'done'];
export const ALL_STATUS_ORDER = ['todo', 'doing', 'done', 'open', 'resolved', 'ignored'];

export function buildKanbanColumns(
  groupBy: KanbanGroupBy,
  kinds: RecordKind[],
  modules: ModuleNode[],
  apiGroups: Array<{ key: string | number | null; count: number }> = [],
): KanbanColumnSpec[] {
  if (groupBy === 'status') {
    const statuses: string[] = [];
    for (const kind of (kinds.length ? kinds : ['task'] as RecordKind[])) {
      for (const s of statusesForKind(kind)) if (!statuses.includes(s)) statuses.push(s);
    }
    const ordered = ALL_STATUS_ORDER.filter((s) => statuses.includes(s));
    const counts = new Map<string, number>();
    for (const g of apiGroups) counts.set(String(g.key), g.count);
    return ordered.map((s) => ({ key: s, label: STATUS_LABELS[s] ?? s, count: counts.get(s) }));
  }

  const nonArchivedModules = modules.filter((m) => !m.archived);
  if (groupBy === 'stage') {
    const cols: KanbanColumnSpec[] = [];
    for (const mod of nonArchivedModules) {
      for (const st of (mod.stages ?? []) as StageNode[]) {
        if (st.archived) continue;
        cols.push({ key: String(st.id), label: st.name, sublabel: mod.name });
      }
    }
    return cols;
  }

  if (groupBy === 'module') {
    return nonArchivedModules.map((m) => ({ key: String(m.id), label: m.name, sublabel: '模块' }));
  }

  const seen = new Map<string, { key: string; label: string; count: number }>();
  for (const g of apiGroups) {
    const raw = g.key === null || g.key === undefined ? '' : String(g.key);
    const key = raw || '__none__';
    seen.set(key, { key, label: raw || '未分配', count: g.count });
  }
  return Array.from(seen.values()).sort((a, b) => (b.count ?? 0) - (a.count ?? 0));
}

export function findStageOwnerModule(modules: ModuleNode[], stageId: number | null | undefined): ModuleNode | undefined {
  if (stageId === null || stageId === undefined) return undefined;
  return modules.find((m) => (m.stages ?? []).some((s) => Number(s.id) === Number(stageId)));
}

export function queryForColumn(groupBy: KanbanGroupBy, colKey: string): Record<string, string | number> {
  if (groupBy === 'status') return { status: colKey };
  if (groupBy === 'stage') return { stage_id: Number(colKey) };
  if (groupBy === 'module') return { module_id: Number(colKey) };
  if (colKey === '__none__') return {};
  return { owner: colKey };
}

export type KanbanMovePlan =
  | { ok: true; changes: Record<string, unknown>; targetStatus?: string }
  | { ok: false; reason: string; needsStagePick?: { moduleId: number; stages: StageNode[] } };

export function buildKanbanMovePlan(
  groupBy: KanbanGroupBy,
  targetKey: string,
  item: RecordSummary,
  modules: ModuleNode[],
): KanbanMovePlan {
  if (groupBy === 'status') {
    const allowed = statusesForKind(item.kind);
    if (!allowed.includes(targetKey)) {
      return { ok: false, reason: `状态「${STATUS_LABELS[targetKey] ?? targetKey}」不适用于${item.kind === 'task' ? '工作项' : item.kind === 'risk' ? '风险' : '事项'}` };
    }
    if (item.status === targetKey) return { ok: false, reason: '已在目标状态' };
    return { ok: true, changes: { status: targetKey }, targetStatus: targetKey };
  }
  if (groupBy === 'stage') {
    const sid = Number(targetKey);
    const mod = findStageOwnerModule(modules, sid);
    const changes: Record<string, unknown> = { stage_id: sid };
    if (mod) changes.module_id = mod.id;
    if (Number(item.stage_id) === sid) return { ok: false, reason: '已在目标阶段' };
    return { ok: true, changes };
  }
  if (groupBy === 'module') {
    const mid = Number(targetKey);
    if (Number(item.module_id) === mid) return { ok: false, reason: '已在目标模块' };
    const targetMod = modules.find((m) => Number(m.id) === mid);
    const stages = (targetMod?.stages ?? []).filter((s) => !s.archived);
    const currentStageInTarget = stages.some((s) => Number(s.id) === Number(item.stage_id));
    if (currentStageInTarget) return { ok: true, changes: { module_id: mid } };
    return {
      ok: false,
      reason: '该工作项所属阶段不在目标模块，请选择目标阶段',
      needsStagePick: { moduleId: mid, stages },
    };
  }
  const nextOwner = targetKey === '__none__' ? '' : targetKey;
  if (!nextOwner) return { ok: false, reason: '不能移入未分配列，请直接编辑负责人' };
  if ((item.owner ?? '') === nextOwner) return { ok: false, reason: '负责人未变化' };
  return { ok: true, changes: { owner: nextOwner } };
}

export function itemMatchesColumn(groupBy: KanbanGroupBy, colKey: string, item: RecordSummary): boolean {
  if (groupBy === 'status') return item.status === colKey;
  if (groupBy === 'stage') return Number(item.stage_id ?? -1) === Number(colKey);
  if (groupBy === 'module') return Number(item.module_id ?? -1) === Number(colKey);
  return (item.owner || '__none__') === (colKey || '__none__');
}
