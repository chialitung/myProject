<script setup lang="ts">
import { onMounted, ref } from 'vue';
import { apiClient } from '../../api/client';
import { getDiagnostics } from '../../api/settings';
import type { DiagnosticsData } from '../../api/settings';
import { UiBadge, UiButton } from '../../components/ui';

interface VersionInfo {
  version: string;
  update_enabled: boolean;
  update_mode: string;
  mode_label: string;
}

const diag = ref<DiagnosticsData | null>(null);
const loading = ref(false);
const errorMsg = ref('');
const versionInfo = ref<VersionInfo | null>(null);
const versionError = ref('');

async function loadVersionInfo() {
  versionError.value = '';
  try {
    const res = await apiClient.get<VersionInfo>('/database/version-info');
    versionInfo.value = res.data;
  } catch (err) {
    versionError.value = err instanceof Error ? err.message : '版本信息加载失败';
  }
}

async function load() {
  loading.value = true;
  errorMsg.value = '';
  try {
    const res = await getDiagnostics();
    diag.value = res.data;
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '诊断信息加载失败';
  } finally {
    loading.value = false;
  }
}

function fmtMap(obj?: Record<string, number>): string {
  if (!obj || !Object.keys(obj).length) return '无';
  return Object.entries(obj).map(([k, v]) => `${k}: ${v}`).join(' · ');
}

onMounted(() => { void load(); void loadVersionInfo(); });
</script>

<template>
  <section class="tab-panel" aria-label="系统诊断">
    <div class="panel-head-row">
      <h2 class="panel-title">运行诊断</h2>
      <UiButton size="sm" variant="secondary" :loading="loading" data-testid="diag-refresh-btn" @click="load">刷新</UiButton>
    </div>
    <p v-if="errorMsg" class="error-banner" role="alert">{{ errorMsg }}</p>

    <template v-if="diag">
      <div v-if="diag.warnings.length" class="warn-list" data-testid="diag-warnings">
        <p v-for="(w, i) in diag.warnings" :key="i" class="warn-line" role="status">{{ w }}</p>
      </div>

      <div class="diag-grid" data-testid="diagnostics-grid">
        <section class="diag-card surface-card">
          <h3 class="card-h">数据库</h3>
          <table class="kv-table">
            <tbody>
              <tr><th scope="row">文件名</th><td>{{ diag.database.file_name }}</td></tr>
              <tr><th scope="row">大小（字节）</th><td class="tabular">{{ diag.database.size_bytes }}</td></tr>
              <tr><th scope="row">完整性检查</th><td><UiBadge :variant="diag.database.integrity_ok ? 'ok' : 'danger'">{{ String(diag.database.integrity_check) }}</UiBadge></td></tr>
              <tr><th scope="row">外键违规数</th><td class="tabular" data-testid="diag-fk-count">{{ diag.database.foreign_key_violations }}</td></tr>
              <tr><th scope="row">日志模式</th><td class="tabular">{{ diag.database.journal_mode }}</td></tr>
              <tr><th scope="row">页大小 / 页数</th><td class="tabular">{{ diag.database.page_size }} / {{ diag.database.page_count }}</td></tr>
            </tbody>
          </table>
        </section>

        <section class="diag-card surface-card">
          <h3 class="card-h">任务队列与投递</h3>
          <table class="kv-table">
            <tbody>
              <tr><th scope="row">队列各状态计数</th><td class="tabular" data-testid="diag-queue-counts">{{ fmtMap(diag.job_queue.by_status || diag.job_queue.counts) }}</td></tr>
              <tr><th scope="row">投递各状态计数</th><td class="tabular">{{ fmtMap(diag.reminder_deliveries.by_status || diag.reminder_deliveries.counts) }}</td></tr>
            </tbody>
          </table>
        </section>

        <section class="diag-card surface-card">
          <h3 class="card-h">AI 用量账本</h3>
          <table class="kv-table">
            <tbody>
              <tr><th scope="row">账本状态计数</th><td class="tabular">{{ fmtMap(diag.ai_usage.by_status) }}</td></tr>
              <tr><th scope="row">未结算数量</th><td class="tabular" data-testid="diag-unsettled">{{ diag.ai_usage.unsettled_count ?? diag.ai_usage.unsettled ?? 0 }}</td></tr>
            </tbody>
          </table>
        </section>

        <section class="diag-card surface-card">
          <h3 class="card-h">知识与向量</h3>
          <table class="kv-table">
            <tbody>
              <tr><th scope="row">文档数 / 块数</th><td class="tabular">{{ diag.knowledge.doc_count }} / {{ diag.knowledge.chunk_count }}</td></tr>
              <tr><th scope="row">知识代际</th><td class="tabular">{{ diag.knowledge.active_generation ?? '—' }}</td></tr>
              <tr><th scope="row">向量状态</th><td>{{ diag.vector.status }} (worker: {{ diag.vector.worker_status }})</td></tr>
            </tbody>
          </table>
        </section>

        <section class="diag-card surface-card">
          <h3 class="card-h">文件系统与权限</h3>
          <table class="kv-table">
            <tbody>
              <tr><th scope="row">挂载点 / 类型</th><td class="tabular">{{ diag.filesystem.mount_point }} / {{ diag.filesystem.fstype }}</td></tr>
              <tr><th scope="row">POSIX 权限位生效</th><td><UiBadge :variant="diag.posix_permissions_effective ? 'ok' : 'warn'" data-testid="diag-posix">{{ String(diag.posix_permissions_effective) }}</UiBadge></td></tr>
            </tbody>
          </table>
        </section>
      </div>
    </template>

    <section class="diag-card surface-card version-info-card" data-testid="version-info-card">
      <h3 class="card-h">版本与离线升级</h3>
      <p v-if="versionError" class="error-banner" role="alert">{{ versionError }}</p>
      <table class="kv-table">
        <tbody>
          <tr><th scope="row">当前版本</th><td class="tabular" data-testid="current-version">{{ versionInfo?.version ?? '—' }}</td></tr>
          <tr><th scope="row">更新方式</th><td data-testid="update-mode">{{ versionInfo?.mode_label || '离线整包升级' }}</td></tr>
          <tr><th scope="row">在线自更新状态</th><td data-testid="online-update-status">已关闭</td></tr>
        </tbody>
      </table>
      <p class="version-note">离线整包升级替换程序目录，升级前建议先用数据管理备份数据库。</p>
    </section>
  </section>
