<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';
import { ApiError } from '../../api/client';
import { freshWorkspaceRevision } from '../../api/ai';
import {
  applyImport,
  backupDownloadUrl,
  createBackup,
  createExport,
  getDiagnostics,
  listBackups,
  previewImport,
  restoreCheckBackup,
} from '../../api/settings';
import type { DiagnosticsData, ImportSummary } from '../../api/settings';
import { UiBadge, UiButton, UiDialog, UiEmptyState } from '../../components/ui';
import EnvironmentSwitchCard from './EnvironmentSwitchCard.vue';
import {
  diffActionLabel,
  diffActionVariant,
  entityTypeLabel,
  formatDiffValue,
  type ImportDiffItem,
} from './settingsExtras';

const diag = ref<DiagnosticsData | null>(null);
const backups = ref<Array<{ file_name: string; size: number; created_at?: string }>>([]);
const backupsSupported = ref(true);
const errorMsg = ref('');
const noticeMsg = ref('');

const exportBusy = ref('');
const lastExportUrl = ref('');
const lastExportName = ref('');

const backupBusy = ref(false);
const checkResults = ref<Record<string, boolean>>({});

const importFileName = ref('');
const importJsonObj = ref<Record<string, unknown> | null>(null);
const importMode = ref<'merge' | 'replace'>('merge');
const previewSummary = ref<ImportSummary | null>(null);
const plannedApplied = ref<Record<string, number> | null>(null);
const diffPreview = ref<ImportDiffItem[]>([]);
const visibleDiffPreview = computed(() => diffPreview.value.slice(0, 100));
const previewLoading = ref(false);
const applyLoading = ref(false);
const importPreviewError = ref('');
const applyResultText = ref('');
const confirmReplaceCheck = ref(false);
const replaceConfirmOpen = ref(false);

const summaryKeys = [
  { key: 'modules', label: '模块' },
  { key: 'stages', label: '阶段' },
  { key: 'tasks', label: '任务' },
  { key: 'risks', label: '风险' },
  { key: 'agendas', label: '事项' },
  { key: 'links', label: '关系' },
  { key: 'requirements', label: '需求' },
] as const;

const canApplyImport = computed(() => Boolean(
  importJsonObj.value
  && previewSummary.value
  && (importMode.value === 'merge' || confirmReplaceCheck.value),
));

async function loadAll() {
  try {
    const d = await getDiagnostics();
    diag.value = d.data;
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '数据库信息读取失败';
  }
  try {
    const b = await listBackups();
    backups.value = b.data.items ?? [];
    backupsSupported.value = true;
  } catch {
    backupsSupported.value = false;
  }
}

async function onExport(fmt: 'json' | 'xlsx') {
  exportBusy.value = fmt;
  errorMsg.value = '';
  try {
    const res = await createExport(fmt);
    lastExportUrl.value = res.data.download_url;
    lastExportName.value = res.data.file_name;
    noticeMsg.value = `导出已生成：${res.data.file_name}（${res.data.size} 字节）`;
    const a = document.createElement('a');
    a.href = res.data.download_url;
    a.download = res.data.file_name;
    a.style.display = 'none';
    document.body.appendChild(a);
    a.click();
    a.remove();
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '导出失败';
  } finally {
    exportBusy.value = '';
  }
}

async function onCreateBackup() {
  if (backupBusy.value) return;
  backupBusy.value = true;
  errorMsg.value = '';
  try {
    const res = await createBackup();
    noticeMsg.value = `备份已创建：${res.data.file_name}`;
    const b = await listBackups();
    backups.value = b.data.items ?? [];
    backupsSupported.value = true;
  } catch (err) {
    errorMsg.value = err instanceof ApiError ? err.message : '创建备份失败（接口未挂载或执行失败）';
  } finally {
    backupBusy.value = false;
  }
}

async function onCheckBackup(fileName: string) {
  try {
    const res = await restoreCheckBackup(fileName);
    checkResults.value[fileName] = Boolean(res.data.ok);
    noticeMsg.value = res.data.ok ? `${fileName} 校验通过` : `${fileName} 校验未通过`;
  } catch (err) {
    checkResults.value[fileName] = false;
    errorMsg.value = err instanceof Error ? err.message : '备份校验失败';
  }
}

