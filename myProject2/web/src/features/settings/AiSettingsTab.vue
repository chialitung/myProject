<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';
import { ApiError } from '../../api/client';
import { freshWorkspaceRevision, getAiSettings, saveAiSettings, testAiConnection } from '../../api/ai';
import type { AiSettings } from '../../api/ai';
import { getDiagnostics } from '../../api/settings';
import { UiBadge, UiButton, UiDialog } from '../../components/ui';

const settings = ref<AiSettings | null>(null);
const provider = ref('deepseek');
const model = ref('deepseek-flash');
const baseUrl = ref('https://api.deepseek.com');
const enabled = ref(true);
const apiKey = ref('');
const allowedHostsText = ref('');
const loading = ref(true);
const saving = ref(false);
const saveError = ref('');
const saveNotice = ref('');
const posixOk = ref(true);
const posixChecked = ref(false);

const testOpen = ref(false);
const testConfirmExternal = ref(false);
const testing = ref(false);
const testResult = ref('');
const testError = ref('');

const keySourceLabel = computed(() => {
  const ks = settings.value?.key_source ?? 'none';
  if (ks === 'config_file') return '配置文件';
  if (ks.startsWith('env:')) return `环境变量（${ks.slice(4)}）`;
  return '未配置';
});

async function load() {
  loading.value = true;
  saveError.value = '';
  try {
    const res = await getAiSettings();
    settings.value = res.data;
    provider.value = res.data.provider === 'deepseek' || res.data.provider === 'local' ? res.data.provider : 'deepseek';
    model.value = res.data.model;
    baseUrl.value = res.data.base_url;
    enabled.value = res.data.enabled;
    allowedHostsText.value = (res.data.allowed_hosts ?? []).join(', ');
    apiKey.value = '';
  } catch (err) {
    saveError.value = err instanceof Error ? err.message : 'AI 设置加载失败';
  } finally {
    loading.value = false;
  }
  try {
    const diag = await getDiagnostics();
    posixOk.value = diag.data.posix_permissions_effective !== false;
    posixChecked.value = true;
  } catch {
    posixChecked.value = false;
  }
}

async function onSave() {
  if (saving.value) return;
  saving.value = true;
  saveError.value = '';
  saveNotice.value = '';
  try {
    const hosts = allowedHostsText.value.split(/[,，\s]+/).map((s) => s.trim().toLowerCase()).filter(Boolean);
    const body: Record<string, unknown> = {
      provider: provider.value,
      model: model.value.trim(),
      base_url: baseUrl.value.trim(),
      enabled: enabled.value,
      allowed_hosts: hosts,
    };
    if (apiKey.value.trim()) body.api_key = apiKey.value.trim();
    const rev = await freshWorkspaceRevision();
    const res = await saveAiSettings(body, rev);
    settings.value = res.data;
    apiKey.value = '';
    saveNotice.value = 'AI 设置已保存';
    window.dispatchEvent(new CustomEvent('tm2:ai-settings-changed'));
  } catch (err) {
    saveError.value = err instanceof ApiError ? err.message : '保存失败';
  } finally {
    saving.value = false;
  }
}

async function onRunTest() {
  testing.value = true;
  testError.value = '';
  testResult.value = '';
  try {
    const res = await testAiConnection(testConfirmExternal.value);
    testResult.value = `连接成功：${res.data.model} · ${res.data.latency_ms} ms`;
    testOpen.value = false;
  } catch (err) {
    testError.value = err instanceof ApiError ? err.message : '连接测试失败';
    testOpen.value = false;
  } finally {
    testing.value = false;
  }
}

onMounted(() => { void load(); });
</script>

