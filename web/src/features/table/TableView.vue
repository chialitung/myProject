<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { useVirtualizer } from '@tanstack/vue-virtual';
import { fetchRecords, getWorkspaceRevision, runCommands, updateRecord, type ListRecordsParams } from '../../api/modules';
import type { RecordSummary } from '../../api/types';
import { useToast } from '../../composables/useToast';
import { useDrawerStack } from '../../components/layout/useDrawerStack';
import CompletionDialog from '../../components/record/CompletionDialog.vue';
import { UiButton, UiSkeleton, UiSwitch } from '../../components/ui';
import { openCreateDialog } from '../records/createBus';
import { isRecordDone, KIND_LABELS, STATUS_LABELS, statusesForKind } from '../records/format';
import { cacheRecordSummaries, notifyRecordsChanged, onRecordsChanged } from '../records/recordCache';
import { useCompletionDialog } from '../records/useCompletionDialog';
import { applyViewExtras, loadSavedViewLayout, registerViewExtras, unregisterViewExtras } from '../views/viewExtras';
import {
  moveColumnKey,
  COLUMN_STORAGE_KEY,
  loadColumnConfig,
  normalizeColumnConfig,
  replaceRowByKey,
  saveColumnConfig,
  TABLE_COLUMNS,
  type ColumnConfigItem,
  type TableColumnDef,
} from './columnConfig';
import {
  defaultTableFilters,
  filtersToApiParams,
  mergeTableQuery,
  parseTableQuery,
  serializeTableQuery,
  type TableFilterState,
} from './filterCodec';

const route = useRoute();
const router = useRouter();
const toast = useToast();
const { push } = useDrawerStack();
const workspaceModules = shallowRef<Array<{ id: number; name: string; stages?: Array<{ id: number; name: string; module_id: number }> }>>([]);

import { useWorkspaceStore } from '../../stores/workspace';
const wsStore = useWorkspaceStore();
watch(
  () => wsStore.modules,
  (mods) => { workspaceModules.value = mods as typeof workspaceModules.value; },
  { immediate: true, deep: false },
);

const items = shallowRef<RecordSummary[]>([]);
const totalCount = ref<number | null>(null);
const nextCursor = ref<string | null>(null);
const hasMore = ref(false);
const loading = ref(false);
const loadingMore = ref(false);
const loadingAll = ref(false);
const errorText = ref('');
const rowErrors = ref<Record<string, string>>({});
const compactRows = ref(true);
const scrollRef = ref<HTMLElement | null>(null);
const selectedKeys = ref<Set<string>>(new Set());
const batchStatus = ref('');
const batchOwner = ref('');
const batchConfirmOpen = ref(false);
const batchRunning = ref(false);
const batchDeleteError = ref('');

const filters = computed<TableFilterState>(() => parseTableQuery(route.query));
const localQ = ref(filters.value.q);
const localOwner = ref(filters.value.owner);
let qTimer: ReturnType<typeof setTimeout> | null = null;
let ownerTimer: ReturnType<typeof setTimeout> | null = null;

function syncLocalInputs() {
  localQ.value = filters.value.q;
  localOwner.value = filters.value.owner;
}
watch(filters, () => syncLocalInputs());

function updateFilters(patch: Partial<TableFilterState>) {
  const next: TableFilterState = { ...filters.value, ...patch };
  void router.replace({ path: '/table', query: mergeTableQuery(route.query, next) });
}

watch(localQ, (val) => {
  if (val === filters.value.q) return;
  if (qTimer) clearTimeout(qTimer);
  qTimer = setTimeout(() => updateFilters({ q: val }), 180);
});
watch(localOwner, (val) => {
  if (val === filters.value.owner) return;
  if (ownerTimer) clearTimeout(ownerTimer);
  ownerTimer = setTimeout(() => updateFilters({ owner: val }), 220);
});

const columnConfig = ref<ColumnConfigItem[]>(loadColumnConfig());
watch(
  columnConfig,
  (cfg) => saveColumnConfig(cfg),
  { deep: true },
);

const visibleColumns = computed<TableColumnDef[]>(() => {
  const out: TableColumnDef[] = [];
  for (const c of columnConfig.value) {
    if (!c.visible) continue;
    const def = TABLE_COLUMNS.find((d) => d.key === c.key);
    if (def) out.push({ ...def, defaultWidth: c.width });
  }
  return out;
});

const configPanelOpen = ref(false);

const extrasHandler = {
  getConfig: () => ({ columns: columnConfig.value }),
  applyConfig: (cfg: Record<string, unknown>) => {
    if (Array.isArray(cfg.columns)) columnConfig.value = normalizeColumnConfig(cfg.columns);
  },
};

function rowHeightPx() {
  return compactRows.value ? 40 : 48;
}

const virtualizer = useVirtualizer(
  computed(() => ({
    count: items.value.length,
    getScrollElement: () => scrollRef.value,
    estimateSize: () => rowHeightPx(),
    overscan: 10,
  })),
);
const virtualItems = computed(() => virtualizer.value.getVirtualItems());
const totalSize = computed(() => virtualizer.value.getTotalSize());
const totalTableWidth = computed(() => 40 + columnConfig.value.filter((c) => c.visible).reduce((sum, c) => sum + c.width, 0));

