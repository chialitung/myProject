import type { RecordKind } from '../../api/types';

export const KIND_LABELS: Record<string, string> = {
  task: '工作项',
  risk: '风险',
  agenda: '事项',
};

export const STATUS_LABELS: Record<string, string> = {
  todo: '待办',
  doing: '进行中',
  done: '已完成',
  open: '未关闭',
  resolved: '已解决',
  ignored: '已忽略',
  not_started: '未开始',
  in_progress: '进行中',
  blocked: '阻塞',
  na: '不适用',
};

export const AGENDA_TYPE_LABELS: Record<string, string> = {
  report: '汇报',
  communicate: '沟通',
  decide: '决策',
};

export const LINK_TYPE_LABELS: Record<string, string> = {
  depends: '前置依赖',
  next: '后续推进',
  progress: '进展关联',
  related: '相关',
};

export const STAGE_STATUS_LABELS: Record<string, string> = {
  not_started: '未开始',
  in_progress: '进行中',
  done: '已完成',
  blocked: '阻塞',
  na: '不适用',
};

export function statusesForKind(kind: RecordKind | string): string[] {
  if (kind === 'task') return ['todo', 'doing', 'done'];
  if (kind === 'risk') return ['open', 'doing', 'resolved', 'ignored'];
  return ['open', 'doing', 'done'];
}

export function isRecordDone(kind: string, status: string): boolean {
  if (kind === 'task') return status === 'done';
  if (kind === 'risk') return status === 'resolved' || status === 'ignored';
  return status === 'done';
}

export function localToday(): string {
  const d = new Date();
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

export function formatDateLocal(date: Date): string {
  const y = date.getFullYear();
  const m = String(date.getMonth() + 1).padStart(2, '0');
  const d = String(date.getDate()).padStart(2, '0');
  return `${y}-${m}-${d}`;
}

export function addDays(dateStr: string, days: number): string {
  const [y, m, d] = dateStr.slice(0, 10).split('-').map(Number);
  const dt = new Date(Date.UTC(y, (m || 1) - 1, d || 1));
  dt.setUTCDate(dt.getUTCDate() + days);
  return dt.toISOString().slice(0, 10);
}

export function diffDays(fromDate: string, toDate: string): number {
  const a = fromDate.slice(0, 10).split('-').map(Number);
  const b = toDate.slice(0, 10).split('-').map(Number);
  const ms = Date.UTC(b[0], b[1] - 1, b[2]) - Date.UTC(a[0], a[1] - 1, a[2]);
  return Math.round(ms / 86400000);
}

export function statusBadgeVariant(status: string): 'ok' | 'warn' | 'info' | 'neutral' | 'danger' {
  if (status === 'done' || status === 'resolved') return 'ok';
  if (status === 'doing' || status === 'in_progress') return 'info';
  if (status === 'open') return 'warn';
  if (status === 'blocked') return 'danger';
  return 'neutral';
}