</template>

<style scoped>
.tab-panel { display: flex; flex-direction: column; gap: var(--space-4); }
.panel-head-row { display: flex; align-items: center; justify-content: space-between; }
.panel-title { margin: 0; font-size: var(--fs-lg); color: var(--ink); }
.diag-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: var(--space-3); }
.diag-card { padding: var(--space-4); display: flex; flex-direction: column; gap: var(--space-3); }
.card-h { margin: 0; font-size: var(--fs-md); color: var(--ink); }
.version-info-card { margin-top: var(--space-3); }
.version-note { margin: 0; font-size: var(--fs-xs); color: var(--secondary); }
.kv-table { width: 100%; border-collapse: collapse; font-size: var(--fs-xs); }
.kv-table th, .kv-table td { text-align: left; padding: 6px var(--space-2); border-bottom: 1px solid var(--line); vertical-align: top; }
.kv-table th { color: var(--secondary); font-weight: 400; width: 42%; }
.kv-table td { color: var(--text); overflow-wrap: anywhere; }
.warn-list { display: flex; flex-direction: column; gap: var(--space-1); padding: var(--space-3); border: 1px solid var(--warn); background: var(--warn-soft); border-radius: var(--radius-sm); }
.warn-line { margin: 0; font-size: var(--fs-xs); color: var(--warn); }
.error-banner { margin: 0; padding: var(--space-3); border: 1px solid var(--danger); background: var(--danger-soft); color: var(--danger); border-radius: var(--radius-sm); font-size: var(--fs-sm); }
</style>