const CHECKBOX_W = 40;

function colLeftOffset(index: number): number {
  let left = CHECKBOX_W;
  for (let i = 0; i < index; i++) left += visibleColumns.value[i]?.defaultWidth ?? 100;
  return left;
}

function cellStyle(col: TableColumnDef, index: number): Record<string, string | number> {
  const isFirst = index === 0;
  return {
    width: `${col.defaultWidth}px`,
    flexShrink: '0',
    ...(isFirst ? { position: 'sticky', left: `${CHECKBOX_W}px`, zIndex: 6 } : {}),
  };
}

function sumFacets(facets: Record<string, Record<string, number>> | undefined): number | null {
  const status = facets?.status;
  if (!status) return null;
  return Object.values(status).reduce((a, b) => a + (Number(b) || 0), 0);
}

let reloadSeq = 0;

async function reloadFirstPage() {
  const seq = ++reloadSeq;
  loading.value = true;
  errorText.value = '';
  try {
    const params: ListRecordsParams = {
      ...filtersToApiParams(filters.value),
      limit: 200,
      cursor: undefined,
      include_facets: true,
    };
    const res = await fetchRecords(params);
    if (seq !== reloadSeq) return;
    items.value = res.data.items ?? [];
    cacheRecordSummaries(items.value, res.revision ?? 0);
    nextCursor.value = res.data.page?.next_cursor ?? null;
    hasMore.value = Boolean(res.data.page?.has_more);
    const fcTotal = sumFacets(res.data.facets as Record<string, Record<string, number>>);
    totalCount.value = fcTotal ?? items.value.length;
    selectedKeys.value = new Set();
  } catch (err) {
    if (seq !== reloadSeq) return;
    errorText.value = (err as Error)?.message || '表格加载失败';
    items.value = [];
    totalCount.value = 0;
    hasMore.value = false;
  } finally {
    if (seq === reloadSeq) loading.value = false;
  }
}

async function loadMore(): Promise<boolean> {
  if (!hasMore.value || loadingMore.value || !nextCursor.value) return false;
  loadingMore.value = true;
  try {
    const params: ListRecordsParams = {
      ...filtersToApiParams(filters.value),
      limit: 200,
      cursor: nextCursor.value,
      include_facets: false,
    };
    const res = await fetchRecords(params);
    const incoming = res.data.items ?? [];
    const seen = new Set(items.value.map((i) => `${i.kind}:${i.id}`));
    const fresh = incoming.filter((i) => !seen.has(`${i.kind}:${i.id}`));
    items.value = [...items.value, ...fresh];
    cacheRecordSummaries(fresh, res.revision ?? 0);
    nextCursor.value = res.data.page?.next_cursor ?? null;
    hasMore.value = Boolean(res.data.page?.has_more);
    return fresh.length > 0;
  } catch (err) {
    toast.error((err as Error)?.message || '加载失败', undefined, () => void loadMore());
    return false;
  } finally {
    loadingMore.value = false;
  }
}

async function loadAll(maxCount = 2000) {
  if (loadingAll.value) return;
  loadingAll.value = true;
  try {
    while (hasMore.value && items.value.length < maxCount) {
      const progressed = await loadMore();
      if (!progressed) break;
    }
    if (!hasMore.value) totalCount.value = items.value.length;
  } finally {
    loadingAll.value = false;
  }
}

watch(
  () => {
    const { rec: _rec, view: _view, create: _create, ...rest } = route.query;
    return JSON.stringify(rest);
  },
  () => { void reloadFirstPage(); },
);

watch(
  () => route.query.view,
  async (viewId) => {
    if (typeof viewId !== 'string' || !viewId) return;
    const cfg = await loadSavedViewLayout(viewId);
    if (cfg) applyViewExtras('table', cfg);
  },
  { immediate: true },
);

// Inline editing
const editingCell = ref<string | null>(null);
const editDraft = ref<string>('');
let prevRowSnapshot: RecordSummary | null = null;
let editingKeyForBlur = '';

const { completionState, requestCompletion, submitCompletion } = useCompletionDialog();

function openRecord(row: RecordSummary) {
  void push(`${row.kind}:${row.id}`);
}

function displayValue(row: RecordSummary, col: TableColumnDef): string {
  if (col.key === 'kind') return KIND_LABELS[row.kind] ?? row.kind;
  if (col.key === 'status') return STATUS_LABELS[row.status] ?? row.status;
  if (col.key === 'module_id') {
    return row.module_name || workspaceModules.value.find((m) => m.id === row.module_id)?.name || (row.module_id ? `#${row.module_id}` : '—');
  }
  if (col.key === 'stage_id') {
    if (row.stage_name) return row.stage_name;
    for (const m of workspaceModules.value) {
      const st = m.stages?.find((s) => s.id === row.stage_id);
      if (st) return st.name;
    }
    return row.stage_id ? `#${row.stage_id}` : '—';
  }
  if (col.key === 'title') return row.title || '';
  if (col.key === 'id') return String(row.id);
  const raw = row[col.key as keyof RecordSummary];
  if (raw === null || raw === undefined || raw === '') return '—';
  return String(raw);
}

