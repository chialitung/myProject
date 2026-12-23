<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { fetchRecords, getWorkspaceRevision, updateRecord } from '../../api/modules';
import type { RecordKind, RecordSummary } from '../../api/types';
import { useToast } from '../../composables/useToast';
import { useMotion } from '../../composables/useMotion';
import { useWorkspaceStore } from '../../stores/workspace';
import CompletionDialog from '../../components/record/CompletionDialog.vue';
import { useDrawerStack } from '../../components/layout/useDrawerStack';
import { UiBadge, UiButton, UiDialog, UiSkeleton, UiSwitch, UiTag } from '../../components/ui';
import { openCreateDialog } from '../records/createBus';
import { KIND_LABELS, localToday, statusBadgeVariant, STATUS_LABELS, statusesForKind } from '../records/format';
import { cacheRecordSummaries, notifyRecordsChanged, onRecordsChanged } from '../records/recordCache';
import { useCompletionDialog } from '../records/useCompletionDialog';
import {
  buildKanbanColumns,
  buildKanbanMovePlan,
  itemMatchesColumn,
  queryForColumn,
  type KanbanColumnData,
  type KanbanGroupBy,
} from './kanbanLogic';

const route = useRoute();
const router = useRouter();
const toast = useToast();
const workspace = useWorkspaceStore();
const { push } = useDrawerStack();
const { flip } = useMotion();

const GROUP_LABELS: Record<KanbanGroupBy, string> = {
  status: '状态', stage: '阶段', owner: '负责人', module: '模块',
};

const initialGroup = route.query.group;
const groupBy = ref<KanbanGroupBy>(
  initialGroup === 'stage' || initialGroup === 'owner' || initialGroup === 'module' ? initialGroup : 'status',
);
const kinds = ref<RecordKind[]>(['task']);
const compact = ref(false);
const hideArchived = ref(true);
const localSearch = ref('');
const columns = ref<KanbanColumnData[]>([]);
const initialLoading = ref(false);
const columnError = ref('');
const cardErrors = ref<Record<string, string>>({});
const dragOverKey = ref<string | null>(null);
const draggingKey = ref<string | null>(null);

const stagePick = reactive({
  open: false,
  card: null as RecordSummary | null,
  targetKey: '',
  moduleId: 0,
  stages: [] as Array<{ id: number; name: string }>,
  chosenStageId: null as number | null,
});

let colLoadSeq = 0;

function queryBase() {
  const params: Record<string, string | number | undefined> = {
    kind: kinds.value.join(','),
    archived: hideArchived.value ? 0 : undefined,
  };
  return params;
}

async function loadColumnItems(col: KanbanColumnData, append = false) {
  if (col.loading) return;
  col.loading = true;
  try {
    const res = await fetchRecords({
      ...queryBase(),
      ...queryForColumn(groupBy.value, col.key),
      sort: 'order_no',
      order: 'asc',
      limit: 100,
      cursor: append ? col.nextCursor : undefined,
    });
    let items = res.data.items ?? [];
    cacheRecordSummaries(items, res.revision ?? 0);
    if (groupBy.value === 'owner' && col.key === '__none__') items = items.filter((i) => !i.owner);
    if (append) {
      const seen = new Set(col.items.map((i) => `${i.kind}:${i.id}`));
      col.items = [...col.items, ...items.filter((i) => !seen.has(`${i.kind}:${i.id}`))];
    } else {
      col.items = items;
    }
    col.nextCursor = res.data.page?.next_cursor ?? null;
    col.hasMore = Boolean(res.data.page?.has_more);
    col.loaded = true;
    col.error = '';
  } catch (err) {
    col.error = (err as Error)?.message || '列加载失败';
  } finally {
    col.loading = false;
  }
}

let observer: IntersectionObserver | null = null;

