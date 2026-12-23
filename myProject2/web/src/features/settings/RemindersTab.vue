<script setup lang="ts">
import { onMounted, ref } from 'vue';
import { ApiError } from '../../api/client';
import { freshWorkspaceRevision } from '../../api/ai';
import {
  createReminderPlan,
  deleteReminderPlan,
  listReminderDeliveries,
  listReminderPlans,
  reauthorizeReminderPlan,
  tickReminders,
  updateReminderPlan,
} from '../../api/settings';
import type { ReminderDelivery, ReminderPlan } from '../../api/settings';
import { UiBadge, UiButton, UiDialog, UiEmptyState } from '../../components/ui';

const plans = ref<ReminderPlan[]>([]);
const deliveries = ref<ReminderDelivery[]>([]);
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
const form = ref({
  name: '',
  enabled: true,
  kind: 'daily',
  time: '09:00',
  timezone: 'Asia/Shanghai',
  recipients: '',
});

async function refresh() {
  loading.value = true;
  errorMsg.value = '';
  try {
    const [p, d] = await Promise.all([listReminderPlans(), listReminderDeliveries()]);
    plans.value = p.data.items ?? [];
    deliveries.value = d.data.items ?? [];
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '提醒计划加载失败';
  } finally {
    loading.value = false;
  }
}

function openCreate() {
  editingId.value = null;
  form.value = { name: '', enabled: true, kind: 'daily', time: '09:00', timezone: 'Asia/Shanghai', recipients: '' };
  formOpen.value = true;
}

function openEdit(plan: ReminderPlan) {
  editingId.value = plan.id;
  form.value = {
    name: plan.name,
    enabled: Boolean(plan.enabled),
    kind: plan.schedule?.kind || 'daily',
    time: plan.schedule?.time || '09:00',
    timezone: plan.schedule?.timezone || 'Asia/Shanghai',
    recipients: (plan.scope?.recipients ?? []).join(', '),
  };
  formOpen.value = true;
}

function recipientsList(): string[] {
  return form.value.recipients.split(/[,，\s]+/).map((s) => s.trim()).filter(Boolean);
}

async function onSavePlan() {
  if (!form.value.name.trim() || saving.value) return;
  saving.value = true;
  errorMsg.value = '';
  try {
    const body = {
      name: form.value.name.trim(),
      enabled: form.value.enabled,
      schedule: { kind: form.value.kind, time: form.value.time, timezone: form.value.timezone || 'Asia/Shanghai' },
      scope: { recipients: recipientsList() },
    };
    if (editingId.value) {
      const rev = await freshWorkspaceRevision();
      await updateReminderPlan(editingId.value, body, rev);
    } else {
      await createReminderPlan(body);
    }
    formOpen.value = false;
    noticeMsg.value = '提醒计划已保存';
    await refresh();
  } catch (err) {
    errorMsg.value = err instanceof ApiError ? err.message : '提醒计划保存失败';
  } finally {
    saving.value = false;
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
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '扫描失败';
  } finally {
    ticking.value = false;
  }
}

