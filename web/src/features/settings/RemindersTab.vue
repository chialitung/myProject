<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import { useRoute } from 'vue-router';
import { apiClient, ApiError } from '../../api/client';
import { freshWorkspaceRevision } from '../../api/ai';
import {
  createReminderPlan,
  deleteReminderPlan,
  listReminderPlans,
  reauthorizeReminderPlan,
  tickReminders,
  updateReminderPlan,
} from '../../api/settings';
import type { ReminderPlan } from '../../api/settings';
import type { Stakeholder } from '../../api/types';
import { UiBadge, UiButton, UiDialog, UiEmptyState } from '../../components/ui';
import { useWorkspaceStore } from '../../stores/workspace';
import DeliveryLogPanel from './DeliveryLogPanel.vue';
import {
  buildSchedulePayload,
  buildScopePayload,
  insertTokenAtCursor,
  REMINDER_VARIABLES,
  WEEKDAY_OPTIONS,
} from './reminderFormLogic';
import type { ReminderPreviewData, ReminderTemplateItem } from './reminderFormLogic';

interface PlanFormState {
  name: string;
  enabled: boolean;
  kind: string;
  days: number[];
  time: string;
  timezone: string;
  scopeMode: string;
  recipients: string;
  stakeholderIds: number[];
  subject: string;
  body: string;
}

const DEFAULT_BODY = '项目：{{project}}\n日期：{{date}}\n本次命中 {{count}} 项：\n{{items}}';

const route = useRoute();
const workspace = useWorkspaceStore();
const fallbackStakeholders = ref<Stakeholder[]>([]);
const stakeholders = computed(() =>
  workspace.stakeholders.length ? workspace.stakeholders : fallbackStakeholders.value,
);
const plans = ref<ReminderPlan[]>([]);
const loading = ref(false);
const errorMsg = ref('');
const noticeMsg = ref('');
const deleteTarget = ref<ReminderPlan | null>(null);
const deleteOpen = ref(false);
const deleting = ref(false);
const ticking = ref(false);
const tickSummary = ref('');

const formOpen = ref(false);
const editingId = ref<string | null>(null);
const saving = ref(false);
const bodyInput = ref<HTMLTextAreaElement | null>(null);
const form = ref<PlanFormState>(emptyForm());

const previewDate = ref(localToday());
const previewLoading = ref(false);
const previewData = ref<ReminderPreviewData | null>(null);

const runOpen = ref(false);
const runTarget = ref<ReminderPlan | null>(null);
const running = ref(false);

const deliveryPanel = ref<InstanceType<typeof DeliveryLogPanel> | null>(null);
let appliedTemplateId = '';

function localToday(): string {
  const d = new Date(Date.now() - new Date().getTimezoneOffset() * 60000);
  return d.toISOString().slice(0, 10);
}

function emptyForm(): PlanFormState {
  return {
    name: '',
    enabled: true,
    kind: 'daily',
    days: [1, 2, 3, 4, 5],
    time: '09:00',
    timezone: 'Asia/Shanghai',
    scopeMode: 'explicit',
    recipients: '',
    stakeholderIds: [],
    subject: '【{{project}}】进展提醒 {{date}}',
    body: DEFAULT_BODY,
  };
}

function draftPayload() {
  return {
    name: form.value.name.trim(),
    enabled: form.value.enabled,
    schedule: buildSchedulePayload(form.value),
    scope: buildScopePayload(form.value),
    template: { subject: form.value.subject, body: form.value.body },
  };
}

async function refresh() {
  loading.value = true;
  errorMsg.value = '';
  try {
    const p = await listReminderPlans();
    plans.value = p.data.items ?? [];
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '提醒计划加载失败';
  } finally {
    loading.value = false;
  }
}

async function loadStakeholders() {
  if (workspace.stakeholders.length) return;
  try {
    const res = await apiClient.get<Stakeholder[]>('/stakeholders');
    fallbackStakeholders.value = Array.isArray(res.data) ? res.data : [];
  } catch {
    fallbackStakeholders.value = [];
  }
}