function observeColumns() {
  observer?.disconnect();
  if (typeof IntersectionObserver === 'undefined') {
    for (const col of columns.value) if (!col.loaded) void loadColumnItems(col);
    return;
  }
  observer = new IntersectionObserver((entries) => {
    for (const entry of entries) {
      if (!entry.isIntersecting) continue;
      const key = (entry.target as HTMLElement).dataset.columnKey;
      const col = columns.value.find((c) => c.key === key);
      if (col && !col.loaded && !col.loading) void loadColumnItems(col);
    }
  }, { root: document.querySelector('.kanban-board-scroll') ?? null, rootMargin: '0px 400px 0px 400px' });
  for (const el of document.querySelectorAll<HTMLElement>('.kanban-column[data-column-key]')) {
    observer.observe(el);
  }
}

async function rebuildColumns() {
  const seq = ++colLoadSeq;
  initialLoading.value = true;
  columnError.value = '';
  observer?.disconnect();
  try {
    let apiGroups: Array<{ key: string | number | null; count: number }> = [];
    try {
      const gRes = await fetchRecords({ ...queryBase(), group_by: groupBy.value, limit: 1 });
      apiGroups = gRes.data.groups ?? [];
    } catch {
      apiGroups = [];
    }
    if (seq !== colLoadSeq) return;
    const specs = buildKanbanColumns(groupBy.value, kinds.value, workspace.modules, apiGroups);
    columns.value = specs.map((s) => ({
      ...s,
      items: [],
      nextCursor: null,
      hasMore: false,
      loading: false,
      loaded: false,
      renderLimit: 80,
    }));
    await nextTick();
    if (seq !== colLoadSeq) return;
    observeColumns();
    const eagerCount = columns.value.length <= 40 ? columns.value.length : 10;
    await Promise.all(columns.value.slice(0, eagerCount).map((col) => loadColumnItems(col)));
  } catch (err) {
    columnError.value = (err as Error)?.message || '看板加载失败';
  } finally {
    if (seq === colLoadSeq) initialLoading.value = false;
  }
}

watch([groupBy, kinds, hideArchived], () => {
  const q = { ...route.query, group: groupBy.value };
  void router.replace({ path: route.path, query: q });
  void rebuildColumns();
});

function toggleKind(k: RecordKind) {
  if (kinds.value.includes(k)) {
    if (kinds.value.length === 1) return;
    kinds.value = kinds.value.filter((x) => x !== k);
  } else {
    kinds.value = [...kinds.value, k];
  }
}

const displayedItems = computed(() => {
  const q = localSearch.value.trim().toLowerCase();
  const map = new Map<string, RecordSummary[]>();
  for (const col of columns.value) {
    let list = col.items;
    if (q) list = list.filter((i) => i.title.toLowerCase().includes(q) || (i.owner ?? '').toLowerCase().includes(q));
    const cap = q ? 300 : col.renderLimit;
    map.set(col.key, list.slice(0, cap));
  }
  return map;
});

function visibleCount(col: KanbanColumnData): number {
  return displayedItems.value.get(col.key)?.length ?? 0;
}

function openCard(item: RecordSummary) {
  cacheRecordSummaries([item], getWorkspaceRevision());
  void push(`${item.kind}:${item.id}`);
}

function captureCardRects(): Map<string, DOMRect> {
  const map = new Map<string, DOMRect>();
  for (const el of document.querySelectorAll<HTMLElement>('.kanban-card[data-card-key]')) {
    const key = el.dataset.cardKey;
    if (key && !map.has(key)) map.set(key, el.getBoundingClientRect());
  }
  return map;
}

function runFlipBeforeRects(before: Map<string, DOMRect>) {
  void nextTick(() => {
    for (const el of document.querySelectorAll<HTMLElement>('.kanban-card[data-card-key]')) {
      const key = el.dataset.cardKey;
      if (key && before.has(key)) flip(el, before.get(key)!);
    }
  });
}

function isOverdue(card: RecordSummary): boolean {
  return Boolean(card.due_date && card.due_date < localToday() && card.status !== 'done');
}

function cardStatusLabel(card: RecordSummary): string {
  return STATUS_LABELS[card.status] ?? card.status;
}

// Drag & drop
const dragSource = new Map<string, { fromColKey: string }>();

