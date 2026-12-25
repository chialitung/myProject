<script setup lang="ts">
import { onMounted, ref } from 'vue';
import { apiClient } from '../../api/client';
import { UiButton } from '../../components/ui';
import { parseAddressList } from './reminderFormLogic';

interface WeeklyMailView {
  recipients: string[];
  cc: string[];
  enabled: boolean;
  revision: number;
  effective_recipients: string[];
  smtp_changed: boolean;
  smtp_authorized_recipients?: string[];
}

const toText = ref('');
const ccText = ref('');
const enabled = ref(true);
const smtpChanged = ref(false);
const smtpRecipients = ref<string[]>([]);
const effectiveRecipients = ref<string[]>([]);
const loading = ref(true);
const saving = ref(false);
const statusText = ref('');
const errorMsg = ref('');

function applyView(data: WeeklyMailView) {
  toText.value = (data.recipients || []).join(', ');
  ccText.value = (data.cc || []).join(', ');
  enabled.value = Boolean(data.enabled);
  smtpChanged.value = Boolean(data.smtp_changed);
  effectiveRecipients.value = data.effective_recipients || [];
  if (data.smtp_authorized_recipients) smtpRecipients.value = data.smtp_authorized_recipients;
}

async function load() {
  loading.value = true;
  errorMsg.value = '';
  try {
    const res = await apiClient.get<WeeklyMailView>('/settings/weekly-mail');
    applyView(res.data);
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '周报邮件配置加载失败';
  } finally {
    loading.value = false;
  }
}

async function onSave() {
  if (saving.value) return;
  saving.value = true;
  errorMsg.value = '';
  statusText.value = '';
  try {
    const res = await apiClient.put<WeeklyMailView>(
      '/settings/weekly-mail',
      {
        recipients: parseAddressList(toText.value),
        cc: parseAddressList(ccText.value),
        enabled: enabled.value,
      },
      { skipIfMatch: true },
    );
    applyView(res.data);
    statusText.value = '周报邮件配置已保存';
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '保存失败';
  } finally {
    saving.value = false;
  }
}

onMounted(() => { void load(); });
</script>

<template>
  <section class="tab-panel" aria-label="周报邮件设置">
    <h2 class="panel-title">周报邮件</h2>

    <div v-if="smtpChanged" class="smtp-changed" role="alert" data-testid="weekly-mail-smtp-changed">
      SMTP 配置已变更，请核对名单后保存确认
    </div>
    <p v-if="errorMsg" class="error-banner" role="alert">{{ errorMsg }}</p>

    <form class="mail-form surface-card" @submit.prevent="onSave">
      <div class="smtp-ref">
        <span class="ref-label">SMTP 当前授权名单</span>
        <span class="ref-value" data-testid="weekly-mail-smtp-recipients">{{ smtpRecipients.join('、') || '未配置授权名单' }}</span>
      </div>
      <div class="smtp-ref">
        <span class="ref-label">当前生效默认收件人</span>
        <span class="ref-value">{{ effectiveRecipients.join('、') || '未配置' }}</span>
      </div>

      <label class="field-label"><span>默认收件人（留空则使用 SMTP 授权名单）</span>
        <textarea v-model="toText" rows="3" class="form-textarea" placeholder="name@example.com" :disabled="loading" data-testid="weekly-mail-to" />
      </label>
      <label class="field-label"><span>默认抄送</span>
        <textarea v-model="ccText" rows="2" class="form-textarea" placeholder="cc@example.com" :disabled="loading" data-testid="weekly-mail-cc" />
      </label>
      <label class="check-row"><input v-model="enabled" type="checkbox" :disabled="loading" data-testid="weekly-mail-enabled" />启用周报邮件投递</label>

      <div class="foot-row">
        <UiButton type="submit" variant="primary" size="sm" :loading="saving" :disabled="loading" data-testid="weekly-mail-save">保存</UiButton>
        <p class="status-text" role="status" aria-live="polite" data-testid="weekly-mail-status">{{ statusText }}</p>
      </div>
    </form>
  </section>
</template>

<style scoped>
.tab-panel { display: flex; flex-direction: column; gap: var(--space-3); max-width: 860px; }
.panel-title { margin: 0; font-size: var(--fs-lg); color: var(--ink); }
.smtp-changed { padding: var(--space-3); border: 1px solid var(--warn); border-radius: var(--radius-sm); background: var(--warn-soft); color: var(--warn); font-size: var(--fs-sm); font-weight: 600; }
.mail-form { padding: 20px; display: flex; flex-direction: column; gap: 16px; }
.smtp-ref { display: flex; flex-wrap: wrap; gap: 8px; font-size: var(--fs-sm); }
.ref-label { color: var(--secondary); min-width: 150px; }
.ref-value { color: var(--text); font-weight: 500; }
.field-label { display: flex; flex-direction: column; gap: 6px; font-size: 13px; color: var(--secondary); }
.form-textarea { width: 100%; box-sizing: border-box; padding: 8px 11px; border: 1px solid var(--line-strong); border-radius: var(--radius-sm); background: var(--surface); color: var(--text); font-size: 14px; line-height: 1.5; font-family: inherit; resize: vertical; }
.check-row { display: inline-flex; align-items: center; gap: 8px; font-size: var(--fs-sm); color: var(--text); }
.foot-row { display: flex; align-items: center; gap: 12px; }
.status-text { margin: 0; font-size: var(--fs-sm); color: var(--ok); font-weight: 600; }
.error-banner { margin: 0; padding: var(--space-3); border: 1px solid var(--danger); border-radius: var(--radius-sm); background: var(--danger-soft); color: var(--danger); font-size: var(--fs-sm); }
</style>