function openCreate() {
  editingId.value = null;
  form.value = emptyForm();
  previewData.value = null;
  formOpen.value = true;
}

function openEdit(plan: ReminderPlan) {
  editingId.value = plan.id;
  const sched = plan.schedule as unknown as { kind?: string; time?: string; timezone?: string; days?: number[] };
  const scope = (plan.scope || {}) as Record<string, unknown>;
  const ids = Array.isArray(scope.recipient_stakeholder_ids)
    ? scope.recipient_stakeholder_ids.map(Number).filter((n) => n > 0)
    : [];
  form.value = {
    name: plan.name,
    enabled: Boolean(plan.enabled),
    kind: sched.kind || 'daily',
    days: Array.isArray(sched.days) && sched.days.length ? sched.days.map(Number) : [1, 2, 3, 4, 5],
    time: sched.time || '09:00',
    timezone: sched.timezone || 'Asia/Shanghai',
    scopeMode: ids.length && !(scope.emails as unknown[] | undefined)?.length && !(scope.recipients as unknown[] | undefined)?.length ? 'stakeholders' : 'explicit',
    recipients: ((scope.emails || scope.recipients || []) as string[]).join(', '),
    stakeholderIds: ids,
    subject: String(plan.template?.subject || ''),
    body: String(plan.template?.body || ''),
  };
  previewData.value = null;
  formOpen.value = true;
}

async function prefillFromTemplate(templateId: string) {
  if (!templateId || appliedTemplateId === templateId) return;
  appliedTemplateId = templateId;
  try {
    const res = await apiClient.get<{ items: ReminderTemplateItem[] }>('/settings/reminder-templates');
    const tpl = (res.data.items || []).find((it) => it.id === templateId);
    if (!tpl) {
      errorMsg.value = '所选模板不存在或已删除';
      return;
    }
    const scope = (tpl.scope || {}) as Record<string, unknown>;
    const ids = Array.isArray(scope.recipient_stakeholder_ids)
      ? scope.recipient_stakeholder_ids.map(Number).filter((n) => n > 0)
      : [];
    const emails = Array.isArray(scope.emails || scope.recipients)
      ? ((scope.emails || scope.recipients) as string[])
      : [];
    editingId.value = null;
    form.value = {
      name: tpl.name,
      enabled: true,
      kind: tpl.schedule?.kind || 'daily',
      days: Array.isArray(tpl.schedule?.days) && tpl.schedule.days.length ? [...tpl.schedule.days] : [1, 2, 3, 4, 5],
      time: tpl.schedule?.time || '09:00',
      timezone: tpl.schedule?.timezone || 'Asia/Shanghai',
      scopeMode: ids.length ? 'stakeholders' : 'explicit',
      recipients: emails.join(', '),
      stakeholderIds: ids,
      subject: String(tpl.template?.subject || ''),
      body: String(tpl.template?.body || ''),
    };
    previewData.value = null;
    formOpen.value = true;
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '模板预填失败';
  }
}

watch(
  () => route.query.template,
  (val) => {
    const raw = Array.isArray(val) ? val[0] : val;
    if (typeof raw === 'string' && raw) void prefillFromTemplate(raw);
  },
  { immediate: true },
);

function insertBodyVariable(token: string) {
  const el = bodyInput.value;
  const res = insertTokenAtCursor(form.value.body, token, el?.selectionStart, el?.selectionEnd);
  form.value.body = res.value;
  if (el) {
    requestAnimationFrame(() => {
      el.focus();
      el.setSelectionRange(res.caret, res.caret);
    });
  }
}

async function runPreview(): Promise<boolean> {
  if (previewLoading.value) return false;
  previewLoading.value = true;
  errorMsg.value = '';
  try {
    const res = await apiClient.post<ReminderPreviewData>('/reminders/preview', {
      ...draftPayload(),
      date: previewDate.value || undefined,
    });
    previewData.value = res.data;
    return true;
  } catch (err) {
    errorMsg.value = err instanceof ApiError ? err.message : '预览失败';
    return false;
  } finally {
    previewLoading.value = false;
  }
}

