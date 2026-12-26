<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';
import { apiClient } from '../../api/client';
import { freshWorkspaceRevision } from '../../api/ai';
import { UiBadge, UiButton, UiDialog, UiEmptyState } from '../../components/ui';
import { useWorkspaceStore } from '../../stores/workspace';
import { effectiveReporterId, filterStakeholders } from './stakeholderLogic';

interface StakeholderRow {
  id?: number;
  name: string;
  role: string;
  email: string;
  note: string;
  enabled: boolean;
}

const workspace = useWorkspaceStore();
const rows = ref<StakeholderRow[]>([]);
const loading = ref(false);
const busyId = ref<number | string | null>(null);
const errorMsg = ref('');
const deleteTarget = ref<StakeholderRow | null>(null);
const deleteOpen = ref(false);
const search = ref('');
const reporterId = ref<number | null>(null);
const prefRevision = ref(0);
const reporterBusy = ref(false);
const editingRow = ref<StakeholderRow | null>(null);
const draft = ref<StakeholderRow>({ name: '', role: '', email: '', note: '', enabled: true });

const filteredRows = computed(() => filterStakeholders(rows.value, search.value));
const currentReporterId = computed(() => effectiveReporterId(rows.value, reporterId.value));

async function loadPrefs() {
  try {
    const res = await apiClient.get<Record<string, unknown>>('/settings/board-preferences');
    const data = (res.data && typeof res.data === 'object' ? res.data : {}) as Record<string, unknown>;
    const rid = data.reporter_stakeholder_id;
    reporterId.value = typeof rid === 'number' && rid > 0 ? rid : null;
    prefRevision.value = Number(data.revision ?? res.revision ?? 0) || 0;
  } catch { /* preferences endpoint optional for list rendering */ }
}

async function load() {
  loading.value = true;
  errorMsg.value = '';
  try {
    const res = await apiClient.get<Array<Record<string, unknown>>>('/stakeholders');
    rows.value = (res.data ?? []).map((r) => ({
      id: Number(r.id),
      name: String(r.name ?? ''),
      role: String(r.role ?? ''),
      email: String(r.email ?? ''),
      note: String(r.note ?? ''),
      enabled: Boolean(r.enabled),
    }));
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '干系人加载失败';
  } finally {
    loading.value = false;
  }
  await loadPrefs();
}

function isEditing(row: StakeholderRow) {
  return editingRow.value === row;
}

function startEdit(row: StakeholderRow) {
  if (editingRow.value && !editingRow.value.id && editingRow.value !== row) {
    rows.value = rows.value.filter((r) => r !== editingRow.value);
  }
  editingRow.value = row;
  draft.value = { ...row };
  errorMsg.value = '';
}

function cancelEdit(row: StakeholderRow) {
  if (!row.id) {
    rows.value = rows.value.filter((r) => r !== row);
  }
  editingRow.value = null;
  errorMsg.value = '';
}

function clearSearch() {
  search.value = '';
}

function addRow() {
  search.value = '';
  if (editingRow.value && !editingRow.value.id) return;
  const created: StakeholderRow = { name: '', role: '', email: '', note: '', enabled: true };
  rows.value.unshift(created);
  startEdit(created);
}

async function saveRow(row: StakeholderRow) {
  if (!draft.value.name.trim()) {
    errorMsg.value = '缺少名称';
    return;
  }
  busyId.value = row.id ?? 'new';
  errorMsg.value = '';
  try {
    const body = {
      name: draft.value.name.trim(),
      role: draft.value.role,
      email: draft.value.email,
      note: draft.value.note,
      enabled: draft.value.enabled,
    };
    if (row.id) {
      const rev = await freshWorkspaceRevision();
      await apiClient.patch(`/stakeholders/${row.id}`, body, { ifMatch: rev });
    } else {
      await apiClient.post('/stakeholders', body);
    }
    editingRow.value = null;
    await load();
    void workspace.applyRevision(await freshWorkspaceRevision());
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '保存失败';
  } finally {
    busyId.value = null;
  }
}

async function saveReporter(target: number | null) {
  if (reporterBusy.value) return;
  reporterBusy.value = true;
  errorMsg.value = '';
  try {
    const res = await apiClient.put<Record<string, unknown>>(
      '/settings/board-preferences',
      { reporter_stakeholder_id: target, revision: prefRevision.value },
      { ifMatch: prefRevision.value },
    );
    const data = (res.data && typeof res.data === 'object' ? res.data : {}) as Record<string, unknown>;
    const rid = data.reporter_stakeholder_id;
    reporterId.value = typeof rid === 'number' && rid > 0 ? rid : null;
    prefRevision.value = Number(data.revision ?? res.revision ?? prefRevision.value + 1) || prefRevision.value + 1;
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '汇报人设置保存失败';
    await loadPrefs();
  } finally {
    reporterBusy.value = false;
  }
}

