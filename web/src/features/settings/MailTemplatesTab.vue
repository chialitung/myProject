<script setup lang="ts">
import { onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import { apiClient } from '../../api/client';
import { UiBadge, UiButton, UiDialog, UiEmptyState } from '../../components/ui';
import {
  buildSchedulePayload,
  insertTokenAtCursor,
  REMINDER_VARIABLES,
  WEEKDAY_OPTIONS,
} from './reminderFormLogic';
import type { ReminderTemplateItem } from './reminderFormLogic';

interface TemplateForm {
  id: string | null;
  name: string;
  kind: string;
  days: number[];
  time: string;
  timezone: string;
  subject: string;
  body: string;
  schedule: Record<string, unknown>;
  scope: Record<string, unknown>;
}

const router = useRouter();
const items = ref<ReminderTemplateItem[]>([]);
const loading = ref(true);
const saving = ref(false);
const errorMsg = ref('');
const noticeMsg = ref('');

const formOpen = ref(false);
const form = ref<TemplateForm>(emptyForm());
const bodyInput = ref<HTMLTextAreaElement | null>(null);
const deleteTarget = ref<ReminderTemplateItem | null>(null);
const deleteOpen = ref(false);
const deleting = ref(false);

function emptyForm(): TemplateForm {
  return {
    id: null,
    name: '',
    kind: 'weekdays',
    days: [1, 2, 3, 4, 5],
    time: '09:00',
    timezone: 'Asia/Shanghai',
    subject: '【{{project}}】提醒 {{date}}',
    body: '{{project}} {{date}} 共有 {{count}} 项：\n{{items}}',
    schedule: {},
    scope: { mode: 'explicit', emails: [] },
  };
}

async function load() {
  loading.value = true;
  errorMsg.value = '';
  try {
    const res = await apiClient.get<{ items: ReminderTemplateItem[]; revision: number }>('/settings/reminder-templates');
    items.value = res.data.items || [];
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '模板列表加载失败';
  } finally {
    loading.value = false;
  }
}

function openCreate() {
  form.value = emptyForm();
  formOpen.value = true;
  noticeMsg.value = '';
}

function openEdit(item: ReminderTemplateItem) {
  form.value = {
    id: item.id,
    name: item.name,
    kind: item.schedule?.kind || 'daily',
    days: Array.isArray(item.schedule?.days) && item.schedule.days.length ? [...item.schedule.days] : [1, 2, 3, 4, 5],
    time: item.schedule?.time || '09:00',
    timezone: item.schedule?.timezone || 'Asia/Shanghai',
    subject: String(item.template?.subject || ''),
    body: String(item.template?.body || ''),
    schedule: { ...(item.schedule as unknown as Record<string, unknown>) },
    scope: { ...(item.scope || {}) },
  };
  formOpen.value = true;
  noticeMsg.value = '';
}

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

async function onSave() {
  if (!form.value.name.trim() || saving.value) return;
  saving.value = true;
  errorMsg.value = '';
  noticeMsg.value = '';
  try {
    const schedule = {
      ...buildSchedulePayload({ kind: form.value.kind, time: form.value.time, timezone: form.value.timezone, days: form.value.days }),
    };
    const body = {
      name: form.value.name.trim(),
      schedule,
      scope: form.value.scope,
      template: { subject: form.value.subject, body: form.value.body },
    };
    if (form.value.id) {
      await apiClient.put(`/settings/reminder-templates/${encodeURIComponent(form.value.id)}`, body, { skipIfMatch: true });
      noticeMsg.value = '自定义模板已更新';
    } else {
      await apiClient.post('/settings/reminder-templates', body);
      noticeMsg.value = '自定义模板已创建';
    }
    formOpen.value = false;
    await load();
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '模板保存失败';
  } finally {
    saving.value = false;
  }
}

async function clonePreset(item: ReminderTemplateItem) {
  errorMsg.value = '';
  try {
    await apiClient.put(`/settings/reminder-templates/${encodeURIComponent(item.id)}`, { clone: true }, { skipIfMatch: true });
    noticeMsg.value = `已另存自定义模板副本：${item.name}`;
    await load();
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '复制模板失败';
  }
}

function askDelete(item: ReminderTemplateItem) {
  deleteTarget.value = item;
  deleteOpen.value = true;
}

async function confirmDelete() {
  if (!deleteTarget.value || deleting.value) return;
  deleting.value = true;
  errorMsg.value = '';
  try {
    await apiClient.post(`/settings/reminder-templates/${encodeURIComponent(deleteTarget.value.id)}/delete`, {});
    deleteOpen.value = false;
    noticeMsg.value = '自定义模板已删除';
    await load();
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '删除模板失败';
  } finally {
    deleting.value = false;
  }
}

function useTemplate(item: ReminderTemplateItem) {
  void router.push({ path: '/settings', query: { tab: 'reminders', template: item.id } });
}

function scheduleLabel(item: ReminderTemplateItem): string {
  const s = item.schedule;
  const kind = s.kind === 'custom'
    ? `每周${(s.days || []).map((d) => WEEKDAY_OPTIONS.find((w) => w.value === d)?.label || d).join('、')}`
    : s.kind === 'weekdays' ? '工作日' : '每天';
  return `${kind} ${s.time}（${s.timezone}）`;
}

onMounted(() => { void load(); });
</script>

<template>
  <section class="tab-panel" aria-label="邮件模板库">
    <div class="head-row">
      <h2 class="panel-title">邮件模板</h2>
      <UiButton size="sm" variant="primary" data-testid="tpl-new" @click="openCreate">新建模板</UiButton>
    </div>

    <p v-if="errorMsg" class="error-banner" role="alert">{{ errorMsg }}</p>
    <p v-if="noticeMsg" class="ok-text" aria-live="polite">{{ noticeMsg }}</p>

    <div v-if="formOpen" class="tpl-form surface-card" data-testid="tpl-form">
      <h3 class="sub-heading">{{ form.id ? '编辑自定义模板' : '新建自定义模板' }}</h3>
      <div class="form-grid">
        <label class="field-label"><span>模板名称</span><input v-model="form.name" type="text" class="form-input" data-testid="tpl-name" /></label>
        <label class="field-label"><span>排期类型</span>
          <select v-model="form.kind" class="form-select" data-testid="tpl-kind">
            <option value="daily">每天</option>
            <option value="weekdays">工作日</option>
            <option value="custom">自选星期</option>
          </select>
        </label>
        <label class="field-label"><span>时间</span><input v-model="form.time" type="time" class="form-input" data-testid="tpl-time" /></label>
        <label class="field-label"><span>时区</span><input v-model="form.timezone" type="text" class="form-input" /></label>
      </div>
      <div v-if="form.kind === 'custom'" class="weekday-box">
        <label v-for="d in WEEKDAY_OPTIONS" :key="d.value" class="check-row">
          <input v-model="form.days" type="checkbox" :value="d.value" />{{ d.label }}
        </label>
      </div>
      <label class="field-label"><span>邮件主题</span><input v-model="form.subject" type="text" class="form-input" data-testid="tpl-subject" /></label>
      <label class="field-label"><span>邮件正文</span><textarea ref="bodyInput" v-model="form.body" rows="6" class="form-textarea" data-testid="tpl-body" /></label>
      <div class="var-row">
        <UiButton v-for="v in REMINDER_VARIABLES" :key="v.key" size="sm" variant="secondary" :data-testid="'tpl-var-' + v.key" @click="insertBodyVariable(v.token)">插入 {{ v.label }} {{ v.token }}</UiButton>
      </div>
      <div class="actions-row">
        <UiButton size="sm" variant="secondary" :disabled="saving" @click="formOpen = false">取消</UiButton>
        <UiButton size="sm" variant="primary" :loading="saving" :disabled="!form.name.trim()" data-testid="tpl-save" @click="onSave">保存模板</UiButton>
      </div>
    </div>

    <UiEmptyState v-if="!items.length && !loading" title="暂无模板" compact />
    <div v-else class="tpl-list" data-testid="tpl-list">
      <article v-for="item in items" :key="item.id" class="tpl-card surface-card" data-testid="tpl-item">
        <div class="tpl-card-head">
          <strong>{{ item.name }}</strong>
          <UiBadge :variant="item.is_preset ? 'neutral' : 'ok'">{{ item.is_preset ? '预设' : '自定义' }}</UiBadge>
        </div>
        <p class="meta-line">{{ scheduleLabel(item) }}</p>
        <p class="meta-line">主题：{{ item.template?.subject }}</p>
        <pre class="body-preview">{{ item.template?.body }}</pre>
        <div class="actions-row card-actions">
          <UiButton size="sm" variant="primary" :data-testid="'tpl-use-' + item.id" @click="useTemplate(item)">用此模板建计划</UiButton>
          <UiButton v-if="!item.is_preset" size="sm" variant="secondary" :data-testid="'tpl-edit-' + item.id" @click="openEdit(item)">编辑</UiButton>
          <UiButton v-else size="sm" variant="secondary" :data-testid="'tpl-clone-' + item.id" @click="clonePreset(item)">另存为自定义</UiButton>
          <UiButton v-if="!item.is_preset" size="sm" variant="ghost" :data-testid="'tpl-delete-' + item.id" @click="askDelete(item)">删除</UiButton>
        </div>
      </article>
    </div>

    <UiDialog v-model:open="deleteOpen" title="确认删除模板" variant="alert">
      <p class="dialog-text">确认删除自定义模板「{{ deleteTarget?.name }}」？</p>
      <template #footer>
        <UiButton size="sm" variant="secondary" :disabled="deleting" @click="deleteOpen = false">取消</UiButton>
        <UiButton size="sm" variant="danger" :loading="deleting" data-testid="tpl-delete" @click="confirmDelete">确认删除</UiButton>
      </template>
    </UiDialog>
  </section>
</template>

<style scoped>
.tab-panel { display: flex; flex-direction: column; gap: var(--space-4); }
.head-row, .actions-row, .tpl-card-head, .var-row { display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-2); }
.head-row { justify-content: space-between; }
.panel-title { margin: 0; font-size: var(--fs-lg); color: var(--ink); }
.sub-heading { margin: 0; font-size: var(--fs-md); color: var(--ink); }
.tpl-form, .tpl-card { padding: var(--space-4); display: flex; flex-direction: column; gap: var(--space-3); }
.form-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: var(--space-3); }
.field-label { display: flex; flex-direction: column; gap: 6px; font-size: 13px; color: var(--secondary); }
.form-input, .form-select, .form-textarea { width: 100%; box-sizing: border-box; padding: 0 11px; border: 1px solid var(--line-strong); border-radius: var(--radius-sm); background: var(--surface); color: var(--text); font-size: 14px; }
.form-input, .form-select { height: 38px; }
.form-textarea { padding: 8px 11px; line-height: 1.6; font-family: inherit; resize: vertical; }
.weekday-box { display: flex; flex-wrap: wrap; gap: var(--space-3); }
.check-row { display: inline-flex; align-items: center; gap: 6px; font-size: var(--fs-sm); color: var(--text); }
.tpl-list { display: grid; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); gap: var(--space-3); }
.tpl-card-head { justify-content: space-between; color: var(--ink); }
.meta-line { margin: 0; font-size: var(--fs-xs); color: var(--secondary); }
.body-preview { margin: 0; padding: var(--space-2); background: var(--surface-subtle); border-radius: 6px; white-space: pre-wrap; font-family: inherit; font-size: var(--fs-xs); color: var(--text); max-height: 140px; overflow: auto; }
.card-actions { justify-content: flex-end; }
.error-banner { margin: 0; padding: var(--space-3); border: 1px solid var(--danger); border-radius: var(--radius-sm); background: var(--danger-soft); color: var(--danger); font-size: var(--fs-sm); }
.ok-text { margin: 0; font-size: var(--fs-xs); color: var(--ok); font-weight: 600; }
.dialog-text { margin: 0; font-size: var(--fs-sm); color: var(--text); }
</style>
