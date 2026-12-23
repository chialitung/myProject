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

function addRow() {
  rows.value.unshift({ name: '', role: '', email: '', note: '', enabled: true });
}

async function saveRow(row: StakeholderRow, idx: number) {
  if (!row.name.trim()) {
    errorMsg.value = '缺少名称';
    return;
  }
  busyId.value = row.id ?? `new-${idx}`;
  errorMsg.value = '';
  try {
    const body = { name: row.name.trim(), role: row.role, email: row.email, note: row.note, enabled: row.enabled };
    if (row.id) {
      const rev = await freshWorkspaceRevision();
      await apiClient.patch(`/stakeholders/${row.id}`, body, { ifMatch: rev });
    } else {
      await apiClient.post('/stakeholders', body);
    }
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
  void saveReporter(reporterId.value === row.id ? null : row.id);
}

function askDelete(row: StakeholderRow) {
  if (!row.id) {
    rows.value = rows.value.filter((r) => r !== row);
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
      <UiButton size="sm" variant="primary" data-testid="stakeholder-add-btn" @click="addRow">新增干系人</UiButton>
    </div>
    <div class="search-row">
      <input v-model="search" type="search" class="search-input" placeholder="搜索姓名、角色、邮箱或备注" aria-label="搜索干系人" data-testid="stakeholder-search" />
    </div>
    <p v-if="errorMsg" class="error-banner" role="alert">{{ errorMsg }}</p>
    <p v-if="loading" class="status-text">加载中…</p>

    <UiEmptyState v-else-if="!rows.length" title="暂无干系人" action-label="新增干系人" @action="addRow" />
    <div v-else class="table-wrap surface-card">
      <table class="st-table">
        <thead><tr><th scope="col">姓名</th><th scope="col">角色</th><th scope="col">邮箱</th><th scope="col">备注</th><th scope="col">启用</th><th scope="col">操作</th></tr></thead>
        <tbody>
          <tr v-for="row in filteredRows" :key="row.id ?? `new-${rows.indexOf(row)}`">
            <td><input v-model="row.name" class="cell-input" aria-label="姓名" /></td>
            <td><input v-model="row.role" class="cell-input" aria-label="角色" /></td>
            <td><input v-model="row.email" type="email" class="cell-input" aria-label="邮箱" /></td>
            <td><input v-model="row.note" class="cell-input" aria-label="备注" /></td>
            <td><input v-model="row.enabled" type="checkbox" :aria-label="`启用 ${row.name || rows.indexOf(row)}`" /></td>
            <td class="row-actions">
              <UiButton size="sm" variant="secondary" :loading="busyId === (row.id ?? `new-${rows.indexOf(row)}`)" data-testid="stakeholder-save-btn" @click="saveRow(row, rows.indexOf(row))">保存</UiButton>
              <UiButton size="sm" variant="ghost" data-testid="stakeholder-delete-btn" @click="askDelete(row)">删除</UiButton>
              <template v-if="row.id">
                <UiButton
                  size="sm"
                  variant="ghost"
                  :loading="reporterBusy"
                  :data-testid="`stakeholder-set-reporter-${row.id}`"
                  @click="onSetReporter(row)"
                >设为汇报人</UiButton>
                <UiButton
                  v-if="reporterId === row.id"
                  size="sm"
                  variant="ghost"
                  :data-testid="`stakeholder-clear-reporter-${row.id}`"
                  @click="saveReporter(null)"
                >取消指定</UiButton>
                <UiBadge v-if="currentReporterId === row.id" variant="primary" :data-testid="`stakeholder-reporter-badge-${row.id}`">每周汇报人</UiBadge>
              </template>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <UiDialog v-model:open="deleteOpen" title="确认删除干系人" width="380px">
      <p class="dialog-fact">删除干系人「{{ deleteTarget?.name }}」？</p>
      <template #footer>
        <UiButton size="sm" variant="secondary" @click="deleteOpen = false">取消</UiButton>
        <UiButton size="sm" variant="danger" :loading="busyId === deleteTarget?.id" @click="confirmDelete">删除</UiButton>
      </template>
    </UiDialog>
  </section>
</template>

<style scoped>
.tab-panel { display: flex; flex-direction: column; gap: var(--space-3); }
.panel-head-row { display: flex; align-items: center; justify-content: space-between; }
.panel-title { margin: 0; font-size: var(--fs-lg); color: var(--ink); }
.search-row { display: flex; align-items: center; }
.search-input { width: 280px; max-width: 100%; height: 36px; padding: 0 12px; border: 1px solid var(--line-strong); border-radius: 8px; background: #fff; color: var(--text); font-size: 14px; }
.table-wrap { overflow-x: auto; padding: var(--space-2); }
.st-table { width: 100%; border-collapse: collapse; font-size: var(--fs-xs); }
.st-table th { text-align: left; padding: var(--space-2); color: var(--secondary); border-bottom: 1px solid var(--line); }
.st-table td { padding: var(--space-2); border-bottom: 1px solid var(--line); vertical-align: middle; }
.cell-input { width: 100%; min-width: 80px; box-sizing: border-box; height: 36px; padding: 0 10px; border: 1px solid var(--line-strong); border-radius: 8px; background: #fff; color: var(--text); font-size: 14px; }
.row-actions { white-space: nowrap; display: flex; gap: var(--space-2); align-items: center; flex-wrap: wrap; }
.error-banner { margin: 0; padding: var(--space-3); background: var(--danger-soft); color: var(--danger); border: 1px solid var(--danger); border-radius: var(--radius-sm); font-size: var(--fs-sm); }
.status-text { margin: 0; font-size: var(--fs-xs); color: var(--muted); }
.dialog-fact { margin: 0; font-size: var(--fs-sm); color: var(--text); }
</style>