function onDragStart(event: DragEvent, card: RecordSummary, col: KanbanColumnData) {
  const key = `${card.kind}:${card.id}`;
  draggingKey.value = key;
  dragSource.set(key, { fromColKey: col.key });
  if (event.dataTransfer) {
    event.dataTransfer.effectAllowed = 'move';
    event.dataTransfer.setData('text/plain', key);
    event.dataTransfer.setData('application/json', JSON.stringify({ kind: card.kind, id: card.id, key }));
  }
}

function onDragEnd() {
  draggingKey.value = null;
  dragOverKey.value = null;
}

function onDragOver(event: DragEvent, col: KanbanColumnData) {
  if (event.dataTransfer) event.dataTransfer.dropEffect = 'move';
  dragOverKey.value = col.key;
}

function onDrop(event: DragEvent, targetCol: KanbanColumnData) {
  event.preventDefault();
  dragOverKey.value = null;
  draggingKey.value = null;
  const rawKey = event.dataTransfer?.getData('text/plain') ?? '';
  let key = rawKey;
  if (!key) {
    try {
      key = JSON.parse(event.dataTransfer?.getData('application/json') || '{}').key || '';
    } catch {
      key = '';
    }
  }
  const fromInfo = dragSource.get(key);
  const fromCol = columns.value.find((c) => c.key === (fromInfo?.fromColKey ?? '')) ?? columns.value.find((c) => c.items.some((i) => `${i.kind}:${i.id}` === key));
  const card = findCardByKey(key);
  if (!card || !fromCol) return;
  void moveCardTo(card, fromCol, targetCol);
}

function findCardByKey(key: string): RecordSummary | undefined {
  for (const col of columns.value) {
    const found = col.items.find((i) => `${i.kind}:${i.id}` === key);
    if (found) return found;
  }
  return undefined;
}

const { completionState, requestCompletion, submitCompletion } = useCompletionDialog();

async function moveCardTo(card: RecordSummary, fromCol: KanbanColumnData, targetCol: KanbanColumnData) {
  const plan = buildKanbanMovePlan(groupBy.value, targetCol.key, card, workspace.modules);
  if (!plan.ok) {
    if (plan.needsStagePick) {
      stagePick.open = true;
      stagePick.card = card;
      stagePick.targetKey = targetCol.key;
      stagePick.moduleId = plan.needsStagePick.moduleId;
      stagePick.stages = plan.needsStagePick.stages;
      stagePick.chosenStageId = plan.needsStagePick.stages[0]?.id ?? null;
      return;
    }
    if (!plan.reason.startsWith('已在')) toast.warn(plan.reason);
    return;
  }

  if (plan.targetStatus === 'done' || (groupBy.value === 'status' && targetCol.key === 'done' && (card.kind === 'task' || card.kind === 'agenda'))) {
    requestCompletion(card, {}, (updated) => {
      const before = captureCardRects();
      removeFromColumn(fromCol, card);
      const merged = { ...card, ...plan.changes, ...updated };
      if (!itemMatchesColumn(groupBy.value, targetCol.key, merged)) {
        addToColumn(targetCol, merged);
      } else {
        addToColumn(targetCol, merged);
      }
      notifyRecordsChanged({ upserts: [updated], workspaceRevision: getWorkspaceRevision() });
      runFlipBeforeRects(before);
    });
    return;
  }

  await performOptimisticMove(card, fromCol, targetCol, plan.changes);
}

