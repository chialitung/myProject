<script setup lang="ts">
import { onMounted, ref } from 'vue';
import { ApiError } from '../../api/client';
import { freshWorkspaceRevision } from '../../api/ai';
import { getSmtpSettings, putSmtpSettings } from '../../api/settings';
import type { SmtpSettings } from '../../api/settings';
import { UiButton } from '../../components/ui';

const form = ref({
  host: '',
  port: 465,
  security: 'ssl',
  user: '',
  from_addr: '',
  password: '',
  recipients: [] as string[],
});
const hasPassword = ref(false);
const loading = ref(true);
const saving = ref(false);
const errorMsg = ref('');
const warningText = ref('');
const pausedCount = ref(0);
const pausedIds = ref<string[]>([]);

async function load() {
  loading.value = true;
  errorMsg.value = '';
  try {
    const res = await getSmtpSettings();
    const d: SmtpSettings = res.data;
    form.value = {
      host: d.host,
      port: d.port,
      security: d.security,
      user: d.user,
      from_addr: d.from_addr,
      password: '',
      recipients: [...(d.authorized_recipients ?? [])],
    };
    hasPassword.value = d.has_password;
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : 'SMTP 设置加载失败';
  } finally {
    loading.value = false;
  }
}

function addRecipient() {
  form.value.recipients.push('');
}

function removeRecipient(idx: number) {
  form.value.recipients.splice(idx, 1);
}

async function onSave() {
  if (saving.value) return;
  saving.value = true;
  errorMsg.value = '';
  warningText.value = '';
  try {
    const body: Record<string, unknown> = {
      host: form.value.host.trim(),
      port: Number(form.value.port),
      security: form.value.security,
      user: form.value.user.trim(),
      from_addr: form.value.from_addr.trim(),
      authorized_recipients: form.value.recipients.map((s) => s.trim()).filter(Boolean),
    };
    if (form.value.password) body.password = form.value.password;
    const rev = await freshWorkspaceRevision();
    const res = await putSmtpSettings(body, rev);
    form.value.password = '';
    hasPassword.value = res.data.has_password;
    if (res.data.warning) {
      warningText.value = res.data.warning;
      pausedCount.value = res.data.paused_count ?? (res.data.paused_plans?.length ?? 0);
      pausedIds.value = res.data.paused_plans ?? [];
    } else {
      warningText.value = '';
    }
  } catch (err) {
    errorMsg.value = err instanceof ApiError ? err.message : 'SMTP 保存失败';
  } finally {
    saving.value = false;
  }
}

onMounted(() => { void load(); });
</script>

<template>
  <section class="tab-panel" aria-label="SMTP 邮件设置">
    <h2 class="panel-title">SMTP 与投递授权</h2>

    <div v-if="warningText" class="smtp-warning" role="alert" data-testid="smtp-warning">
      <strong>投递授权已暂停</strong>
      <p>{{ warningText }}</p>
      <p>暂停计划数：{{ pausedCount }}<span v-if="pausedIds.length">（{{ pausedIds.join('、') }}）</span></p>
    </div>

    <p v-if="errorMsg" class="error-banner" role="alert">{{ errorMsg }}</p>
    <p class="smtp-fact">修改 SMTP 配置将暂停既有提醒投递授权，需在提醒计划中重新授权。</p>

    <form v-if="!loading" class="smtp-form surface-card" @submit.prevent="onSave">
      <div class="form-grid-2">
        <label class="field-label"><span>SMTP 主机</span>
          <input v-model="form.host" type="text" class="form-input" placeholder="smtp.example.com" data-testid="smtp-host" />
        </label>
        <label class="field-label"><span>端口</span>
          <input v-model="form.port" type="number" min="1" max="65535" class="form-input" data-testid="smtp-port" />
        </label>
        <label class="field-label"><span>加密方式</span>
          <select v-model="form.security" class="form-select" data-testid="smtp-security">
            <option value="ssl">SSL</option>
            <option value="starttls">STARTTLS</option>
            <option value="none">无加密</option>
          </select>
        </label>
        <label class="field-label"><span>登录账号</span>
          <input v-model="form.user" type="text" class="form-input" data-testid="smtp-user" />
        </label>
        <label class="field-label"><span>发件地址</span>
          <input v-model="form.from_addr" type="email" class="form-input" data-testid="smtp-from-addr" />
        </label>
        <label class="field-label"><span>SMTP 密码</span>
          <input v-model="form.password" type="password" autocomplete="new-password" class="form-input" :placeholder="hasPassword ? '已配置，输入以更换' : '未配置'" data-testid="smtp-password" />
        </label>
      </div>

      <div class="recipients-block">
        <div class="recipients-head">
          <strong>授权收件人名单</strong>
          <UiButton type="button" size="sm" variant="secondary" data-testid="smtp-add-recipient" @click="addRecipient">添加邮箱</UiButton>
        </div>
        <div v-for="(r, idx) in form.recipients" :key="idx" class="recipient-row">
          <input v-model="form.recipients[idx]" type="email" class="form-input" :aria-label="`授权收件人 ${idx + 1}`" placeholder="name@example.com" data-testid="smtp-recipient-input" />
          <UiButton type="button" size="sm" variant="ghost" @click="removeRecipient(idx)">删除</UiButton>
        </div>
      </div>

      <div class="form-actions">
        <UiButton type="submit" variant="primary" size="sm" :loading="saving" :disabled="loading" data-testid="smtp-save-btn">保存</UiButton>
      </div>
    </form>
  </section>
</template>

<style scoped>
.tab-panel { display: flex; flex-direction: column; gap: var(--space-3); max-width: 860px; }
.panel-title { margin: 0; font-size: var(--fs-lg); color: var(--ink); }
.smtp-warning { padding: var(--space-4); border: 2px solid var(--warn); border-radius: var(--radius-sm); background: var(--warn-soft); color: var(--warn); display: flex; flex-direction: column; gap: var(--space-1); }
.smtp-warning p { margin: 0; font-size: var(--fs-sm); }
.smtp-fact { margin: 0; font-size: var(--fs-xs); color: var(--secondary); }
.error-banner { margin: 0; padding: var(--space-3); border: 1px solid var(--danger); border-radius: var(--radius-sm); background: var(--danger-soft); color: var(--danger); font-size: var(--fs-sm); }
.smtp-form { padding: 20px; display: flex; flex-direction: column; gap: 16px; }
.form-grid-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 14px 16px; align-items: start; }
.field-label { display: flex; flex-direction: column; align-items: stretch; gap: 6px; font-size: 13px; color: var(--secondary); }
.form-input, .form-select { width: 100%; box-sizing: border-box; height: 38px; padding: 0 11px; border: 1px solid var(--line-strong); border-radius: var(--radius-sm); background: var(--surface); color: var(--text); font-size: 14px; }
.form-input:focus-visible, .form-select:focus-visible { border-color: var(--primary); outline: 2px solid var(--focus-ring); outline-offset: 1px; }
.recipients-block { display: flex; flex-direction: column; gap: 10px; }
.recipients-head { display: flex; align-items: center; justify-content: space-between; font-size: var(--fs-sm); color: var(--ink); }
.recipient-row { display: flex; align-items: center; gap: 8px; max-width: 640px; }
.recipient-row .form-input { flex: 1; min-width: 0; }
.form-actions { display: flex; align-items: center; justify-content: flex-start; gap: 8px; }
</style>
