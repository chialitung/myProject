export interface AiUsageToday {
  date: string;
  calls: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  estimated_cost_yuan: number;
  actual_cost_yuan: number;
}

export interface AiUsageDailyItem extends AiUsageToday {
  peak_calls: number;
  offpeak_calls: number;
}

export interface AiUsageData {
  today?: AiUsageToday;
  daily?: AiUsageDailyItem[];
  [key: string]: unknown;
}

export interface AiModelsResult {
  ok: boolean;
  models: string[];
  message: string;
  model?: string;
  count?: number;
}

export interface ImportFieldChange {
  field: string;
  before: string;
  after: string;
}

export interface ImportDiffItem {
  entity: string;
  action: string;
  id: number | string;
  title: string;
  changes: ImportFieldChange[];
}

export function formatCostYuan(value: unknown): string {
  const n = typeof value === 'number' ? value : Number(value ?? 0);
  if (!Number.isFinite(n)) return '0.0000';
  const fixed = n.toFixed(4);
  return fixed === '-0.0000' ? '0.0000' : fixed;
}

export function formatDiffValue(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—';
  return String(value);
}

const ACTION_LABELS: Record<string, string> = {
  create: '新增',
  update: '更新',
  delete: '删除',
  conflict: '冲突',
};

const ENTITY_LABELS: Record<string, string> = {
  module: '模块',
  stage: '阶段',
  task: '任务',
  risk: '风险',
  agenda: '事项',
  requirement: '需求',
};

export function diffActionLabel(action: string): string {
  return ACTION_LABELS[action] ?? action;
}

export function entityTypeLabel(entity: string): string {
  return ENTITY_LABELS[entity] ?? entity;
}

export function diffActionVariant(action: string): 'ok' | 'info' | 'danger' | 'warn' | 'neutral' {
  if (action === 'create') return 'ok';
  if (action === 'update') return 'info';
  if (action === 'delete') return 'danger';
  if (action === 'conflict') return 'warn';
  return 'neutral';
}