function onImportFile(ev: Event) {
  const input = ev.target as HTMLInputElement;
  const file = input.files?.[0];
  if (!file) return;
  const reader = new FileReader();
  reader.onload = () => {
    importFileName.value = file.name;
    importPreviewError.value = '';
    previewSummary.value = null;
    plannedApplied.value = null;
    diffPreview.value = [];
    applyResultText.value = '';
    try {
      const parsed = JSON.parse(String(reader.result ?? ''));
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
        importPreviewError.value = '导入 JSON 根节点须为对象';
        importJsonObj.value = null;
        return;
      }
      importJsonObj.value = parsed as Record<string, unknown>;
    } catch {
      importJsonObj.value = null;
      importPreviewError.value = '文件内容不是合法 JSON';
    }
  };
  reader.readAsText(file, 'utf-8');
  input.value = '';
}

async function onPreviewImport() {
  if (!importJsonObj.value || previewLoading.value) return;
  previewLoading.value = true;
  importPreviewError.value = '';
  applyResultText.value = '';
  try {
    const res = await previewImport(importJsonObj.value, importMode.value);
    previewSummary.value = res.data.summary;
    plannedApplied.value = (res.data as unknown as { planned_applied?: Record<string, number> }).planned_applied ?? null;
    diffPreview.value = (res.data as unknown as { diff_preview?: ImportDiffItem[] }).diff_preview ?? [];
  } catch (err) {
    previewSummary.value = null;
    diffPreview.value = [];
    importPreviewError.value = err instanceof Error ? err.message : '导入预览失败';
  } finally {
    previewLoading.value = false;
  }
}

function onImportModeChange() {
  previewSummary.value = null;
  plannedApplied.value = null;
  diffPreview.value = [];
  confirmReplaceCheck.value = false;
}

async function runApplyImport() {
  if (!importJsonObj.value || !canApplyImport.value) return;
  applyLoading.value = true;
  importPreviewError.value = '';
  replaceConfirmOpen.value = false;
  try {
    const rev = await freshWorkspaceRevision();
    const res = await applyImport(importJsonObj.value, importMode.value, confirmReplaceCheck.value, rev);
    applyResultText.value = `导入完成（备份：${res.data.backup_file}）：${JSON.stringify(res.data.applied)}`;
    previewSummary.value = null;
  } catch (err) {
    importPreviewError.value = err instanceof Error ? err.message : '执行导入失败';
  } finally {
    applyLoading.value = false;
  }
}

function onApplyClick() {
  if (importMode.value === 'replace' && !confirmReplaceCheck.value) {
    replaceConfirmOpen.value = true;
    return;
  }
  void runApplyImport();
}

onMounted(() => { void loadAll(); });
</script>