async function performOptimisticMove(card: RecordSummary, fromCol: KanbanColumnData, targetCol: KanbanColumnData, changes: Record<string, unknown>) {
  const beforeRects = captureCardRects();
  const fromSnapshot = fromCol.items.slice();
  const toSnapshot = targetCol.items.slice();
  const optimistic = { ...card, ...changes };

  removeFromColumn(fromCol, card);
  if (!itemMatchesColumn(groupBy.value, targetCol.key, optimistic)) {
    // Keep in target optimistically so user sees landing feedback immediately.
  }
  addToColumn(targetCol, optimistic);
  runFlipBeforeRects(beforeRects);

  try {
    const res = await updateRecord(card.kind, card.id, changes, { ifMatch: getWorkspaceRevision() });
    const saved = res.data.item;
    targetCol.items = targetCol.items.map((i) => (i.id === card.id && i.kind === card.kind ? saved : i));
    if (!itemMatchesColumn(groupBy.value, targetCol.key, saved)) removeFromColumn(targetCol, saved);
    notifyRecordsChanged({ upserts: [saved], workspaceRevision: res.revision ?? undefined, source: 'kanban-move' });
  } catch (err) {
    fromCol.items = fromSnapshot;
    targetCol.items = toSnapshot;
    const key = `${card.kind}:${card.id}`;
    cardErrors.value = { ...cardErrors.value, [key]: (err as Error)?.message || '移动失败' };
    setTimeout(() => {
      const next = { ...cardErrors.value };
      delete next[key];
      cardErrors.value = next;
    }, 3500);
    toast.error((err as Error)?.message || '移动失败，已还原');
  }
}

function removeFromColumn(col: KanbanColumnData, card: { id: number; kind: string }) {
  col.items = col.items.filter((i) => !(i.id === card.id && i.kind === card.kind));
}

function addToColumn(col: KanbanColumnData, item: RecordSummary) {
  if (col.items.some((i) => i.id === item.id && i.kind === item.kind)) {
    col.items = col.items.map((i) => (i.id === item.id && i.kind === item.kind ? item : i));
  } else {
    col.items = [item, ...col.items];
  }
}

function confirmStagePick() {
  if (!stagePick.card || !stagePick.chosenStageId) return;
  const card = stagePick.card;
  const fromCol = columns.value.find((c) => c.items.some((i) => i.id === card.id && i.kind === card.kind)) ?? columns.value[0];
  const targetCol = columns.value.find((c) => c.key === stagePick.targetKey);
  stagePick.open = false;
  if (!targetCol || !fromCol) return;
  void performOptimisticMove(card, fromCol, targetCol, { module_id: stagePick.moduleId, stage_id: stagePick.chosenStageId });
}

const statusMoveMap = computed(() => {
  const m = new Map<string, Array<{ value: string; label: string }>>();
  for (const k of ['task', 'risk', 'agenda']) {
    for (const st of statusesForKind(k)) {
      m.set(`${k}:${st}`, statusesForKind(k).filter((s) => s !== st).map((s) => ({ value: s, label: STATUS_LABELS[s] ?? s })));
    }
  }
  return m;
});

const nonStatusMoveMap = computed(() => {
  const m = new Map<string, Array<{ value: string; label: string }>>();
  for (const col of columns.value) {
    m.set(col.key, columns.value.filter((c) => c.key !== col.key).map((c) => ({ value: c.key, label: c.label })));
  }
  return m;
});

function moveOptionsFor(card: RecordSummary, col: KanbanColumnData): Array<{ value: string; label: string }> {
  if (groupBy.value === 'status') {
    return statusMoveMap.value.get(`${card.kind}:${card.status}`) ?? [];
  }
  return nonStatusMoveMap.value.get(col.key) ?? [];
}

function onMenuMove(event: Event, card: RecordSummary, fromCol: KanbanColumnData) {
  const sel = event.target as HTMLSelectElement;
  const key = sel.value;
  sel.value = '';
  if (!key) return;
  const targetCol = columns.value.find((c) => c.key === key);
  if (targetCol) void moveCardTo(card, fromCol, targetCol);
}

const stopRecordSync = onRecordsChanged((event) => {
  if (event.source === 'kanban-move') return;
  if (event.deletedKeys?.length) {
    const del = new Set(event.deletedKeys);
    for (const col of columns.value) col.items = col.items.filter((i) => !del.has(`${i.kind}:${i.id}`));
  }
  for (const up of event.upserts ?? []) {
    for (const col of columns.value) {
      const idx = col.items.findIndex((i) => i.id === up.id && i.kind === up.kind);
      if (idx >= 0) {
        const next = col.items.slice();
        next[idx] = { ...col.items[idx], ...up };
        col.items = next;
      }
    }
  }
});