onMounted(() => { void refresh(); });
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
          </select>
        </label>
        <label class="field-label"><span>触发时间</span><input v-model="form.time" type="time" class="form-input" data-testid="reminder-time" /></label>
        <label class="field-label"><span>时区</span><input v-model="form.timezone" type="text" class="form-input" data-testid="reminder-timezone" /></label>
        <label class="field-label span-2"><span>收件人（逗号分隔）</span><input v-model="form.recipients" type="text" class="form-input" data-testid="reminder-recipients" /></label>
      </div>
      <label class="check-row"><input v-model="form.enabled" type="checkbox" />启用计划</label>
      <div class="form-actions">
        <UiButton size="sm" variant="secondary" @click="formOpen = false">取消</UiButton>
        <UiButton size="sm" variant="primary" :loading="saving" :disabled="!form.name.trim()" data-testid="reminder-save-btn" @click="onSavePlan">保存</UiButton>
      </div>
    </div>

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
          <UiButton size="sm" variant="secondary" @click="onReauthorize(plan)">重新授权</UiButton>
        </div>
        <p class="plan-recips">收件人：{{ (plan.scope?.recipients ?? []).join('、') || '未设置' }}</p>
        <div class="plan-card-actions">
          <UiButton size="sm" variant="secondary" @click="openEdit(plan)">编辑</UiButton>
          <UiButton size="sm" variant="ghost" @click="askDelete(plan)">删除</UiButton>
        </div>
      </article>
    </div>

    <section class="deliveries-card surface-card" aria-label="最近投递记录">
      <h3 class="sub-heading">最近投递记录</h3>
      <UiEmptyState v-if="!deliveries.length" title="暂无投递记录" compact>
        <template #actions><span class="empty-meta">—</span></template>
      </UiEmptyState>
      <table v-else class="data-table">
        <thead><tr><th scope="col">ID</th><th scope="col">计划</th><th scope="col">状态</th><th scope="col">时间</th></tr></thead>
        <tbody>
          <tr v-for="d in deliveries" :key="String(d.id)">
            <td class="tabular">{{ d.id }}</td>
            <td class="tabular">{{ d.plan_id || '—' }}</td>
            <td>{{ d.status || '—' }}</td>
            <td class="tabular">{{ d.created_at || d.sent_at || '—' }}</td>
          </tr>
        </tbody>
      </table>
    </section>

    <UiDialog v-model:open="deleteOpen" title="确认删除提醒计划" width="400px">
      <p class="dialog-fact">删除后不可恢复：{{ deleteTarget?.name }}</p>
      <template #footer>
        <UiButton size="sm" variant="secondary" @click="deleteOpen = false">取消</UiButton>
        <UiButton size="sm" variant="danger" :loading="deleting" @click="onConfirmDelete">确认删除</UiButton>
      </template>
    </UiDialog>
  </section>
</template>

<style scoped>
.tab-panel { display: flex; flex-direction: column; gap: var(--space-4); }
.panel-head-row { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: var(--space-3); }
.panel-title { margin: 0; font-size: var(--fs-lg); color: var(--ink); }
.sub-heading { margin: 0; font-size: var(--fs-md); color: var(--ink); }
.head-actions, .form-actions, .plan-card-actions { display: flex; align-items: center; gap: var(--space-2); }
.plan-form, .plan-card, .deliveries-card { padding: var(--space-4); display: flex; flex-direction: column; gap: var(--space-3); }
.form-grid-3 { display: grid; grid-template-columns: 1fr 1fr 1fr; gap: var(--space-3); }
.span-2 { grid-column: span 2; }
.field-label { display: flex; flex-direction: column; align-items: stretch; gap: 6px; font-size: 13px; color: var(--secondary); }
.form-input, .form-select { width: 100%; box-sizing: border-box; height: 38px; padding: 0 11px; border: 1px solid var(--line-strong); border-radius: 8px; background: #fff; color: var(--text); font-size: 14px; }
.check-row { display: inline-flex; align-items: center; gap: 8px; font-size: var(--fs-sm); color: var(--text); }
.form-actions { justify-content: flex-start; }
.plan-list { display: grid; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); gap: var(--space-3); }
.plan-card-head { display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-2); color: var(--ink); }
.plan-sched { font-size: var(--fs-xs); color: var(--secondary); }
.paused-box { display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-2); padding: var(--space-2); background: var(--warn-soft); border-radius: var(--radius-xs); }
.pause-reason { font-size: var(--fs-xs); color: var(--warn); }
.plan-recips { margin: 0; font-size: var(--fs-xs); color: var(--secondary); }
.plan-card-actions { justify-content: flex-end; }
.error-banner { margin: 0; padding: var(--space-3); border: 1px solid var(--danger); border-radius: var(--radius-sm); background: var(--danger-soft); color: var(--danger); font-size: var(--fs-sm); }
.tick-summary, .ok-text { margin: 0; font-size: var(--fs-xs); color: var(--ok); font-weight: 600; }
.data-table { width: 100%; border-collapse: collapse; font-size: var(--fs-xs); color: var(--text); }
.data-table th, .data-table td { text-align: left; padding: var(--space-2); border-bottom: 1px solid var(--line); }
.data-table th { color: var(--secondary); }
.empty-meta { font-size: var(--fs-xs); color: var(--muted); }
.dialog-fact { margin: 0; font-size: var(--fs-sm); color: var(--text); }
</style>
