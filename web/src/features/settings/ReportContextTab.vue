<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';
import { apiClient } from '../../api/client';

interface ReportContextPayload {
  purpose: string;
  scope: string;
  focus: string;
  revision?: number;
  updated_at?: string;
}

const purpose = ref('');
const scope = ref('');
const focus = ref('');
const revision = ref(0);
const savedSnapshot = ref({ purpose: '', scope: '', focus: '' });
const loading = ref(false);
const saving = ref(false);
const conflict = ref(false);
const notice = ref('');
const errorMsg = ref('');

const isDirty = computed(() =>
  purpose.value !== savedSnapshot.value.purpose
  || scope.value !== savedSnapshot.value.scope
  || focus.value !== savedSnapshot.value.focus,
);

function applyData(data: Partial<ReportContextPayload> | undefined, fallbackRev: number | null) {
  const src = data && typeof data === 'object' ? data : {};
  purpose.value = typeof src.purpose === 'string' ? src.purpose : '';
  scope.value = typeof src.scope === 'string' ? src.scope : '';
  focus.value = typeof src.focus === 'string' ? src.focus : '';
  revision.value = Number(src.revision ?? fallbackRev ?? 0) || 0;
  savedSnapshot.value = { purpose: purpose.value, scope: scope.value, focus: focus.value };
}

async function load() {
  loading.value = true;
  errorMsg.value = '';
  notice.value = '';
  try {
    const res = await apiClient.get<ReportContextPayload>('/settings/report-context');
    applyData(res.data, res.revision);
    conflict.value = false;
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '周报背景加载失败';
  } finally {
    loading.value = false;
  }
}

async function save() {
  if (saving.value) return;
  saving.value = true;
  notice.value = '';
  errorMsg.value = '';
  try {
    const body = { purpose: purpose.value, scope: scope.value, focus: focus.value, revision: revision.value };
    const res = await apiClient.put<ReportContextPayload>('/settings/report-context', body, { ifMatch: revision.value });
    applyData(res.data, res.revision ?? revision.value + 1);
    conflict.value = false;
    notice.value = '周报背景已保存';
  } catch (err) {
    const status = (err as { status?: number } | null)?.status;
    if (status === 412) {
      conflict.value = true;
      errorMsg.value = '内容已被其他页面修改，请刷新后重试';
    } else {
      conflict.value = false;
      errorMsg.value = err instanceof Error ? err.message : '保存失败';
    }
  } finally {
    saving.value = false;
  }
}

onMounted(() => { void load(); });
</script>

<template>
  <section class="tab-panel" aria-label="周报背景设置">
    <div class="panel-head">
      <h2 class="panel-title">周报背景</h2>
      <span v-if="isDirty" class="dirty-tag" data-testid="report-context-dirty">未保存</span>
    </div>
    <p v-if="loading" class="status-text">加载中…</p>

    <div class="field-block surface-card">
      <label class="field-label" for="report-context-purpose">项目背景与定位</label>
      <textarea id="report-context-purpose" v-model="purpose" class="field-textarea" rows="4" maxlength="4000" data-testid="report-context-purpose" />
    </div>
    <div class="field-block surface-card">
      <label class="field-label" for="report-context-scope">交付范围</label>
      <textarea id="report-context-scope" v-model="scope" class="field-textarea" rows="4" maxlength="4000" data-testid="report-context-scope" />
    </div>
    <div class="field-block surface-card">
      <label class="field-label" for="report-context-focus">长期重点与关注点</label>
      <textarea id="report-context-focus" v-model="focus" class="field-textarea" rows="4" maxlength="4000" data-testid="report-context-focus" />
    </div>

    <div class="action-row">
      <button type="button" class="btn primary" data-testid="report-context-save" :disabled="saving || loading" @click="save">保存</button>
      <button v-if="conflict" type="button" class="btn" data-testid="report-context-reload" :disabled="loading" @click="load">重新加载</button>
    </div>
    <p class="notice-text" data-testid="report-context-notice" aria-live="polite">{{ notice }}</p>
    <p v-if="errorMsg" class="error-text" data-testid="report-context-error" role="alert">{{ errorMsg }}</p>
  </section>
</template>

<style scoped>
.tab-panel { display: flex; flex-direction: column; gap: var(--space-3); }
.panel-head { display: flex; align-items: center; gap: 12px; }
.panel-title { margin: 0; font-size: var(--fs-lg); color: var(--ink); }
.dirty-tag { font-size: var(--fs-xs); color: var(--muted); padding: 2px 8px; border: 1px solid var(--line); border-radius: 999px; }
.field-block { padding: 16px; background: var(--surface); display: flex; flex-direction: column; gap: 8px; }
.field-label { font-size: 14px; font-weight: 600; color: var(--text); }
.field-textarea { width: 100%; box-sizing: border-box; padding: 10px 12px; border: 1px solid var(--line-strong); border-radius: var(--radius-sm); background: var(--surface); color: var(--text); font-size: 14px; line-height: 1.5; resize: vertical; font-family: inherit; }
.action-row { display: flex; align-items: center; gap: 10px; }
.btn { height: 36px; padding: 0 16px; border: 1px solid var(--line-strong); border-radius: var(--radius-sm); background: var(--surface); color: var(--text); font-size: 14px; cursor: pointer; }
.btn.primary { background: var(--primary); border-color: var(--primary); color: var(--on-primary); }
.btn:disabled { opacity: 0.6; cursor: not-allowed; }
.notice-text { margin: 0; font-size: 13px; color: var(--primary); }
.notice-text:empty { display: none; }
.error-text { margin: 0; padding: var(--space-3); background: var(--danger-soft); color: var(--danger); border: 1px solid var(--danger); border-radius: var(--radius-sm); font-size: var(--fs-sm); }
.status-text { margin: 0; font-size: var(--fs-xs); color: var(--muted); }
</style>