onMounted(() => {
  if (!workspace.modules.length) {
    // App.vue bootstrap may still be in flight; rebuild when it arrives.
    const stop = watch(() => workspace.modules.length, (len) => {
      if (len > 0) {
        stop();
        void rebuildColumns();
      }
    });
    setTimeout(() => {
      if (!columns.value.length) void rebuildColumns();
    }, 800);
  }
  void rebuildColumns();
});

onBeforeUnmount(() => {
  stopRecordSync();
  observer?.disconnect();
});
</script>

<template>
  <div class="kanban-view" data-testid="kanban-view" data-view-root="board" :data-loading="initialLoading ? 'true' : 'false'">
    <div class="kanban-topbar">
      <div class="kanban-title-row">
        <h1 class="view-title">看板</h1>
        <div class="group-switch" role="group" aria-label="分组方式">
          <button
            v-for="g in (['status', 'stage', 'owner', 'module'] as KanbanGroupBy[])"
            :key="g"
            type="button"
            class="group-btn"
            :class="{ 'is-active': groupBy === g }"
            :data-group="g"
            :aria-pressed="groupBy === g"
            @click="groupBy = g"
          >{{ GROUP_LABELS[g] }}</button>
        </div>
      </div>
      <div class="kanban-filters">
        <div class="kind-toggles" role="group" aria-label="记录类型">
          <button
            v-for="k in (['task', 'risk', 'agenda'] as RecordKind[])"
            :key="k"
            type="button"
            class="kind-chip"
            :class="{ 'is-active': kinds.includes(k) }"
            :data-kind="k"
            :aria-pressed="kinds.includes(k)"
            @click="toggleKind(k)"
          >{{ KIND_LABELS[k] }}</button>
        </div>
        <input
          v-model="localSearch"
          type="search"
          class="board-search"
          data-testid="board-search"
          aria-label="搜索看板卡片"
          placeholder="搜索看板卡片"
        />
        <UiSwitch v-model="compact" label="紧凑" />
        <UiSwitch v-model="hideArchived" label="隐藏归档" />
        <UiButton size="sm" variant="secondary" @click="rebuildColumns">刷新</UiButton>
        <UiButton size="sm" variant="primary" data-testid="kanban-new-btn" @click="openCreateDialog('task')">新建</UiButton>
      </div>
    </div>

    <p v-if="columnError" class="kanban-error" role="alert">{{ columnError }}</p>

    <div class="kanban-board-scroll" data-testid="kanban-board-scroll">
      <section
        v-for="col in columns"
        :key="col.key"
        class="kanban-column surface-card"
        :class="{ 'is-drag-over': dragOverKey === col.key }"
        :data-column-key="col.key"
        :data-testid="`kanban-col-${col.key}`"
      >
        <header class="kanban-col-header">
          <div class="col-title-wrap">
            <span class="col-title">{{ col.label }}</span>
            <span v-if="col.sublabel" class="col-sub">{{ col.sublabel }}</span>
          </div>
          <span class="col-count tabular" :data-count-for="col.key">{{ col.items.length }}</span>
        </header>

        <div
          class="kanban-drop-zone"
          :class="{ 'is-compact': compact, 'is-over': dragOverKey === col.key }"
          :data-drop-key="col.key"
          @dragover.prevent="onDragOver($event, col)"
          @drop.prevent="onDrop($event, col)"
        >
          <article
            v-for="card in displayedItems.get(col.key) || []"
            :key="`${card.kind}:${card.id}`"
            class="kanban-card surface-card"
            :class="{ 'is-compact': compact, 'is-dragging': draggingKey === `${card.kind}:${card.id}`, 'has-error': cardErrors[`${card.kind}:${card.id}`] }"
            draggable="true"
            :data-card-key="`${card.kind}:${card.id}`"
            tabindex="0"
            @dragstart="onDragStart($event, card, col)"
            @dragend="onDragEnd"
            @click="(e) => { if (!(e.target as HTMLElement).closest('button, select, input')) openCard(card); }"
            @keydown.enter.self="openCard(card)"
          >
            <div class="card-top">
              <UiBadge variant="neutral">{{ KIND_LABELS[card.kind] }}</UiBadge>
              <UiBadge v-if="groupBy !== 'status'" :variant="statusBadgeVariant(card.status)">{{ cardStatusLabel(card) }}</UiBadge>
              <UiTag v-if="card.need_info">待补</UiTag>
              <select
                class="card-move-select"
                :aria-label="`移动 ${card.title}`"
                @click.stop
                @change="onMenuMove($event, card, col)"
              >
                <option value="" disabled selected>移动</option>
                <option v-for="opt in moveOptionsFor(card, col)" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
              </select>
            </div>
            <p class="card-title">{{ card.title }}</p>
            <div class="card-meta tabular">
              <span v-if="card.owner" class="card-owner">{{ card.owner }}</span>
              <span v-if="groupBy !== 'stage' && card.stage_name" class="card-stage">{{ card.stage_name }}</span>
              <span v-if="card.due_date" class="card-due" :class="{ 'is-overdue': isOverdue(card) }">
                <span v-if="isOverdue(card)" class="overdue-icon" aria-label="逾期">!</span>{{ card.due_date.slice(5) }}
              </span>
            </div>
            <p v-if="cardErrors[`${card.kind}:${card.id}`]" class="card-inline-error" role="alert">{{ cardErrors[`${card.kind}:${card.id}`] }}</p>
          </article>
          <div v-if="col.loading && !col.loaded" class="col-skeleton"><UiSkeleton :lines="4" /></div>
        </div>

        <footer class="kanban-col-footer">
          <UiButton
            v-if="visibleCount(col) < col.items.length"
            size="sm"
            variant="ghost"
            @click="col.renderLimit += 80"
          >显示更多</UiButton>
          <UiButton
            v-if="col.hasMore"
            size="sm"
            variant="secondary"
            :loading="col.loading"
            :data-testid="`kanban-load-more-${col.key}`"
            @click="loadColumnItems(col, true)"
          >加载更多</UiButton>
        </footer>
      </section>

      <div v-if="!columns.length && !initialLoading" class="kanban-empty surface-card">暂无匹配列</div>
    </div>

    <CompletionDialog
      :open="completionState.open"
      :item="completionState.item"
      :on-submit="submitCompletion"
      @update:open="(v) => { completionState.open = v; }"
    />

    <UiDialog :open="stagePick.open" title="选择目标模块阶段" width="400px" @update:open="(v) => { stagePick.open = v; }">
      <label class="sp-label" for="stage-pick-select">目标阶段</label>
      <select id="stage-pick-select" v-model="stagePick.chosenStageId" class="sp-select" data-testid="stage-pick-select">
        <option v-for="s in stagePick.stages" :key="s.id" :value="s.id">{{ s.name }}</option>
      </select>
      <template #footer>
        <UiButton variant="secondary" @click="stagePick.open = false">取消</UiButton>
        <UiButton variant="primary" :disabled="!stagePick.chosenStageId" data-testid="stage-pick-confirm" @click="confirmStagePick">确认移动</UiButton>
      </template>
    </UiDialog>
  </div>