function optionsForColumn(col: TableColumnDef, row: RecordSummary): Array<{ value: string | number; label: string }> {
  if (col.key === 'status') return statusesForKind(row.kind).map((s) => ({ value: s, label: STATUS_LABELS[s] }));
  if (col.key === 'module_id') {
    return [{ value: '', label: '未指定' }, ...workspaceModules.value.map((m) => ({ value: m.id, label: m.name }))];
  }
  if (col.key === 'stage_id') {
    const mod = workspaceModules.value.find((m) => m.id === row.module_id);
    const stages = mod?.stages ?? [];
    return [{ value: '', label: '请选择' }, ...stages.map((s) => ({ value: s.id, label: s.name }))];
  }
  return [];
}

function startCellEdit(row: RecordSummary, col: TableColumnDef) {
  if (!col.editable || !col.field) return;
  const key = `${row.kind}:${row.id}`;
  const cellKey = `${key}|${col.key}`;
  if (editingCell.value === cellKey) return;
  prevRowSnapshot = { ...row };
  editingKeyForBlur = cellKey;
  let initial = row[col.field] ?? '';
  if (col.key === 'title') initial = row.title;
  if (col.key === 'owner') initial = row.owner ?? '';
  editDraft.value = initial === null ? '' : String(initial);
  editingCell.value = cellKey;
  void nextTick(() => {
    const el = document.querySelector<HTMLElement>(`.cell-editor[data-cell-key="${CSS.escape(cellKey)}"]`);
    el?.focus();
    if (el instanceof HTMLInputElement) el.select();
  });
}

function cancelCellEdit() {
  if (editingCell.value && prevRowSnapshot) {
    items.value = replaceRowByKey(items.value, prevRowSnapshot);
  }
  editingCell.value = null;
  prevRowSnapshot = null;
}

function onCellBlur(row: RecordSummary, col: TableColumnDef) {
  const cellKey = `${row.kind}:${row.id}|${col.key}`;
  if (editingCell.value !== cellKey || editingKeyForBlur !== cellKey) return;
  void commitCellEdit(row, col);
}

async function commitCellEdit(row: RecordSummary, col: TableColumnDef) {
  const cellKey = `${row.kind}:${row.id}|${col.key}`;
  if (editingCell.value !== cellKey) return;
  editingKeyForBlur = '';
  editingCell.value = null;
  const beforeRow = prevRowSnapshot ?? row;
  prevRowSnapshot = null;
  if (!col.field) return;

  let nextValue: unknown = editDraft.value;
  if (['module_id', 'stage_id'].includes(col.field)) {
    nextValue = editDraft.value ? Number(editDraft.value) : null;
  }

  const changes: Record<string, unknown> = { [col.field]: nextValue };
  if (col.key === 'stage_id' && nextValue) {
    for (const m of workspaceModules.value) {
      if (m.stages?.some((s) => s.id === Number(nextValue))) {
        changes.module_id = m.id;
        break;
      }
    }
  }

  if (col.field === 'status' && nextValue === 'done' && (row.kind === 'task' || row.kind === 'agenda')) {
    requestCompletion(row, {}, (updated) => {
      items.value = replaceRowByKey(items.value, updated);
    });
    return;
  }

  const optimistic: RecordSummary = { ...row, ...changes } as RecordSummary;
  if (col.key === 'module_id') {
    optimistic.module_name = workspaceModules.value.find((m) => m.id === nextValue)?.name ?? null;
    optimistic.stage_id = row.module_id !== nextValue ? null : optimistic.stage_id;
    optimistic.stage_name = row.module_id !== nextValue ? null : optimistic.stage_name;
  }
  if (col.key === 'stage_id') {
    for (const m of workspaceModules.value) {
      const st = m.stages?.find((s) => s.id === nextValue);
      if (st) { optimistic.stage_name = st.name; optimistic.module_name = m.name; }
    }
  }
  items.value = replaceRowByKey(items.value, optimistic);

  try {
    const res = await updateRecord(row.kind, row.id, changes, { ifMatch: getWorkspaceRevision() });
    const saved = res.data.item;
    items.value = replaceRowByKey(items.value, saved);
    notifyRecordsChanged({ upserts: [saved], workspaceRevision: res.revision ?? undefined, source: 'inline-edit' });
  } catch (err) {
    const t0 = performance.now();
    items.value = replaceRowByKey(items.value, beforeRow);
    void nextTick(() => {
      (window as unknown as Record<string, unknown>).__lastInlineRollbackMs = performance.now() - t0;
    });
    const message = (err as Error)?.message || '保存失败';
    rowErrors.value = { ...rowErrors.value, [`${row.kind}:${row.id}`]: message };
    setTimeout(() => {
      const next = { ...rowErrors.value };
      delete next[`${row.kind}:${row.id}`];
      rowErrors.value = next;
    }, 3000);
  }
}

// Column config ops
function toggleColumn(key: string) {
  columnConfig.value = columnConfig.value.map((c) => (c.key === key ? { ...c, visible: !c.visible } : c));
}