async function persistPlan(forceEnable: boolean): Promise<boolean> {
  if (!form.value.name.trim() || saving.value) return false;
  saving.value = true;
  errorMsg.value = '';
  try {
    const body: Record<string, unknown> = {
      ...draftPayload(),
      enabled: forceEnable ? true : form.value.enabled,
    };
    if (editingId.value) {
      if (forceEnable) body.reauthorize = true;
      const rev = await freshWorkspaceRevision();
      await updateReminderPlan(editingId.value, body, rev);
    } else {
      await createReminderPlan(body);
    }
    noticeMsg.value = forceEnable ? '计划已保存并启用（预览不发送邮件）' : '提醒计划已保存';
    formOpen.value = false;
    await refresh();
    return true;
  } catch (err) {
    errorMsg.value = err instanceof ApiError ? err.message : '提醒计划保存失败';
    return false;
  } finally {
    saving.value = false;
  }
}

async function onSavePlan() {
  await persistPlan(false);
}

async function onPreviewAndEnable() {
  if (!form.value.name.trim()) {
    errorMsg.value = '请先填写计划名称';
    return;
  }
  const ok = await runPreview();
  if (ok) await persistPlan(true);
}

async function onCardPreview(plan: ReminderPlan) {
  previewLoading.value = true;
  errorMsg.value = '';
  try {
    const res = await apiClient.post<ReminderPreviewData>(
      `/reminders/plans/${encodeURIComponent(plan.id)}/preview`,
      { date: previewDate.value || undefined },
    );
    previewData.value = res.data;
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '预览失败';
  } finally {
    previewLoading.value = false;
  }
}

function askRunNow(plan: ReminderPlan) {
  runTarget.value = plan;
  runOpen.value = true;
}

async function confirmRunNow() {
  if (!runTarget.value || running.value) return;
  running.value = true;
  errorMsg.value = '';
  try {
    const res = await apiClient.post<{ enqueued: number; skipped: number }>(
      `/reminders/plans/${encodeURIComponent(runTarget.value.id)}/run-now`,
      { confirm: true, send_now: true },
      { timeoutMs: 60000 },
    );
    noticeMsg.value = `已手动执行一次：新入队 ${res.data.enqueued} 条，跳过 ${res.data.skipped} 条`;
    runOpen.value = false;
    await refresh();
    await deliveryPanel.value?.refresh();
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '手动运行失败';
  } finally {
    running.value = false;
  }
}

function askDelete(plan: ReminderPlan) {
  deleteTarget.value = plan;
  deleteOpen.value = true;
}

async function onConfirmDelete() {
  if (!deleteTarget.value || deleting.value) return;
  deleting.value = true;
  try {
    const rev = await freshWorkspaceRevision();
    await deleteReminderPlan(deleteTarget.value.id, rev);
    deleteOpen.value = false;
    await refresh();
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '删除失败';
  } finally {
    deleting.value = false;
  }
}

async function onReauthorize(plan: ReminderPlan) {
  try {
    const rev = await freshWorkspaceRevision();
    await reauthorizeReminderPlan(plan.id, rev);
    await refresh();
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '重新授权失败';
  }
}

async function onTick() {
  ticking.value = true;
  try {
    const res = await tickReminders();
    tickSummary.value = Object.entries(res.data)
      .filter(([, v]) => typeof v === 'number')
      .map(([k, v]) => `${k}: ${v}`)
      .join(' · ') || JSON.stringify(res.data);
    await refresh();
    await deliveryPanel.value?.refresh();
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '扫描失败';
  } finally {
    ticking.value = false;
  }
}

onMounted(() => {
  void refresh();
  void loadStakeholders();
});
</script>