</template>

<style scoped>
.kanban-view { display: flex; flex-direction: column; height: 100%; min-height: 0; padding: var(--space-4) var(--space-6); gap: var(--space-3); }
.kanban-topbar { display: flex; flex-direction: column; gap: var(--space-2); }
.kanban-title-row { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: var(--space-3); }
.view-title { margin: 0; font-size: var(--fs-xl); color: var(--ink); font-weight: 600; }
.group-switch { display: flex; border: 1px solid var(--line); border-radius: var(--radius-md); overflow: hidden; }
.group-btn { height: 30px; padding: 0 var(--space-4); border: 0; background-color: var(--surface); color: var(--secondary); font-size: var(--fs-sm); }
.group-btn.is-active { background-color: var(--primary); color: var(--on-primary); font-weight: 600; }
.kanban-filters { display: flex; align-items: center; gap: var(--space-4); flex-wrap: wrap; }
.kind-toggles { display: flex; gap: var(--space-2); }
.kind-chip { height: 28px; padding: 0 var(--space-3); border: 1px solid var(--line); border-radius: var(--radius-pill); background-color: var(--surface); color: var(--secondary); font-size: var(--fs-xs); }
.kind-chip.is-active { background-color: var(--accent-soft); border-color: var(--primary); color: var(--primary); font-weight: 600; }
.board-search { height: 30px; padding: 0 var(--space-3); border: 1px solid var(--line-strong); border-radius: var(--radius-sm); background-color: var(--surface); font-size: var(--fs-sm); min-width: 180px; }
.kanban-error { margin: 0; color: var(--danger); font-size: var(--fs-sm); }
.kanban-board-scroll { flex: 1; display: flex; align-items: stretch; gap: var(--space-3); overflow-x: auto; overflow-y: hidden; min-height: 480px; padding-bottom: var(--space-2); }
.kanban-column { flex: 0 0 264px; width: 264px; display: flex; flex-direction: column; max-height: calc(100vh - 210px); transition: background-color var(--motion-fast) var(--ease-standard); }
.kanban-column.is-drag-over { background-color: var(--accent-soft); border-color: var(--primary); }
.kanban-col-header { display: flex; align-items: center; justify-content: space-between; padding: var(--space-3) var(--space-3); border-bottom: 1px solid var(--line); }
.col-title-wrap { min-width: 0; display: flex; flex-direction: column; }
.col-title { font-size: var(--fs-md); font-weight: 600; color: var(--ink); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.col-sub { font-size: var(--fs-xs); color: var(--muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.col-count { font-size: var(--fs-xs); color: var(--secondary); background-color: var(--neutral-soft); padding: 1px 8px; border-radius: var(--radius-pill); }
.kanban-drop-zone { flex: 1; overflow-y: auto; padding: var(--space-2); display: flex; flex-direction: column; gap: var(--space-2); min-height: 300px; }
.kanban-card { padding: var(--space-3); cursor: grab; transition: transform var(--motion-fast) var(--ease-standard), background-color var(--motion-fast) var(--ease-standard); }
.kanban-card.is-compact { padding: var(--space-2); }
.kanban-card:active { cursor: grabbing; }
.kanban-card.is-dragging { opacity: 0.45; }
.kanban-card.has-error { border-left: 3px solid var(--danger); background-color: var(--danger-soft); }
.card-top { display: flex; align-items: center; gap: var(--space-1); flex-wrap: wrap; }
.card-move-select { margin-left: auto; font-size: 11px; color: var(--muted); border: 1px solid var(--line); border-radius: 4px; background: var(--surface); height: 22px; max-width: 64px; }
.card-title { margin: var(--space-2) 0; font-size: var(--fs-sm); font-weight: 500; color: var(--text); line-height: 1.4; }
.kanban-card:hover .card-title { color: var(--primary); }
.card-meta { display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-2); font-size: var(--fs-xs); color: var(--muted); }
.card-due.is-overdue { color: var(--danger); font-weight: 600; }
.overdue-icon { display: inline-flex; align-items: center; justify-content: center; width: 14px; height: 14px; border-radius: 50%; background-color: var(--danger); color: var(--on-danger); font-size: 10px; margin-right: 3px; }
.card-inline-error { margin: var(--space-1) 0 0; font-size: var(--fs-xs); color: var(--danger); }
.kanban-col-footer { padding: var(--space-2); border-top: 1px solid var(--line); display: flex; justify-content: center; gap: var(--space-2); min-height: 38px; }
.kanban-empty { padding: var(--space-6); color: var(--muted); }
.sp-label { display: block; font-size: var(--fs-xs); color: var(--secondary); margin-bottom: var(--space-2); }
.sp-select { width: 100%; height: 34px; border: 1px solid var(--line-strong); border-radius: var(--radius-sm); background: var(--surface); padding: 0 var(--space-2); }
@media (max-width: 767px) {
  .kanban-column { flex-basis: 84vw; width: 84vw; }
  .kanban-board-scroll { flex-direction: row; min-height: 60vh; }
}
</style>