function onSetReporter(row: StakeholderRow) {
  if (!row.id) return;
  if (!row.enabled && reporterId.value !== row.id) return;
  void saveReporter(reporterId.value === row.id ? null : row.id);
}

function askDelete(row: StakeholderRow) {
  if (!row.id) {
    rows.value = rows.value.filter((r) => r !== row);
    if (editingRow.value === row) editingRow.value = null;
    return;
  }
  deleteTarget.value = row;
  deleteOpen.value = true;
}

async function confirmDelete() {
  if (!deleteTarget.value?.id) return;
  busyId.value = deleteTarget.value.id;
  try {
    const rev = await freshWorkspaceRevision();
    await apiClient.post(`/stakeholders/${deleteTarget.value.id}/delete`, {}, { ifMatch: rev, headers: { 'If-Match': `"rev-${rev}"` } });
    deleteOpen.value = false;
    editingRow.value = null;
    await load();
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '删除失败';
  } finally {
    busyId.value = null;
  }
}

onMounted(() => { void load(); });
</script>

<template>
  <section class="tab-panel" aria-label="干系人管理">
    <div class="panel-head-row">
      <h2 class="panel-title">干系人</h2>
      <UiButton variant="primary" data-testid="stakeholder-add-btn" @click="addRow">新增干系人</UiButton>
    </div>
    <div class="search-row">
      <input v-model="search" type="search" class="search-input" placeholder="搜索姓名、角色、邮箱或备注" aria-label="搜索干系人" data-testid="stakeholder-search" />
    </div>
    <p v-if="errorMsg" class="error-banner" role="alert">{{ errorMsg }}</p>
    <p v-if="loading" class="status-text">加载中…</p>

    <UiEmptyState v-else-if="!rows.length" title="暂无干系人" action-label="新增干系人" @action="addRow" />
    <UiEmptyState
      v-else-if="!filteredRows.length"
      title="没有匹配的干系人"
      action-label="清除搜索"
      data-testid="stakeholder-search-empty"
      @action="clearSearch"
    />
    <div v-else class="list-wrap surface-card">
      <ul class="st-list">
        <li v-for="row in filteredRows" :key="row.id ?? 'new'" class="st-row" :class="{ 'is-editing': isEditing(row) }">
          <template v-if="!isEditing(row)">
            <div class="row-info">
              <div class="row-head">
                <span class="row-name">{{ row.name }}</span>
                <UiBadge
                  v-if="row.id && currentReporterId === row.id"
                  variant="primary"
                  :data-testid="`stakeholder-reporter-badge-${row.id}`"
                >每周汇报人</UiBadge>
                <UiBadge v-if="!row.enabled" variant="neutral">已停用</UiBadge>
              </div>
              <div class="row-meta">
                <p v-if="row.role" class="meta-line"><span class="meta-label">角色</span><span class="meta-value">{{ row.role }}</span></p>
                <p v-if="row.email" class="meta-line"><span class="meta-label">邮箱</span><span class="meta-value">{{ row.email }}</span></p>
                <p v-if="row.note" class="meta-line"><span class="meta-label">备注</span><span class="meta-value">{{ row.note }}</span></p>
              </div>
            </div>
            <div class="row-actions">
              <UiButton variant="secondary" data-testid="stakeholder-edit-btn" @click="startEdit(row)">编辑</UiButton>
              <UiButton
                v-if="row.id"
                variant="ghost"
                :loading="reporterBusy"
                :disabled="!row.enabled && reporterId !== row.id"
                :data-testid="`stakeholder-set-reporter-${row.id}`"
                @click="onSetReporter(row)"
              >{{ reporterId === row.id ? '取消汇报人' : '设为汇报人' }}</UiButton>
              <UiButton variant="ghost" data-testid="stakeholder-delete-btn" @click="askDelete(row)">删除</UiButton>
            </div>
          </template>

          <form v-else class="row-form" @submit.prevent="saveRow(row)">
            <div class="form-grid">
              <label class="form-field">
                <span class="form-label">姓名</span>
                <input v-model="draft.name" class="cell-input" aria-label="姓名" />
              </label>
              <label class="form-field">
                <span class="form-label">角色</span>
                <input v-model="draft.role" class="cell-input" aria-label="角色" />
              </label>
              <label class="form-field">
                <span class="form-label">邮箱</span>
                <input v-model="draft.email" type="email" class="cell-input" aria-label="邮箱" />
              </label>
              <label class="enabled-field">
                <input v-model="draft.enabled" type="checkbox" :aria-label="`启用 ${row.name || '新干系人'}`" />
                <span>启用</span>
              </label>
              <label class="form-field form-field--full">
                <span class="form-label">备注</span>
                <textarea v-model="draft.note" class="cell-textarea" rows="3" aria-label="备注" />
              </label>
            </div>
            <div class="form-actions">
              <UiButton variant="primary" :loading="busyId === (row.id ?? 'new')" data-testid="stakeholder-save-btn" @click="saveRow(row)">保存</UiButton>
              <UiButton variant="secondary" data-testid="stakeholder-cancel-btn" @click="cancelEdit(row)">取消</UiButton>
            </div>
          </form>
        </li>
      </ul>
    </div>

    <UiDialog v-model:open="deleteOpen" title="确认删除干系人" variant="alert">
      <p class="dialog-fact">删除干系人「{{ deleteTarget?.name }}」？</p>
      <template #footer>
        <UiButton size="sm" variant="secondary" @click="deleteOpen = false">取消</UiButton>
        <UiButton size="sm" variant="danger" :loading="busyId === deleteTarget?.id" @click="confirmDelete">删除</UiButton>
      </template>
    </UiDialog>
  </section>