<template>
  <section class="tab-panel" aria-label="提醒计划设置">
    <div class="panel-head-row">
      <h2 class="panel-title">提醒计划</h2>
      <div class="head-actions">
        <UiButton size="sm" variant="secondary" :loading="ticking" data-testid="reminder-tick-btn" @click="onTick">立即扫描到期计划</UiButton>
        <UiButton size="sm" variant="primary" data-testid="reminder-new-btn" @click="openCreate">新建计划</UiButton>
      </div>
    </div>

    <p v-if="tickSummary" class="tick-summary" data-testid="reminder-tick-result" aria-live="polite">扫描结果：{{ tickSummary }}</p>
    <p v-if="errorMsg" class="error-banner" role="alert">{{ errorMsg }}</p>
    <p v-if="noticeMsg" class="ok-text" aria-live="polite">{{ noticeMsg }}</p>

    <div v-if="formOpen" class="plan-form surface-card" data-testid="reminder-form">
      <h3 class="sub-heading">{{ editingId ? '编辑计划' : '新建提醒计划' }}</h3>
      <div class="form-grid-3">
        <label class="field-label"><span>计划名称</span><input v-model="form.name" type="text" class="form-input" data-testid="reminder-name" /></label>
        <label class="field-label"><span>调度类型</span>
          <select v-model="form.kind" class="form-select" data-testid="reminder-kind">
            <option value="daily">每天</option>
            <option value="weekdays">工作日</option>
            <option value="custom">自选星期</option>
          </select>
        </label>
        <label class="field-label"><span>触发时间</span><input v-model="form.time" type="time" class="form-input" data-testid="reminder-time" /></label>
        <label class="field-label"><span>时区</span><input v-model="form.timezone" type="text" class="form-input" data-testid="reminder-timezone" /></label>
        <label class="field-label"><span>收件方式</span>
          <select v-model="form.scopeMode" class="form-select" data-testid="reminder-scope-mode">
            <option value="explicit">指定邮箱</option>
            <option value="stakeholders">干系人</option>
          </select>
        </label>
        <label v-if="form.scopeMode === 'explicit'" class="field-label"><span>收件人（逗号分隔）</span><input v-model="form.recipients" type="text" class="form-input" data-testid="reminder-recipients" /></label>
      </div>

      <div v-if="form.kind === 'custom'" class="weekday-box" data-testid="reminder-days">
        <label v-for="d in WEEKDAY_OPTIONS" :key="d.value" class="check-row">
          <input v-model="form.days" type="checkbox" :value="d.value" :data-testid="'reminder-day-' + d.value" />{{ d.label }}
        </label>
      </div>

      <div v-if="form.scopeMode === 'stakeholders'" class="stakeholder-box" data-testid="reminder-stakeholders">
        <label v-for="s in stakeholders" :key="s.id" class="check-row">
          <input v-model="form.stakeholderIds" type="checkbox" :value="s.id" :data-testid="'reminder-stakeholder-' + s.id" />
          {{ s.name }}<span class="muted">（{{ s.email || '无邮箱' }}）</span>
        </label>
      </div>

      <div class="tpl-fields">
        <label class="field-label"><span>邮件主题</span><input v-model="form.subject" type="text" class="form-input" data-testid="reminder-subject" /></label>
        <label class="field-label"><span>邮件正文</span><textarea ref="bodyInput" v-model="form.body" rows="5" class="form-textarea" data-testid="reminder-body" /></label>
        <div class="var-row">
          <UiButton v-for="v in REMINDER_VARIABLES" :key="v.key" size="sm" variant="secondary" :data-testid="'reminder-var-' + v.key" @click="insertBodyVariable(v.token)">插入 {{ v.label }} {{ v.token }}</UiButton>
        </div>
      </div>

      <div class="preview-bar">
        <label class="field-label preview-date-field"><span>预览日期</span><input v-model="previewDate" type="date" class="form-input" data-testid="reminder-preview-date" /></label>
        <UiButton size="sm" variant="secondary" :loading="previewLoading" data-testid="reminder-preview-btn" @click="runPreview">预览（不发信）</UiButton>
        <UiButton size="sm" variant="secondary" :loading="saving || previewLoading" :disabled="!form.name.trim()" data-testid="reminder-preview-enable-btn" @click="onPreviewAndEnable">预览并启用</UiButton>
      </div>

      <label class="check-row"><input v-model="form.enabled" type="checkbox" />启用计划</label>
      <div class="form-actions">
        <UiButton size="sm" variant="secondary" @click="formOpen = false">取消</UiButton>
        <UiButton size="sm" variant="primary" :loading="saving" :disabled="!form.name.trim()" data-testid="reminder-save-btn" @click="onSavePlan">保存</UiButton>
      </div>
    </div>

    <section v-if="previewData" class="preview-card surface-card" data-testid="reminder-preview-panel" aria-label="计划预览结果">
      <div class="preview-head">
        <strong>预览结果（未发送邮件）</strong>
        <span>{{ previewData.date }} · {{ previewData.schedule_matched ? '命中星期' : '不命中星期' }} · 共 {{ previewData.count }} 条</span>
      </div>
      <p class="preview-line">收件人：{{ previewData.recipients.join('、') || '未解析到收件人' }}</p>
      <p class="preview-line"><strong>主题：</strong>{{ previewData.subject }}</p>
      <pre class="preview-body">{{ previewData.body }}</pre>
    </section>

    <UiEmptyState v-if="!plans.length" title="暂无提醒计划" action-label="新建计划" @action="openCreate" />
    <div v-else class="plan-list">
      <article v-for="plan in plans" :key="plan.id" class="plan-card surface-card" :data-plan-id="plan.id" data-testid="reminder-plan-card">
        <div class="plan-card-head">
          <strong>{{ plan.name }}</strong>
          <UiBadge :variant="plan.enabled ? 'ok' : 'neutral'">{{ plan.enabled ? '已启用' : '已停用' }}</UiBadge>
          <span class="plan-sched tabular">{{ plan.schedule.kind }} {{ plan.schedule.time }} ({{ plan.schedule.timezone }})</span>
        </div>
        <div v-if="!plan.authorized || plan.pause_reason" class="paused-box" data-testid="reminder-paused">
          <UiBadge variant="warn">投递授权已暂停</UiBadge>
          <span class="pause-reason">{{ plan.pause_reason }}</span>
          <UiButton size="sm" variant="secondary" :data-testid="'reminder-reauthorize-' + plan.id" @click="onReauthorize(plan)">重新授权</UiButton>
        </div>
        <p class="plan-recips">收件人：{{ ((plan.scope?.emails || plan.scope?.recipients || []) as string[]).join('、') || '按干系人筛选' }}</p>
        <p class="plan-recips">{{ plan.template?.subject }}</p>
        <div class="plan-card-actions">
          <UiButton size="sm" variant="secondary" :data-testid="'reminder-preview-card-' + plan.id" @click="onCardPreview(plan)">预览</UiButton>
          <UiButton size="sm" variant="secondary" :data-testid="'reminder-run-now-' + plan.id" @click="askRunNow(plan)">立即运行一次</UiButton>
          <UiButton size="sm" variant="secondary" @click="openEdit(plan)">编辑</UiButton>
          <UiButton size="sm" variant="ghost" @click="askDelete(plan)">删除</UiButton>
        </div>
      </article>
    </div>

    <DeliveryLogPanel ref="deliveryPanel" />

    <UiDialog v-model:open="deleteOpen" title="确认删除提醒计划" variant="alert">
      <p class="dialog-fact">删除后不可恢复：{{ deleteTarget?.name }}</p>
      <template #footer>
        <UiButton size="sm" variant="secondary" @click="deleteOpen = false">取消</UiButton>
        <UiButton size="sm" variant="danger" :loading="deleting" @click="onConfirmDelete">确认删除</UiButton>
      </template>
    </UiDialog>

    <UiDialog v-model:open="runOpen" title="立即运行一次提醒计划" variant="alert">
      <p class="dialog-fact">确认立即执行「{{ runTarget?.name }}」一次？</p>
      <template #footer>
        <UiButton size="sm" variant="secondary" :disabled="running" @click="runOpen = false">取消</UiButton>
        <UiButton size="sm" variant="primary" :loading="running" data-testid="reminder-run-confirm" @click="confirmRunNow">确认立即运行</UiButton>
      </template>
    </UiDialog>
  </section>