function adjustColumnWidth(key: string, delta: number) {
  columnConfig.value = columnConfig.value.map((c) => (c.key === key ? { ...c, width: Math.min(520, Math.max(80, c.width + delta)) } : c));
}

function moveColumn(index: number, delta: number) {
  columnConfig.value = moveColumnKey(columnConfig.value, index, delta);
}

function resetColumns() {
  try { localStorage.removeItem(COLUMN_STORAGE_KEY); } catch { /* ignore */ }
  columnConfig.value = loadColumnConfig({ getItem: () => null });
}

function startResize(event: PointerEvent, key: string) {
  event.preventDefault();
  event.stopPropagation();
  const startX = event.clientX;
  const startW = columnConfig.value.find((c) => c.key === key)?.width ?? 120;
  const onMove = (ev: PointerEvent) => {
    const w = Math.min(520, Math.max(80, startW + ev.clientX - startX));
    columnConfig.value = columnConfig.value.map((c) => (c.key === key ? { ...c, width: w } : c));
  };
  const onUp = () => {
    window.removeEventListener('pointermove', onMove);
    window.removeEventListener('pointerup', onUp);
  };
  window.addEventListener('pointermove', onMove);
  window.addEventListener('pointerup', onUp);
}

// Selection & batch
function toggleSelect(row: RecordSummary, checked: boolean) {
  const next = new Set(selectedKeys.value);
  const key = `${row.kind}:${row.id}`;
  if (checked) next.add(key); else next.delete(key);
  selectedKeys.value = next;
}

function toggleSelectAll(checked: boolean) {
  selectedKeys.value = checked ? new Set(items.value.map((r) => `${r.kind}:${r.id}`)) : new Set();
}

const allLoadedSelected = computed(() => items.value.length > 0 && items.value.every((r) => selectedKeys.value.has(`${r.kind}:${r.id}`)));

const selectedRows = computed(() => items.value.filter((r) => selectedKeys.value.has(`${r.kind}:${r.id}`)));

async function executeBatchUpdate(rows: RecordSummary[], ops: Parameters<typeof runCommands>[0]) {
  if (!rows.length || batchRunning.value) return;
  batchRunning.value = true;
  try {
    const res = await runCommands(ops, { ifMatch: getWorkspaceRevision() });
    const results = res.data.results || [];
    let next = items.value;
    const errorsNext = { ...rowErrors.value };
    let okCount = 0;
    results.forEach((entry, idx) => {
      const item = ((entry.result as { item?: RecordSummary } | undefined)?.item) ?? undefined;
      if (item) {
        next = replaceRowByKey(next, item);
        okCount += 1;
      } else {
        errorsNext[`${rows[idx].kind}:${rows[idx].id}`] = '未成功更新';
      }
    });
    items.value = next;
    rowErrors.value = errorsNext;
    selectedKeys.value = new Set();
    toast.success(`已更新 ${okCount} 条记录`, 2200);
  } catch (err) {
    toast.error(`批量修改失败：${(err as Error)?.message || '已回滚'}`, undefined, () => void executeBatchUpdate(rows, ops));
  } finally {
    batchRunning.value = false;
  }
}

async function batchUpdate(field: string, value: unknown) {
  const rows = selectedRows.value.map((r) => ({ ...r }));
  if (!rows.length || batchRunning.value) return;
  const ops: Parameters<typeof runCommands>[0] = rows.map((r) => ({ op: 'update' as const, type: r.kind, id: r.id, data: { [field]: value } }));
  await executeBatchUpdate(rows, ops);
}

function applyBatchStatus() {
  const s = batchStatus.value;
  if (!s) return;
  const first = selectedRows.value[0];
  if (s === 'done' && first && (first.kind === 'task' || first.kind === 'agenda') && selectedRows.value.length === 1) {
    requestCompletion(first, {}, (updated) => {
      items.value = replaceRowByKey(items.value, updated);
      selectedKeys.value = new Set();
    });
    return;
  }
  void batchUpdate('status', s);
}

async function confirmBatchDelete() {
  const rows = selectedRows.value.map((r) => ({ ...r }));
  if (!rows.length || batchRunning.value) return;
  batchRunning.value = true;
  batchDeleteError.value = '';
  try {
    await runCommands(rows.map((r) => ({ op: 'delete' as const, type: r.kind, id: r.id })), { ifMatch: getWorkspaceRevision() });
    const removed = new Set(rows.map((r) => `${r.kind}:${r.id}`));
    items.value = items.value.filter((r) => !removed.has(`${r.kind}:${r.id}`));
    if (totalCount.value !== null) totalCount.value = Math.max(0, totalCount.value - rows.length);
    notifyRecordsChanged({ deletedKeys: Array.from(removed) });
    selectedKeys.value = new Set();
    batchConfirmOpen.value = false;
    toast.success(`已删除 ${rows.length} 条记录`, 2200);
  } catch (err) {
    const msg = (err as Error)?.message || '批量删除失败';
    batchDeleteError.value = msg;
    toast.error(msg);
  } finally {
    batchRunning.value = false;
  }
}

