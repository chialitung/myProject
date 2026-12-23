import type { ActionPlanItem } from '../../api/ai';

export const ACTION_KIND_LABELS: Record<string, string> = {
  polish_only: '纯润色',
  schedule_change: '排期变更',
  status_change: '状态变更',
  relation_change: '关系变更',
  content_edit: '内容变更',
  business_change: '业务变更',
};

export const PRECHECK_STATUS_LABELS: Record<string, string> = {
  ready: '就绪',
  conflict: '冲突',
  invalid: '无效',
};

export const APPLY_STATUS_LABELS: Record<string, string> = {
  applied: '已应用',
  skipped: '已跳过',
  failed: '失败',
};

export function actionKindLabel(kind: string): string {
  return ACTION_KIND_LABELS[kind] ?? kind;
}

export function precheckStatusLabel(status: string): string {
  return PRECHECK_STATUS_LABELS[status] ?? status;
}

export function applyStatusLabel(status: string): string {
  return APPLY_STATUS_LABELS[status] ?? status;
}

export function defaultActionPlanSelection(items: ActionPlanItem[]): string[] {
  return items.filter((it) => it.precheck_status === 'ready').map((it) => it.plan_item_id);
}

export function isEditableDiffField(field: string): boolean {
  return !['id', 'created_at', 'updated_at', 'revision'].includes(field) && !field.endsWith('_json');
}

export function buildPlanOverrides(edits: Record<string, Record<string, string>>): Record<string, Record<string, unknown>> {
  const out: Record<string, Record<string, unknown>> = {};
  for (const [pid, fields] of Object.entries(edits)) {
    const clean: Record<string, unknown> = {};
    for (const [field, raw] of Object.entries(fields)) {
      if (!isEditableDiffField(field)) continue;
      if (raw === '') continue;
      clean[field] = raw;
    }
    if (Object.keys(clean).length) out[pid] = clean;
  }
  return out;
}