</template>

<style scoped>
.tab-panel { display: flex; flex-direction: column; gap: var(--space-4); }
.panel-head-row { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: var(--space-3); }
.panel-title { margin: 0; font-size: var(--fs-lg); color: var(--ink); }
.sub-heading { margin: 0; font-size: var(--fs-md); color: var(--ink); }
.head-actions, .form-actions, .plan-card-actions, .preview-bar, .preview-head, .preview-inline-bar { display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-2); }
.plan-form, .plan-card, .preview-card { padding: var(--space-4); display: flex; flex-direction: column; gap: var(--space-3); }
.form-grid-3 { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: var(--space-3); }
.field-label { display: flex; flex-direction: column; align-items: stretch; gap: 6px; font-size: 13px; color: var(--secondary); }
.form-input, .form-select, .form-textarea { width: 100%; box-sizing: border-box; padding: 0 11px; border: 1px solid var(--line-strong); border-radius: var(--radius-sm); background: var(--surface); color: var(--text); font-size: 14px; }
.form-input, .form-select { height: 38px; }
.form-textarea { padding: 8px 11px; line-height: 1.6; font-family: inherit; resize: vertical; }
.preview-date-field { width: 160px; }
.inline-label { display: inline-flex; align-items: center; gap: 8px; font-size: var(--fs-xs); color: var(--secondary); }
.inline-label .form-input { width: auto; height: 32px; }
.preview-inline-bar { color: var(--muted); font-size: var(--fs-xs); }
.weekday-box, .stakeholder-box { display: flex; flex-wrap: wrap; gap: var(--space-3); padding: var(--space-3); background: var(--surface-soft, #f5f7f8); border-radius: var(--radius-xs); }
.stakeholder-box { flex-direction: column; gap: 6px; max-height: 200px; overflow-y: auto; }
.check-row { display: inline-flex; align-items: center; gap: 8px; font-size: var(--fs-sm); color: var(--text); }
.tpl-fields { display: flex; flex-direction: column; gap: var(--space-3); }
.var-row { display: flex; flex-wrap: wrap; gap: var(--space-2); }
.preview-card { border-color: var(--primary); }
.preview-head { justify-content: space-between; font-size: var(--fs-sm); color: var(--ink); }
.preview-line { margin: 0; font-size: var(--fs-sm); color: var(--text); }
.preview-body { margin: 0; padding: var(--space-3); background: var(--surface-subtle); border-radius: 6px; white-space: pre-wrap; font-family: inherit; font-size: var(--fs-sm); }
.muted { color: var(--muted); font-size: var(--fs-xs); }
.plan-list { display: grid; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); gap: var(--space-3); }
.plan-card-head { display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-2); color: var(--ink); }
.plan-sched { font-size: var(--fs-xs); color: var(--secondary); }
.paused-box { display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-2); padding: var(--space-2); background: var(--warn-soft); border-radius: var(--radius-xs); }
.pause-reason { font-size: var(--fs-xs); color: var(--warn); }
.plan-recips { margin: 0; font-size: var(--fs-xs); color: var(--secondary); }
.plan-card-actions { justify-content: flex-end; }
.error-banner { margin: 0; padding: var(--space-3); border: 1px solid var(--danger); border-radius: var(--radius-sm); background: var(--danger-soft); color: var(--danger); font-size: var(--fs-sm); }
.tick-summary, .ok-text { margin: 0; font-size: var(--fs-xs); color: var(--ok); font-weight: 600; }
.dialog-fact { margin: 0; font-size: var(--fs-sm); color: var(--text); }
</style>