const stopRecordSync = onRecordsChanged((event) => {
  if (event.source === 'inline-edit') return;
  if (event.deletedKeys?.length) {
    const del = new Set(event.deletedKeys);
    items.value = items.value.filter((r) => !del.has(`${r.kind}:${r.id}`));
  }
  for (const up of event.upserts ?? []) {
    const idx = items.value.findIndex((r) => r.id === up.id && r.kind === up.kind);
    if (idx >= 0) {
      items.value = replaceRowByKey(items.value, { ...items.value[idx], ...up });
    }
  }
});

onMounted(() => {
  registerViewExtras('table', extrasHandler);
  void reloadFirstPage();
});

onBeforeUnmount(() => {
  stopRecordSync();
  unregisterViewExtras('table', extrasHandler);
  if (qTimer) clearTimeout(qTimer);
  if (ownerTimer) clearTimeout(ownerTimer);
});
</script>

<template>
  <div class="table-view" data-testid="table-view" data-view-root="table" :data-loading="loading ? 'true' : 'false'">
    <div class="table-topbar">
      <div class="table-title-row">
        <h1 class="view-title">表格</h1>
        <div class="table-counts" data-testid="table-counts">
          <span class="total-text tabular" data-testid="table-total-count">{{ totalCount ?? '—' }}</span>
          <span class="loaded-text tabular">（已加载 {{ items.length }} 条）</span>
        </div>
        <div class="table-actions">
          <UiButton size="sm" variant="secondary" data-testid="col-config-btn" @click="configPanelOpen = !configPanelOpen">列设置</UiButton>
          <UiSwitch v-model="compactRows" label="紧凑行高" />
          <UiButton size="sm" variant="secondary" :loading="loadingMore" data-testid="table-load-more" :disabled="!hasMore" @click="loadMore">加载更多</UiButton>
          <UiButton size="sm" variant="secondary" :loading="loadingAll" data-testid="table-load-all" :disabled="!hasMore && items.length > 0" @click="loadAll(2000)">加载全部当前筛选（最多 2000 条）</UiButton>
          <UiButton size="sm" variant="primary" data-testid="table-new-btn" @click="openCreateDialog('task')">新建</UiButton>
        </div>
      </div>

      <div class="filter-bar" data-testid="table-filter-bar">
        <select class="f-select" aria-label="记录类型筛选" data-testid="filter-kind" :value="filters.kind" @change="updateFilters({ kind: ($event.target as HTMLSelectElement).value })">
          <option value="">全部类型</option>
          <option value="task">工作项</option>
          <option value="risk">风险</option>
          <option value="agenda">事项</option>
        </select>
        <input class="f-input" type="text" aria-label="状态筛选" data-testid="filter-status" placeholder="状态如 doing" :value="filters.status" @input="updateFilters({ status: ($event.target as HTMLInputElement).value })" />
        <select class="f-select" aria-label="模块筛选" data-testid="filter-module" :value="filters.module_id ?? ''" @change="updateFilters({ module_id: ($event.target as HTMLSelectElement).value ? Number(($event.target as HTMLSelectElement).value) : null, stage_id: null })">
          <option value="">全部模块</option>
          <option v-for="m in workspaceModules" :key="m.id" :value="m.id">{{ m.name }}</option>
        </select>
        <input v-model="localQ" class="f-input f-q" type="search" aria-label="关键词筛选" data-testid="table-filter-q" placeholder="搜索标题或内容" />
        <input v-model="localOwner" class="f-input" type="text" aria-label="负责人筛选" data-testid="filter-owner" placeholder="负责人" />
        <input class="f-input date" type="date" aria-label="截止从" data-testid="filter-date-from" :value="filters.date_from" @change="updateFilters({ date_from: ($event.target as HTMLInputElement).value })" />
        <input class="f-input date" type="date" aria-label="截止至" data-testid="filter-date-to" :value="filters.date_to" @change="updateFilters({ date_to: ($event.target as HTMLInputElement).value })" />
        <select class="f-select" aria-label="排序字段" data-testid="filter-sort" :value="filters.sort" @change="updateFilters({ sort: ($event.target as HTMLSelectElement).value })">
          <option value="order_no">按顺序</option>
          <option value="due_date">按截止日</option>
          <option value="title">按标题</option>
          <option value="updated_at">按更新时间</option>
          <option value="plan_start">按计划开始</option>
          <option value="created_at">按创建日期</option>
          <option value="status">按状态</option>
        </select>
        <button type="button" class="sort-dir-btn" :aria-label="filters.order === 'asc' ? '升序' : '降序'" data-testid="filter-order" @click="updateFilters({ order: filters.order === 'asc' ? 'desc' : 'asc' })">
          {{ filters.order === 'asc' ? '↑' : '↓' }}
        </button>
        <button v-if="filters.overdue" type="button" class="filter-chip" data-testid="filter-chip-overdue" title="点击移除逾期筛选" @click="updateFilters({ overdue: false, date_to: '', kind: '', status: '' })">
          逾期 ×
        </button>
        <button type="button" class="reset-link" @click="router.replace({ path: '/table', query: mergeTableQuery(route.query, defaultTableFilters()) })">重置筛选</button>
      </div>
    </div>

    <div v-if="configPanelOpen" class="col-config-panel surface-card" data-testid="col-config-panel">
      <div v-for="(c, index) in columnConfig" :key="c.key" class="col-cfg-row" :data-cfg-key="c.key">
        <label class="col-cfg-check">
          <input type="checkbox" :checked="c.visible" :data-testid="`col-visible-${c.key}`" @change="toggleColumn(c.key)" />
          <span>{{ TABLE_COLUMNS.find((d) => d.key === c.key)?.label || c.key }}</span>
        </label>
        <div class="col-cfg-ops">
          <button type="button" :aria-label="`调窄 ${c.key}`" :data-testid="`col-narrow-${c.key}`" @click="adjustColumnWidth(c.key, -20)">−</button>
          <span class="tabular col-w">{{ c.width }}</span>
          <button type="button" :aria-label="`调宽 ${c.key}`" :data-testid="`col-widen-${c.key}`" @click="adjustColumnWidth(c.key, 20)">+</button>
          <button type="button" :aria-label="`上移 ${c.key}`" :data-testid="`col-up-${c.key}`" :disabled="index === 0" @click="moveColumn(index, -1)">↑</button>
          <button type="button" :aria-label="`下移 ${c.key}`" :data-testid="`col-down-${c.key}`" :disabled="index === columnConfig.length - 1" @click="moveColumn(index, 1)">↓</button>
        </div>
      </div>
      <UiButton size="sm" variant="ghost" @click="resetColumns">恢复默认列</UiButton>
    </div>

    <p v-if="errorText" class="table-error" role="alert">{{ errorText }}</p>

    <div ref="scrollRef" class="table-scroll surface-card" role="table" aria-label="记录表格" data-testid="table-scroll">
      <div class="vt-header" role="row" :style="{ width: `${totalTableWidth}px` }">
        <div class="vt-th checkbox-cell" role="columnheader" style="left: 0px; width: 40px">
          <input type="checkbox" aria-label="全选已加载" :checked="allLoadedSelected" data-testid="select-all-checkbox" @change="toggleSelectAll(($event.target as HTMLInputElement).checked)" />
        </div>
        <div
          v-for="(col, index) in visibleColumns"
          :key="col.key"
          class="vt-th"
          :class="{ 'is-frozen': index === 0 }"
          :style="{ width: `${col.defaultWidth}px`, ...(index === 0 ? { position: 'sticky', left: `${CHECKBOX_W}px` } : {}) }"
          role="columnheader"
          :data-header-key="col.key"
        >
          <button v-if="TABLE_COLUMNS.find((d) => d.key === col.key)?.field" type="button" class="th-sort-btn" @click="updateFilters({ sort: col.field!, order: filters.sort === col.field && filters.order === 'asc' ? 'desc' : 'asc' })">
            {{ col.label }}<span v-if="filters.sort === col.field" class="sort-arrow">{{ filters.order === 'asc' ? '↑' : '↓' }}</span>
          </button>
          <span v-else>{{ col.label }}</span>
          <span class="col-resize-handle" aria-hidden="true" @pointerdown="startResize($event, col.key)" />
        </div>
      </div>

      <div class="vt-body" role="rowgroup" :style="{ height: `${totalSize}px`, width: `${totalTableWidth}px` }" data-testid="table-body">
        <UiSkeleton v-if="loading && !items.length" :lines="8" class="table-skeleton" />
        <div
          v-for="vRow in virtualItems"
          :key="`${items[vRow.index].kind}:${items[vRow.index].id}`"
          role="row"
          class="vt-row"
          :data-row-key="`${items[vRow.index].kind}:${items[vRow.index].id}`"
          :data-row-id="items[vRow.index].id"
          :class="{ 'is-selected': selectedKeys.has(`${items[vRow.index].kind}:${items[vRow.index].id}`) }"
          :style="{ position: 'absolute', top: '0px', left: '0px', height: `${rowHeightPx()}px`, width: `${totalTableWidth}px`, transform: `translateY(${vRow.start}px)` }"
        >
          <div class="vt-cell checkbox-cell" :style="{ width: '40px', left: '0px' }" role="cell">
            <input
              type="checkbox"
              :aria-label="`选择 ${items[vRow.index].title}`"
              :checked="selectedKeys.has(`${items[vRow.index].kind}:${items[vRow.index].id}`)"
              @change="toggleSelect(items[vRow.index], ($event.target as HTMLInputElement).checked)"
            />
          </div>
          <div
            v-for="(col, ci) in visibleColumns"
            :key="col.key"
            class="vt-cell"
            :data-col-key="col.key"
            :style="cellStyle(col, ci)"
            role="cell"
            @dblclick="startCellEdit(items[vRow.index], col)"
          >
            <template v-if="editingCell === `${items[vRow.index].kind}:${items[vRow.index].id}|${col.key}`">
              <select
                v-if="col.editType === 'select'"
                :value="editDraft"
                class="cell-editor"
                :data-cell-key="editingCell || undefined"
                @change="editDraft = ($event.target as HTMLSelectElement).value; commitCellEdit(items[vRow.index], col)"
                @keydown.esc.prevent="cancelCellEdit"
                @keydown.enter.prevent="commitCellEdit(items[vRow.index], col)"
              >
                <option v-for="opt in optionsForColumn(col, items[vRow.index])" :key="String(opt.value)" :value="opt.value">{{ opt.label }}</option>
              </select>
              <input
                v-else
                v-model="editDraft"
                :type="col.editType === 'date' ? 'date' : 'text'"
                class="cell-editor"
                :data-cell-key="editingCell || undefined"
                @keydown.enter.prevent="commitCellEdit(items[vRow.index], col)"
                @keydown.esc.prevent="cancelCellEdit"
                @blur="onCellBlur(items[vRow.index], col)"
              />
            </template>
            <template v-else>
              <button
                type="button"
                class="cell-display"
                :class="{ 'title-link': col.key === 'title' }"
                :data-testid="col.key === 'title' ? 'cell-title' : undefined"
                @click="col.key === 'title' ? openRecord(items[vRow.index]) : undefined"
                @dblclick="startCellEdit(items[vRow.index], col)"
              >{{ displayValue(items[vRow.index], col) }}</button>
              <button
                v-if="col.editable"
                type="button"
                class="cell-edit-icon"
                :aria-label="`编辑${col.label} ${items[vRow.index].title}`"
                :data-testid="`edit-cell-${col.key}`"
                @click.stop="startCellEdit(items[vRow.index], col)"
              >✎</button>
            </template>
            <span v-if="col.key === 'title' && rowErrors[`${items[vRow.index].kind}:${items[vRow.index].id}`]" class="cell-error-overlay" role="alert">
              {{ rowErrors[`${items[vRow.index].kind}:${items[vRow.index].id}`] }}
            </span>
          </div>
        </div>
      </div>
    </div>

    <div v-if="selectedKeys.size" class="batch-bar glass-surface" data-testid="batch-bar">
      <span class="batch-count tabular">已选 {{ selectedKeys.size }} 项</span>
      <select v-model="batchStatus" class="batch-select" aria-label="批量目标状态" data-testid="batch-status-select">
        <option value="">选择状态</option>
        <option v-for="s in ['todo', 'doing', 'done', 'open', 'resolved', 'ignored']" :key="s" :value="s">{{ STATUS_LABELS[s] }}</option>
      </select>
      <UiButton size="sm" variant="secondary" :loading="batchRunning" data-testid="batch-apply-status" @click="applyBatchStatus">改状态</UiButton>
      <input v-model="batchOwner" type="text" class="batch-input" placeholder="负责人" aria-label="批量负责人" />
      <UiButton size="sm" variant="secondary" :loading="batchRunning" data-testid="batch-apply-owner" @click="batchOwner.trim() && batchUpdate('owner', batchOwner.trim())">改负责人</UiButton>
      <UiButton size="sm" variant="danger" data-testid="batch-delete-btn" @click="batchDeleteError = ''; batchConfirmOpen = true">删除</UiButton>
    </div>

    <CompletionDialog
      :open="completionState.open"
      :item="completionState.item"
      :on-submit="submitCompletion"
      @update:open="(v) => { completionState.open = v; }"
    />

    <div v-if="batchConfirmOpen" class="mini-confirm-overlay" @click.self="batchConfirmOpen = false">
      <div class="mini-confirm glass-surface" role="dialog" aria-modal="true" aria-label="批量删除确认">
        <p class="mc-title">删除已选的 {{ selectedKeys.size }} 条记录？</p>
        <p v-if="batchDeleteError" class="field-err" role="alert" data-testid="batch-delete-error">{{ batchDeleteError }}</p>
        <div class="mc-actions">
          <UiButton size="sm" variant="secondary" @click="batchConfirmOpen = false">取消</UiButton>
          <UiButton size="sm" variant="danger" :loading="batchRunning" data-testid="batch-delete-confirm" @click="confirmBatchDelete">确认删除</UiButton>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.table-view { display: flex; flex-direction: column; padding: var(--space-4) var(--space-6); gap: var(--space-3); position: relative; }