</template>

<style scoped>
.tab-panel { display: flex; flex-direction: column; gap: var(--space-6); font-size: 14px; line-height: 1.6; }
.panel-head-row { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: var(--space-4); }
.panel-title { margin: 0; font-size: var(--fs-lg); color: var(--ink); }
.search-row { display: flex; align-items: center; }
.search-input {
  width: 280px;
  max-width: 100%;
  min-width: 0;
  box-sizing: border-box;
  height: 40px;
  padding: 0 12px;
  border: 1px solid var(--line-strong);
  border-radius: var(--radius-sm);
  background: var(--surface);
  color: var(--text);
  font-size: 14px;
}
.list-wrap { padding: 0 var(--space-6); }
.st-list { list-style: none; margin: 0; padding: 0; }
.st-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-6);
  padding: var(--space-6) 0;
  border-bottom: 1px solid var(--line);
}
.st-row:last-child { border-bottom: none; }
.st-row.is-editing { display: block; }

.row-info { flex: 1 1 280px; min-width: 0; color: var(--text); font-size: 14px; line-height: 1.6; overflow-wrap: anywhere; }
.row-head { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-4); }
.row-name { font-weight: 600; color: var(--ink); overflow-wrap: anywhere; }
.row-meta { display: flex; flex-direction: column; gap: var(--space-2); margin-top: var(--space-4); }
.meta-line { margin: 0; display: grid; grid-template-columns: 2em minmax(0, 1fr); gap: var(--space-2); font-size: 14px; line-height: 1.6; }
.meta-label { color: var(--secondary); }
.meta-value { min-width: 0; overflow-wrap: anywhere; white-space: pre-wrap; }

.row-actions { display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: var(--space-4); }

.row-form { display: flex; flex-direction: column; gap: var(--space-6); }
.form-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 240px), 1fr)); gap: var(--space-6); }
.form-field { display: flex; flex-direction: column; gap: var(--space-4); min-width: 0; font-size: 14px; }
.form-field--full { grid-column: 1 / -1; }
.form-label { color: var(--secondary); font-size: 14px; }
.enabled-field { display: flex; align-items: center; gap: var(--space-4); font-size: 14px; color: var(--text); min-height: 40px; align-self: end; }
.enabled-field input { width: 16px; height: 16px; margin: 0; accent-color: var(--primary); }

.cell-input {
  width: 100%;
  min-width: 0;
  box-sizing: border-box;
  height: 40px;
  padding: 0 12px;
  border: 1px solid var(--line-strong);
  border-radius: var(--radius-sm);
  background: var(--surface);
  color: var(--text);
  font-size: 14px;
}
.cell-textarea {
  width: 100%;
  min-width: 0;
  box-sizing: border-box;
  padding: 8px 12px;
  border: 1px solid var(--line-strong);
  border-radius: var(--radius-sm);
  background: var(--surface);
  color: var(--text);
  font-family: inherit;
  font-size: 14px;
  line-height: 1.5;
  resize: vertical;
  overflow-wrap: anywhere;
}
.cell-input:focus-visible, .cell-textarea:focus-visible, .search-input:focus-visible {
  outline: 2px solid var(--focus-ring);
  outline-offset: 1px;
}
.form-actions { display: flex; flex-wrap: wrap; gap: var(--space-4); }

.tab-panel :deep(.ui-btn) { min-height: 40px; }

.error-banner { margin: 0; padding: var(--space-4); background: var(--danger-soft); color: var(--danger); border: 1px solid var(--danger); border-radius: var(--radius-sm); font-size: 14px; }
.status-text { margin: 0; font-size: 14px; color: var(--muted); }
.dialog-fact { margin: 0; font-size: var(--fs-sm); color: var(--text); }

@media (max-width: 640px) {
  .list-wrap { padding: 0 var(--space-4); }
  .row-info, .row-actions, .row-form { flex: 1 1 100%; }
  .row-actions, .form-actions { justify-content: flex-start; }
}
</style>