<template>
  <section class="tab-panel" aria-label="数据管理">
    <h2 class="panel-title">数据管理</h2>
    <EnvironmentSwitchCard />
    <p v-if="errorMsg" class="error-banner" role="alert">{{ errorMsg }}</p>
    <p v-if="noticeMsg" class="ok-banner" data-testid="data-notice">{{ noticeMsg }}</p>

    <section class="data-card surface-card">
      <h3 class="card-heading">数据库与导出</h3>
      <dl v-if="diag" class="db-kv" data-testid="data-db-info">
        <div><dt>数据库文件</dt><dd>{{ diag.database.file_name }}</dd></div>
        <div><dt>文件大小</dt><dd class="tabular">{{ diag.database.size_bytes }} 字节</dd></div>
        <div><dt>完整性检查</dt><dd>{{ String(diag.database.integrity_check) }}</dd></div>
      </dl>
      <div class="btn-row">
        <UiButton size="sm" variant="primary" :loading="exportBusy === 'json'" data-testid="export-json-btn" @click="onExport('json')">导出 JSON</UiButton>
        <UiButton size="sm" variant="secondary" :loading="exportBusy === 'xlsx'" data-testid="export-xlsx-btn" @click="onExport('xlsx')">导出 Excel</UiButton>
      </div>
      <p v-if="lastExportUrl" class="export-link-line" data-testid="last-export-url">
        <a :href="lastExportUrl" :download="lastExportName">{{ lastExportUrl }}</a>
      </p>
    </section>

    <section class="data-card surface-card">
      <div class="card-head-row">
        <h3 class="card-heading">数据库备份</h3>
        <UiButton size="sm" variant="primary" :loading="backupBusy" data-testid="backup-create-btn" @click="onCreateBackup">创建备份</UiButton>
      </div>
      <p v-if="!backupsSupported" class="muted-fact">备份服务接口尚未挂载时无法在线创建备份。</p>
      <UiEmptyState v-else-if="!backups.length" title="暂无备份文件" action-label="创建备份" @action="onCreateBackup" />
      <ul v-else class="backup-list">
        <li v-for="b in backups" :key="b.file_name" class="backup-row">
          <span class="backup-name">{{ b.file_name }}</span>
          <span class="backup-size tabular">{{ b.size }} B</span>
          <UiBadge v-if="b.file_name in checkResults" :variant="checkResults[b.file_name] ? 'ok' : 'danger'">{{ checkResults[b.file_name] ? '校验通过' : '校验失败' }}</UiBadge>
          <UiButton size="sm" variant="secondary" @click="onCheckBackup(b.file_name)">校验</UiButton>
          <a :href="backupDownloadUrl(b.file_name)" :download="b.file_name" class="dl-link">下载</a>
        </li>
      </ul>
    </section>

    <section class="data-card surface-card" aria-label="从 1.0 导出 JSON 导入">
      <h3 class="card-heading">从 1.0 导出 JSON 导入</h3>
      <p class="irreversible-fact">覆盖模式会清空并覆盖当前业务数据，执行前自动创建备份。</p>
      <div class="import-controls">
        <label class="file-pick-btn">
          选择 JSON 文件
          <input type="file" accept=".json,application/json" class="sr-only-file" data-testid="import-file" @change="onImportFile" />
        </label>
        <span class="import-file-name">{{ importFileName || '未选择文件' }}</span>
        <label class="mode-label"><span>导入模式</span>
          <select v-model="importMode" class="form-select" data-testid="import-mode" @change="onImportModeChange">
            <option value="merge">合并新增</option>
            <option value="replace">清空替换</option>
          </select>
        </label>
        <UiButton size="sm" variant="secondary" :loading="previewLoading" :disabled="!importJsonObj" data-testid="import-preview-btn" @click="onPreviewImport">导入预览</UiButton>
      </div>

      <p v-if="importPreviewError" class="error-text" role="alert" data-testid="import-error">{{ importPreviewError }}</p>

      <div v-if="previewSummary" class="preview-box" data-testid="import-preview-summary">
        <div class="summary-grid">
          <div v-for="item in summaryKeys" :key="item.key" class="summary-cell" :data-summary-key="item.key">
            <span class="cell-label">{{ item.label }}</span>
            <strong class="cell-num tabular">{{ previewSummary[item.key] }}</strong>
            <span v-if="plannedApplied" class="cell-sub tabular">预计写入 {{ plannedApplied[item.key] ?? 0 }}</span>
          </div>
        </div>
        <div class="diff-section">
          <h4 class="diff-heading">字段变更明细（前 {{ visibleDiffPreview.length }} 条）</h4>
          <p v-if="!visibleDiffPreview.length" class="diff-empty" data-testid="import-diff-empty">字段级差异：0 处（或仅新增/替换项）</p>
          <div v-else class="diff-panel" data-testid="import-diff-panel">
            <ul class="diff-list">
              <li v-for="(item, idx) in visibleDiffPreview" :key="`${item.entity}-${item.id}-${idx}`" class="diff-item">
                <div class="diff-item-head">
                  <UiBadge :variant="diffActionVariant(item.action)">{{ diffActionLabel(item.action) }}</UiBadge>
                  <span class="diff-entity">{{ entityTypeLabel(item.entity) }}</span>
                  <strong class="diff-item-title">{{ item.title || item.id }}</strong>
                </div>
                <ul v-if="item.changes?.length" class="diff-changes">
                  <li v-for="c in item.changes" :key="c.field" class="diff-change-line">
                    <span class="diff-field">{{ c.field }}</span>：{{ formatDiffValue(c.before) }} → {{ formatDiffValue(c.after) }}
                  </li>
                </ul>
              </li>
            </ul>
          </div>
        </div>
        <label v-if="importMode === 'replace'" class="replace-check">
          <input v-model="confirmReplaceCheck" type="checkbox" data-testid="import-confirm-replace" />
          <span>确认覆盖当前数据（覆盖后不可直接撤销）</span>
        </label>
        <div class="btn-row">
          <UiButton size="sm" variant="danger" :loading="applyLoading" :disabled="!canApplyImport" data-testid="import-apply-btn" @click="onApplyClick">执行导入</UiButton>
        </div>
      </div>
      <p v-if="applyResultText" class="ok-text" data-testid="import-apply-result">{{ applyResultText }}</p>
    </section>

    <UiDialog v-model:open="replaceConfirmOpen" title="确认覆盖导入" width="420px">
      <p class="irreversible-fact">覆盖当前数据前需确认。覆盖模式会替换现有业务数据。</p>
      <label class="replace-check">
        <input v-model="confirmReplaceCheck" type="checkbox" />
        <span>确认覆盖当前数据</span>
      </label>
      <template #footer>
        <UiButton size="sm" variant="secondary" @click="replaceConfirmOpen = false">取消</UiButton>
        <UiButton size="sm" variant="danger" :disabled="!confirmReplaceCheck" @click="runApplyImport">确认执行</UiButton>
      </template>
    </UiDialog>
  </section>