<template>
  <section class="tab-panel" aria-label="AI 模型设置">
    <h2 class="panel-title">AI 模型</h2>
    <p v-if="loading" class="status-text">加载中…</p>
    <p v-if="saveError" class="error-banner" role="alert" data-testid="ai-settings-error">{{ saveError }}</p>
    <p v-if="saveNotice" class="ok-banner" role="status" data-testid="ai-settings-saved">{{ saveNotice }}</p>

    <div v-if="posixChecked && !posixOk" class="fuse-warning" role="alert" data-testid="ai-fuse-warning">
      当前数据盘为 FUSE，密钥文件权限位不受操作系统保护，请确保目录访问受控。
    </div>

    <form v-if="!loading" class="ai-form surface-card" @submit.prevent="onSave">
      <div class="form-grid-2">
        <label class="field-label"><span>模型提供方</span>
          <select v-model="provider" class="form-select" data-testid="ai-provider">
            <option value="deepseek">DeepSeek（外部服务）</option>
            <option value="local">本地模型（回环地址）</option>
          </select>
        </label>
        <label class="field-label"><span>模型名称</span>
          <input v-model="model" type="text" class="form-input" data-testid="ai-model" required />
        </label>
        <label class="field-label span-2"><span>服务地址</span>
          <input v-model="baseUrl" type="text" class="form-input" data-testid="ai-base-url" required />
        </label>
        <label class="field-label span-2"><span>API 密钥</span>
          <input
            v-model="apiKey"
            type="password"
            autocomplete="new-password"
            class="form-input"
            :placeholder="settings?.has_api_key ? '已配置，输入以更换' : '未配置'"
            data-testid="ai-api-key"
          />
        </label>
        <div class="kv-inline">
          <span class="kv-label">密钥来源</span>
          <strong class="kv-value" data-testid="ai-key-source">{{ keySourceLabel }}</strong>
          <UiBadge :variant="settings?.has_api_key ? 'ok' : 'neutral'">{{ settings?.has_api_key ? '已配置密钥' : '无密钥' }}</UiBadge>
        </div>
        <label class="field-label span-2"><span>域名白名单</span>
          <input v-model="allowedHostsText" type="text" class="form-input" placeholder="api.deepseek.com" data-testid="ai-allowed-hosts" />
        </label>
        <label class="check-row span-2">
          <input v-model="enabled" type="checkbox" data-testid="ai-enabled" />
          <span>启用 AI 功能</span>
        </label>
      </div>

      <p class="ext-fact">外部模型默认会向 api.deepseek.com 发送请求并产生 token 费用；本地模型仅允许回环地址。</p>

      <div class="form-actions">
        <UiButton type="submit" variant="primary" :loading="saving" data-testid="ai-save-btn">保存</UiButton>
        <UiButton type="button" variant="secondary" @click="testOpen = true; testConfirmExternal = false">测试连接</UiButton>
      </div>
      <p v-if="testResult" class="ok-text" data-testid="ai-test-result">{{ testResult }}</p>
      <p v-if="testError" class="error-text" role="alert" data-testid="ai-test-error">{{ testError }}</p>
    </form>

    <UiDialog v-model:open="testOpen" title="确认测试模型连接" width="420px">
      <p class="dialog-fact">测试连接会向当前配置的模型服务发送一条测试提示，外部模型会产生少量 token 费用。</p>
      <label class="check-row">
        <input v-model="testConfirmExternal" type="checkbox" data-testid="ai-test-confirm-check" />
        <span>确认外发测试请求</span>
      </label>
      <template #footer>
        <UiButton size="sm" variant="secondary" @click="testOpen = false">取消</UiButton>
        <UiButton size="sm" variant="primary" :loading="testing" :disabled="!testConfirmExternal" data-testid="ai-test-confirm-btn" @click="onRunTest">发送测试</UiButton>
      </template>
    </UiDialog>
  </section>
</template>

<style scoped>
.tab-panel { display: flex; flex-direction: column; gap: var(--space-4); max-width: 860px; }
.panel-title { margin: 0; font-size: var(--fs-lg); color: var(--ink); }
.status-text { margin: 0; color: var(--secondary); font-size: var(--fs-sm); }
.ai-form { padding: var(--space-5); display: flex; flex-direction: column; gap: var(--space-4); }
.form-grid-2 { display: grid; grid-template-columns: 1fr 1fr; gap: var(--space-4); }
.span-2 { grid-column: 1 / -1; }
.field-label { display: flex; flex-direction: column; align-items: stretch; gap: 6px; font-size: 13px; color: var(--secondary); }
.form-input, .form-select { width: 100%; box-sizing: border-box; height: 38px; padding: 0 11px; border: 1px solid var(--line-strong); border-radius: 8px; background: #fff; color: var(--text); font-size: var(--fs-sm); }
.form-input:focus-visible, .form-select:focus-visible { border-color: var(--primary); outline: 2px solid var(--focus-ring); outline-offset: 1px; }
.kv-inline { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; font-size: var(--fs-xs); align-self: start; min-height: 38px; height: auto; }
.kv-label { color: var(--secondary); white-space: nowrap; }
.kv-value { color: var(--ink); }
.check-row { display: inline-flex; align-items: center; gap: var(--space-2); font-size: var(--fs-sm); color: var(--text); cursor: pointer; }
.ext-fact { margin: 0; font-size: var(--fs-xs); color: var(--secondary); }
.form-actions { display: flex; align-items: center; justify-content: flex-start; gap: 8px; }
.error-banner { margin: 0; padding: var(--space-3); border: 1px solid var(--danger); border-radius: var(--radius-sm); background: var(--danger-soft); color: var(--danger); font-size: var(--fs-sm); }
.ok-banner { margin: 0; padding: var(--space-2) var(--space-3); border: 1px solid var(--ok); border-radius: var(--radius-sm); background: var(--ok-soft); color: var(--ok); font-size: var(--fs-sm); }
.fuse-warning { padding: var(--space-3); border: 1px solid var(--warn); border-radius: var(--radius-sm); background: var(--warn-soft); color: var(--warn); font-size: var(--fs-sm); font-weight: 600; }
.error-text { margin: 0; color: var(--danger); font-size: var(--fs-xs); }
.ok-text { margin: 0; color: var(--ok); font-size: var(--fs-sm); font-weight: 600; }
.dialog-fact { margin: 0 0 var(--space-3); font-size: var(--fs-sm); color: var(--text); }
</style>
