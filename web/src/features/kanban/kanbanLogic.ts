import type { ModuleNode, RecordKind, RecordSummary, StageNode } from '../../api/types';
import { addDays, localToday } from '../records/format';

export function defaultKanbanDateRange(today: string = localToday()): { date_from: string; date_to: string } {
  const [y, m, d] = today.slice(0, 10).split('-').map(Number);
  const dayOfWeek = new Date(y, (m || 1) - 1, d || 1).getDay();
  const weekMonday = addDays(today.slice(0, 10), -((dayOfWeek + 6) % 7));
  return { date_from: addDays(weekMonday, -7), date_to: addDays(weekMonday, 13) };
}

export type KanbanGroupBy = 'status' | 'module';

export interface KanbanTypeTab {
  key: string;
  label: string;
  kind: RecordKind;
  agendaType?: string;
}

export const KANBAN_TYPE_TABS: KanbanTypeTab[] = [
  { key: 'task', label: '工作', kind: 'task' },
  { key: 'risk', label: '风险', kind: 'risk' },
  { key: 'report', label: '汇报', kind: 'agenda', agendaType: 'report' },
  { key: 'communicate', label: '沟通', kind: 'agenda', agendaType: 'communicate' },
  { key: 'decide', label: '决策', kind: 'agenda', agendaType: 'decide' },
];

export type KanbanTypeTabKey = 'task' | 'risk' | 'report' | 'communicate' | 'decide';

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

export const KANBAN_STATUS_ORDER = ['todo', 'doing', 'done'] as const;
export type KanbanStatusColumn = (typeof KANBAN_STATUS_ORDER)[number];
export const KANBAN_STATUS_LABELS: Record<KanbanStatusColumn, string> = {
  todo: '待办',
  doing: '进行中',
  done: '已完成',
};

export function normalizeKanbanStatus(kind: string, status: string): KanbanStatusColumn {
  if (status === 'doing') return 'doing';
  if (status === 'done' || (kind === 'risk' && (status === 'resolved' || status === 'ignored'))) return 'done';
  return 'todo';
}

export function statusesForKanbanColumn(colKey: string, kinds: RecordKind[]): string[] {
  const values: string[] = [];
  for (const kind of kinds.length ? kinds : (['task'] as RecordKind[])) {
    const mapped = colKey === 'doing'
      ? ['doing']
      : colKey === 'done'
        ? (kind === 'risk' ? ['resolved', 'ignored'] : ['done'])
        : [kind === 'task' ? 'todo' : 'open'];
    for (const s of mapped) if (!values.includes(s)) values.push(s);
  }
  return values;
}

export function buildKanbanColumns(
  groupBy: KanbanGroupBy,
  _kinds: RecordKind[],
  modules: ModuleNode[],
): KanbanColumnSpec[] {
  if (groupBy === 'status') {
    return KANBAN_STATUS_ORDER.map((key) => ({ key, label: KANBAN_STATUS_LABELS[key] }));
  }
  return modules
    .filter((m) => !m.archived)
    .map((m) => ({ key: String(m.id), label: m.name, sublabel: '模块' }));
}

export function queryForColumn(
  groupBy: KanbanGroupBy,
  colKey: string,
  kinds: RecordKind[] = ['task', 'risk', 'agenda'],
): Record<string, string | number> {
  if (groupBy === 'status') return { status: statusesForKanbanColumn(colKey, kinds).join(',') };
  return { module_id: Number(colKey) };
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
    if (!KANBAN_STATUS_ORDER.includes(targetKey as KanbanStatusColumn)) {
      return { ok: false, reason: `未知目标列「${targetKey}」` };
    }
    if (normalizeKanbanStatus(item.kind, item.status) === targetKey) {
      return { ok: false, reason: '已在目标列' };
    }
    if (targetKey === 'done') {
      return { ok: true, changes: item.kind === 'risk' ? {} : { status: 'done' }, targetStatus: 'done' };
    }
    const nextStatus = targetKey === 'doing' ? 'doing' : (item.kind === 'task' ? 'todo' : 'open');
    return { ok: true, changes: { status: nextStatus }, targetStatus: nextStatus };
  }
  const mid = Number(targetKey);
  if (Number(item.module_id) === mid) return { ok: false, reason: '已在目标模块' };
  const targetMod = modules.find((m) => Number(m.id) === mid);
  const stages = (targetMod?.stages ?? []).filter((s) => !s.archived);
  const currentStageInTarget = stages.some((s) => Number(s.id) === Number(item.stage_id));
  if (currentStageInTarget) return { ok: true, changes: { module_id: mid } };
  return {
    ok: false,
    reason: '该工作所属阶段不在目标模块，请选择目标阶段',
    needsStagePick: { moduleId: mid, stages },
  };
}

export function itemMatchesColumn(groupBy: KanbanGroupBy, colKey: string, item: RecordSummary): boolean {
  if (groupBy === 'status') return normalizeKanbanStatus(item.kind, item.status) === colKey;
  return Number(item.module_id ?? -1) === Number(colKey);
}