.table-topbar { display: flex; flex-direction: column; gap: var(--space-2); }
.table-title-row { display: flex; align-items: center; gap: var(--space-4); flex-wrap: wrap; }
.view-title { margin: 0; font-size: var(--fs-xl); color: var(--ink); font-weight: 600; }
.table-counts { font-size: var(--fs-sm); color: var(--secondary); }
.total-text { font-weight: 700; color: var(--ink); font-size: var(--fs-md); }
.table-actions { margin-left: auto; display: flex; align-items: center; gap: var(--space-2); flex-wrap: wrap; }
.filter-bar { display: flex; align-items: center; gap: var(--space-2); flex-wrap: wrap; }
.f-select, .f-input { height: 30px; border: 1px solid var(--line-strong); border-radius: var(--radius-sm); background-color: var(--surface); color: var(--text); font-size: var(--fs-xs); padding: 0 var(--space-2); }
.f-input { width: 110px; }
.f-q { width: 170px; }
.f-input.date { width: 132px; }
.sort-dir-btn { width: 30px; height: 30px; border: 1px solid var(--line); border-radius: var(--radius-sm); background-color: var(--surface); color: var(--text); }
.filter-chip { height: 26px; padding: 0 var(--space-2); border-radius: var(--radius-pill); border: 1px solid var(--danger); color: var(--danger); background-color: var(--danger-soft); font-size: var(--fs-xs); }
.reset-link { background: none; border: 0; color: var(--primary); font-size: var(--fs-xs); }
.col-config-panel { display: flex; flex-wrap: wrap; gap: var(--space-2) var(--space-4); padding: var(--space-3) var(--space-4); max-height: 200px; overflow-y: auto; }
.col-cfg-row { display: flex; align-items: center; gap: var(--space-3); font-size: var(--fs-xs); }
.col-cfg-check { display: flex; align-items: center; gap: var(--space-1); }
.col-cfg-ops { display: flex; align-items: center; gap: 2px; }
.col-cfg-ops button { width: 20px; height: 22px; border: 1px solid var(--line); background: var(--surface); border-radius: 3px; padding: 0; font-size: 11px; }
.col-w { min-width: 28px; text-align: center; color: var(--muted); }
.table-error { margin: 0; color: var(--danger); font-size: var(--fs-sm); }
.table-scroll { overflow: auto; position: relative; height: calc(100vh - 250px); min-height: 380px; }
.vt-header {
  position: sticky; top: 0; z-index: 30; display: flex; align-items: center; height: 36px;
  background-color: var(--surface-subtle, #F7FAFA); border-bottom: 1px solid var(--line);
}
.vt-th {
  position: relative; display: flex; align-items: center; height: 36px; padding: 0 var(--space-3);
  font-size: var(--fs-xs); font-weight: 600; color: var(--secondary); border-right: 1px solid var(--line);
  box-sizing: border-box; flex-shrink: 0; background-color: var(--surface-subtle, #F7FAFA);
}
.vt-th.checkbox-cell, .vt-cell.checkbox-cell { position: sticky; left: 0; z-index: 8; padding: 0; justify-content: center; }
.vt-th.is-frozen { z-index: 32; }
.th-sort-btn { border: 0; background: transparent; padding: 0; font-size: inherit; font-weight: inherit; color: inherit; }
.sort-arrow { margin-left: 4px; color: var(--primary); }
.col-resize-handle { position: absolute; right: -3px; top: 0; bottom: 0; width: 6px; cursor: col-resize; z-index: 2; }
.vt-body { position: relative; }
.table-skeleton { position: absolute; left: 60px; top: 12px; width: 500px; }
.vt-row { display: flex; align-items: center; border-bottom: 1px solid var(--line); background-color: var(--surface); }
.vt-row:hover .vt-cell { background-color: var(--accent-soft); }
.vt-row.is-selected .vt-cell { background-color: var(--accent-soft); }
.vt-cell {
  position: relative; display: flex; align-items: center; height: 100%; padding: 0 var(--space-3);
  font-size: var(--fs-sm); color: var(--text); border-right: 1px solid var(--line);
  box-sizing: border-box; overflow: hidden; background-color: var(--surface); white-space: nowrap;
}
.cell-display {
  border: 0; background: transparent; padding: 0; text-align: left; font-size: inherit; color: inherit;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap; flex: 1; height: 100%;
}
.cell-display.title-link { font-weight: 500; color: var(--ink); cursor: pointer; }
.cell-display.title-link:hover { color: var(--primary); }
.cell-edit-icon {
  opacity: 0; width: 22px; height: 22px; flex-shrink: 0; border: 0; border-radius: 4px;
  background: transparent; color: var(--secondary); font-size: 12px; cursor: pointer;
}
.vt-cell:hover .cell-edit-icon, .cell-edit-icon:focus-visible { opacity: 1; }
.cell-editor { width: 100%; height: 28px; border: 1px solid var(--primary); border-radius: 4px; font-size: var(--fs-sm); padding: 0 4px; background: var(--surface); color: var(--text); }
.cell-error-overlay {
  position: absolute; left: 4px; right: 4px; bottom: 1px; z-index: 20;
  background-color: var(--danger-soft); color: var(--danger); font-size: 11px;
  padding: 1px 6px; border-left: 3px solid var(--danger); border-radius: 3px;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap; pointer-events: none;
}
.batch-bar {
  position: fixed; bottom: 20px; left: 50%; transform: translateX(-45%); z-index: 900;
  display: flex; align-items: center; gap: var(--space-2); padding: var(--space-2) var(--space-4);
}
.batch-count { font-size: var(--fs-sm); font-weight: 600; color: var(--ink); margin-right: var(--space-2); }
.batch-select, .batch-input { height: 28px; border: 1px solid var(--line-strong); border-radius: var(--radius-sm); background: var(--surface); font-size: var(--fs-xs); padding: 0 var(--space-2); }
.batch-input { width: 100px; }
.mini-confirm-overlay { position: fixed; inset: 0; z-index: 1250; background-color: var(--overlay-backdrop); display: flex; align-items: center; justify-content: center; }
.mini-confirm { padding: var(--space-6); min-width: 320px; }
.mc-title { margin: 0 0 var(--space-4); font-weight: 600; color: var(--ink); }
.mc-actions { display: flex; justify-content: flex-end; gap: var(--space-3); }
</style>
