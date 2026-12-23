<script setup lang="ts">
import { onMounted, ref } from 'vue';
import { apiClient } from '../../api/client';
import { freshWorkspaceRevision } from '../../api/ai';
import { UiBadge, UiButton, UiDialog, UiEmptyState } from '../../components/ui';
import { useWorkspaceStore } from '../../stores/workspace';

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
    <p v-if="errorMsg" class="error-banner" role="alert">{{ errorMsg }}</p>
    <p v-if="loading" class="status-text">加载中…</p>

    <UiEmptyState v-else-if="!rows.length" title="暂无干系人" action-label="新增干系人" @action="addRow" />
    <div v-else class="table-wrap surface-card">
      <table class="st-table">
        <thead><tr><th scope="col">姓名</th><th scope="col">角色</th><th scope="col">邮箱</th><th scope="col">备注</th><th scope="col">启用</th><th scope="col">操作</th></tr></thead>
        <tbody>
          <tr v-for="(row, idx) in rows" :key="row.id ?? `new-${idx}`">
            <td><input v-model="row.name" class="cell-input" aria-label="姓名" /></td>
            <td><input v-model="row.role" class="cell-input" aria-label="角色" /></td>
            <td><input v-model="row.email" type="email" class="cell-input" aria-label="邮箱" /></td>
            <td><input v-model="row.note" class="cell-input" aria-label="备注" /></td>
            <td><input v-model="row.enabled" type="checkbox" :aria-label="`启用 ${row.name || idx}`" /></td>
            <td class="row-actions">
              <UiButton size="sm" variant="secondary" :loading="busyId === (row.id ?? `new-${idx}`)" data-testid="stakeholder-save-btn" @click="saveRow(row, idx)">保存</UiButton>
              <UiButton size="sm" variant="ghost" data-testid="stakeholder-delete-btn" @click="askDelete(row)">删除</UiButton>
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
.table-wrap { overflow-x: auto; padding: var(--space-2); }
.st-table { width: 100%; border-collapse: collapse; font-size: var(--fs-xs); }
.st-table th { text-align: left; padding: var(--space-2); color: var(--secondary); border-bottom: 1px solid var(--line); }
.st-table td { padding: var(--space-2); border-bottom: 1px solid var(--line); vertical-align: middle; }
.cell-input { width: 100%; min-width: 80px; box-sizing: border-box; height: 36px; padding: 0 10px; border: 1px solid var(--line-strong); border-radius: 8px; background: #fff; color: var(--text); font-size: 14px; }
.row-actions { white-space: nowrap; display: flex; gap: var(--space-2); }
.error-banner { margin: 0; padding: var(--space-3); background: var(--danger-soft); color: var(--danger); border: 1px solid var(--danger); border-radius: var(--radius-sm); font-size: var(--fs-sm); }
.status-text { margin: 0; font-size: var(--fs-xs); color: var(--muted); }
.dialog-fact { margin: 0; font-size: var(--fs-sm); color: var(--text); }
</style>