</template>

<style scoped>
.tab-panel { display: flex; flex-direction: column; gap: var(--space-4); }
.panel-title { margin: 0; font-size: var(--fs-lg); color: var(--ink); }
.data-card { padding: var(--space-4); display: flex; flex-direction: column; gap: var(--space-3); }
.card-heading { margin: 0; font-size: var(--fs-md); color: var(--ink); white-space: nowrap; }
.card-head-row { display: flex; align-items: center; justify-content: space-between; }
.db-kv { margin: 0; display: flex; flex-direction: column; gap: var(--space-2); }
.db-kv div { display: flex; justify-content: space-between; font-size: var(--fs-sm); color: var(--text); border-bottom: 1px solid var(--line); padding-bottom: 4px; }
.db-kv dt { color: var(--secondary); }
.db-kv dd { margin: 0; }
.btn-row { display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-2); }
.export-link-line { margin: 0; font-size: var(--fs-xs); }
.export-link-line a, .dl-link { color: var(--primary); text-decoration: underline; }
.backup-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: var(--space-2); }
.backup-row { display: flex; align-items: center; gap: var(--space-3); flex-wrap: wrap; font-size: var(--fs-xs); color: var(--text); }
.backup-name { font-weight: 600; }
.backup-size { color: var(--secondary); }
.dl-link { font-size: var(--fs-xs); }
.irreversible-fact { margin: 0; font-size: var(--fs-xs); color: var(--warn); font-weight: 600; }
.muted-fact { margin: 0; font-size: var(--fs-xs); color: var(--secondary); }
.import-controls { display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-3); }
.file-pick-btn { display: inline-flex; align-items: center; height: 30px; padding: 0 var(--space-3); border: 1px solid var(--line-strong); border-radius: var(--radius-sm); font-size: var(--fs-xs); color: var(--secondary); background: var(--surface); cursor: pointer; }
.sr-only-file { position: absolute; width: 1px; height: 1px; opacity: 0; }
.import-file-name { font-size: var(--fs-xs); color: var(--text); }
.mode-label { display: inline-flex; align-items: center; gap: var(--space-2); font-size: var(--fs-xs); color: var(--secondary); }
.form-select { width: 100%; box-sizing: border-box; height: 38px; padding: 0 11px; border: 1px solid var(--line-strong); border-radius: var(--radius-sm); background: var(--surface); color: var(--text); font-size: 14px; }
.preview-box { display: flex; flex-direction: column; gap: var(--space-3); padding: var(--space-3); border: 1px solid var(--line); border-radius: var(--radius-sm); background: var(--bg); }
.summary-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(110px, 1fr)); gap: var(--space-2); }
.summary-cell { padding: var(--space-2); border: 1px solid var(--line); border-radius: var(--radius-xs); background: var(--surface); display: flex; flex-direction: column; gap: 2px; }
.cell-label { font-size: var(--fs-xs); color: var(--secondary); }
.cell-num { font-size: var(--fs-lg); color: var(--ink); }
.cell-sub { font-size: var(--fs-xs); color: var(--primary); }
.replace-check { display: inline-flex; align-items: center; gap: var(--space-2); font-size: var(--fs-xs); color: var(--text); cursor: pointer; }
.diff-section { display: flex; flex-direction: column; gap: var(--space-2); }
.diff-heading { margin: 0; font-size: var(--fs-sm); color: var(--ink); }
.diff-empty { margin: 0; font-size: var(--fs-xs); color: var(--secondary); }
.diff-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: var(--space-2); max-height: 320px; overflow-y: auto; }
.diff-item { padding: var(--space-2); border: 1px solid var(--line); border-radius: var(--radius-xs); background: var(--surface); display: flex; flex-direction: column; gap: 4px; }
.diff-item-head { display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-2); font-size: var(--fs-xs); }
.diff-entity { color: var(--secondary); }
.diff-item-title { color: var(--ink); }
.diff-changes { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 2px; }
.diff-change-line { font-size: var(--fs-xs); color: var(--text); word-break: break-all; }
.diff-field { color: var(--secondary); font-weight: 600; }
.error-banner, .ok-banner { margin: 0; padding: var(--space-3); border-radius: var(--radius-sm); font-size: var(--fs-sm); }
.error-banner { border: 1px solid var(--danger); background: var(--danger-soft); color: var(--danger); }
.ok-banner { border: 1px solid var(--ok); background: var(--ok-soft); color: var(--ok); }
.error-text { margin: 0; font-size: var(--fs-xs); color: var(--danger); }
.ok-text { margin: 0; font-size: var(--fs-xs); color: var(--ok); font-weight: 600; }
</style>
