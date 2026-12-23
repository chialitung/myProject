export type ReqStatus = 'review' | 'scheduled' | 'deferred' | 'discarded';

export const REQ_STATUS_LABELS: Record<string, string> = {
  review: '待评估',
  scheduled: '已进版',
  deferred: '暂缓',
  discarded: '已废弃',
};

export const REQ_LINK_TYPE_LABELS: Record<string, string> = {
  contains: '包含子功能',
  depends: '依赖',
  evolves: '演进自',
  replaces: '取代',
  duplicate: '重复于',
};

export interface RequirementFormState {
  id: string;
  title: string;
  requester: string;
  proposed_at: string;
  description: string;
  status: string;
  version: string;
  reason: string;
  module_id: number | null;
}

export function requirementFieldRules(status: string) {
  return {
    showVersion: status === 'scheduled',
    versionRequired: status === 'scheduled',
    showReason: status === 'discarded',
    reasonRequired: status === 'discarded',
  };
}

export function applyRequirementStatusChange(form: RequirementFormState, nextStatus: string): RequirementFormState {
  const rules = requirementFieldRules(nextStatus);
  return {
    ...form,
    status: nextStatus,
    version: rules.showVersion ? form.version : '',
    reason: rules.showReason ? form.reason : '',
  };
}

export function validateRequirementForm(form: RequirementFormState): Record<string, string> {
  const errors: Record<string, string> = {};
  if (!/^[A-Za-z0-9_-]{1,64}$/.test(form.id.trim())) errors.id = '需求编号须为 1–64 位字母、数字、下划线或短横线';
  if (!form.title.trim()) errors.title = '请填写需求标题';
  if (!form.requester.trim()) errors.requester = '请填写提出人';
  if (!/^\d{4}-\d{2}-\d{2}$/.test(form.proposed_at)) errors.proposed_at = '请填写有效的提出日期';
  if (!form.description.trim()) errors.description = '请填写需求描述';
  if (!form.module_id || form.module_id <= 0) errors.module_id = '请选择有效的所属模块';
  const rules = requirementFieldRules(form.status);
  if (rules.versionRequired && !form.version.trim()) errors.version = '请填写目标版本';
  if (!rules.showVersion && form.version.trim()) errors.version = '当前状态不适用该字段';
  if (rules.reasonRequired && !form.reason.trim()) errors.reason = '请填写废弃原因';
  if (!rules.showReason && form.reason.trim()) errors.reason = '当前状态不适用该字段';
  return errors;
}

export function buildRequirementSavePayload(
  form: RequirementFormState,
  progress?: Array<{ id: string; date: string; body: string }>,
): Record<string, unknown> {
  const rules = requirementFieldRules(form.status);
  const item: Record<string, unknown> = {
    id: form.id.trim(),
    title: form.title.trim(),
    requester: form.requester.trim(),
    proposed_at: form.proposed_at,
    description: form.description.trim(),
    status: form.status,
    version: rules.showVersion ? form.version.trim() : '',
    reason: rules.showReason ? form.reason.trim() : '',
    module_id: form.module_id,
  };
  if (progress && progress.length) item.progress = progress;
  return item;
}

export function generateRequirementId(now = Date.now()): string {
  return `R${now.toString(36).toUpperCase()}${Math.random().toString(36).slice(2, 6).toUpperCase()}`;
}

export function todayIso(): string {
  return new Date().toISOString().slice(0, 10);
}
