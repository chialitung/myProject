<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue';
import { useWindowSize } from '@vueuse/core';
import { useVirtualizer } from '@tanstack/vue-virtual';
import { fetchGantt, updateRecord, type GanttRowData } from '../../api/modules';
import { getWorkspaceRevision } from '../../api/modules';
import { useToast } from '../../composables/useToast';
import { UiButton, UiSkeleton } from '../../components/ui';
import { useDrawerStack } from '../../components/layout/useDrawerStack';
import { useWorkspaceStore } from '../../stores/workspace';
import { addDays, diffDays, localToday } from '../records/format';
import {
  buildScaleTicks,
  computeVisibleRows,
  GANTT_ROW_HEIGHT,
  GANTT_TREE_WIDTH,
  SCALE_CONFIG,
  barGeometry,
  shiftGanttTaskDates,
  type GanttScale,
} from './ganttLogic';

const { width: viewportWidth } = useWindowSize();
const treeWidth = computed(() => Math.min(GANTT_TREE_WIDTH, Math.round(viewportWidth.value * 0.42)));

const props = withDefaults(defineProps<{
  compact?: boolean;
}>(), { compact: false });

const emit = defineEmits<{ ready: [] }>();

const toast = useToast();
const { push } = useDrawerStack();
const wsStore = useWorkspaceStore();
const workspaceModulesSelect = ref<number | null>(null);

const today = localToday();
const startDate = ref(addDays(today, -7));
const endDate = ref(addDays(today, 28));
const scale = ref<GanttScale>('day');
const loading = ref(false);
const loadedOnce = ref(false);
const errorText = ref('');

const rawRows = shallowRef<GanttRowData[]>([]);
const dependencies = ref<Array<{ id: number; from: string; to: string }>>([]);
const range = ref<{ start: string; end: string }>({ start: startDate.value, end: endDate.value });

const expandedModules = ref<Set<string>>(new Set());
const expandedStages = ref<Set<string>>(new Set());
const selectedKey = ref<string>('');

const scrollRef = ref<HTMLElement | null>(null);

const visibleRows = computed(() => computeVisibleRows(rawRows.value, expandedModules.value, expandedStages.value));
const rowIndexMap = computed(() => {
  const map = new Map<string, number>();
  visibleRows.value.forEach((r, i) => map.set(r.row.key, i));
  return map;
});

const virtualizer = useVirtualizer(
  computed(() => ({
    count: visibleRows.value.length,
    getScrollElement: () => scrollRef.value,
    estimateSize: () => GANTT_ROW_HEIGHT,
    overscan: 8,
  })),
);
const virtualItems = computed(() => virtualizer.value.getVirtualItems());
const totalSize = computed(() => virtualizer.value.getTotalSize());

const pxPerDay = computed(() => SCALE_CONFIG[scale.value].pxPerDay);
const totalDays = computed(() => Math.max(1, diffDays(range.value.start, range.value.end) + 1));
const timelineWidth = computed(() => Math.ceil(totalDays.value * pxPerDay.value) + 40);
const totalWidth = computed(() => treeWidth.value + timelineWidth.value);
const scaleTicks = computed(() => buildScaleTicks(range.value.start, range.value.end, scale.value));
const todayX = computed(() => diffDays(range.value.start, today) * pxPerDay.value);

function barGeo(row: GanttRowData) {
  return barGeometry(row.plan_start || row.start, row.due_date || row.end || row.plan_start || row.start, range.value.start, scale.value, range.value.start);
}

function barGeometrySafe(row: GanttRowData): boolean {
  return Boolean(row.start || row.end || row.plan_start || row.due_date);
}

function isOverdue(row: GanttRowData): boolean {
  return row.kind === 'task' && row.status !== 'done' && Boolean(row.due_date && row.due_date < localToday());
}

function barStyle(row: GanttRowData): Record<string, string | undefined> {
  const geo = barGeo(row);
  return {
    left: `${geo.x}px`,
    width: `${geo.width}px`,
    transform: previewOffset(row.key),
  };
}

const activeDrag = ref<{ key: string; dxPx: number; deltaDays: number } | null>(null);
const pendingChange = ref<{
  row: GanttRowData;
  deltaDays: number;
  dxPx: number;
  oldPlanStart: string;
  oldDueDate: string;
  newPlanStart: string;
  newDueDate: string;
} | null>(null);

function previewOffset(key: string): string | undefined {
  if (activeDrag.value?.key === key) return `translateX(${activeDrag.value.dxPx}px)`;
  if (pendingChange.value?.row.key === key) return `translateX(${pendingChange.value.dxPx}px)`;
  return undefined;
}

interface DepLine { id: number; d: string }
const depPaths = computed<DepLine[]>(() => {
  const vItems = virtualItems.value;
  if (!vItems.length) return [];
  const firstIdx = Math.max(0, vItems[0].index - 1);
  const lastIdx = Math.min(visibleRows.value.length - 1, vItems[vItems.length - 1].index + 1);
  const out: DepLine[] = [];
  const map = rowIndexMap.value;
  for (const dep of dependencies.value) {
    const fromIdx = map.get(dep.from);
    const toIdx = map.get(dep.to);
    if (fromIdx === undefined || toIdx === undefined) continue;
    if (fromIdx < firstIdx || fromIdx > lastIdx || toIdx < firstIdx || toIdx > lastIdx) continue;
    const fromRow = visibleRows.value[fromIdx].row;
    const toRow = visibleRows.value[toIdx].row;
    const x1 = barGeo(toRow).x + barGeo(toRow).width;
    const y1 = toIdx * GANTT_ROW_HEIGHT + GANTT_ROW_HEIGHT / 2;
    const x2 = barGeo(fromRow).x;
    const y2 = fromIdx * GANTT_ROW_HEIGHT + GANTT_ROW_HEIGHT / 2;
    const midX = Math.max(x1 + 12, (x1 + x2) / 2);
    const d = `M ${x1} ${y1} C ${midX} ${y1}, ${midX} ${y2}, ${x2} ${y2}`;
    out.push({ id: dep.id, d });
    if (out.length >= 160) break;
  }
  return out;
});

async function loadData() {
  loading.value = true;
  errorText.value = '';
  try {
    const res = await fetchGantt({
      start: startDate.value,
      end: endDate.value,
      module_id: workspaceModulesSelect.value ?? undefined,
    });
    range.value = { start: res.data.range?.start || startDate.value, end: res.data.range?.end || endDate.value };
    rawRows.value = res.data.rows || [];
    dependencies.value = res.data.dependencies || [];
    const modSet = new Set<string>();
    for (const r of rawRows.value) if (r.kind === 'module') modSet.add(r.key);
    expandedModules.value = modSet;
    loadedOnce.value = true;
    await nextTick();
    emit('ready');
    if (props.compact) (window as unknown as Record<string, unknown>).__ganttCompactReady = performance.now();
  } catch (err) {
    errorText.value = (err as Error)?.message || '甘特数据加载失败';
  } finally {
    loading.value = false;
  }
}

function toggleRow(key: string, kind: string) {
  if (kind === 'module') {
    const next = new Set(expandedModules.value);
    if (next.has(key)) next.delete(key); else next.add(key);
    expandedModules.value = next;
  } else if (kind === 'stage') {
    const next = new Set(expandedStages.value);
    if (next.has(key)) next.delete(key); else next.add(key);
    expandedStages.value = next;
  }
}

function expandAll() {
  const m = new Set<string>();
  const s = new Set<string>();
  for (const r of rawRows.value) {
    if (r.kind === 'module') m.add(r.key);
    if (r.kind === 'stage') s.add(r.key);
  }
  expandedModules.value = m;
  expandedStages.value = s;
}

function collapseAll() {
  expandedStages.value = new Set();
}

function selectRow(row: GanttRowData) {
  selectedKey.value = row.key;
  if (row.kind === 'task') return;
}

function onTreeRowClick(row: GanttRowData) {
  selectedKey.value = row.key;
  if (row.kind === 'task') void push(`task:${row.id}`);
}

function onRowLabelClick(row: GanttRowData) {
  if (row.kind === 'module' || row.kind === 'stage') toggleRow(row.key, row.kind);
  else onTreeRowClick(row);
}

function setScale(next: GanttScale) {
  scale.value = next;
  if (activeDrag.value) activeDrag.value = null;
  if (pendingChange.value) {
    pendingChange.value = { ...pendingChange.value, dxPx: pendingChange.value.deltaDays * pxPerDay.value };
  }
}

function beginStageMove(deltaDays: number, targetRow?: GanttRowData | null) {
  const row = targetRow ?? visibleRows.value.find((r) => r.row.key === selectedKey.value && r.row.kind === 'task')?.row
    ?? rawRows.value.find((r) => r.key === selectedKey.value && r.kind === 'task');
  if (!row || row.kind !== 'task') {
    toast.info('请先点击选择一条工作项');
    return;
  }
  selectedKey.value = row.key;
  const shifted = shiftGanttTaskDates(row, deltaDays);
  pendingChange.value = {
    row,
    deltaDays,
    dxPx: deltaDays * pxPerDay.value,
    oldPlanStart: row.plan_start || row.start || shifted.plan_start,
    oldDueDate: row.due_date || row.end || shifted.due_date,
    newPlanStart: shifted.plan_start,
    newDueDate: shifted.due_date,
  };
  activeDrag.value = null;
}

function onBarPointerDown(event: PointerEvent, row: GanttRowData) {
  if (row.kind !== 'task' || event.button !== 0) return;
  event.stopPropagation();
  event.preventDefault();
  selectedKey.value = row.key;
  pendingChange.value = null;
  const startX = event.clientX;
  activeDrag.value = { key: row.key, dxPx: 0, deltaDays: 0 };

  const onMove = (ev: PointerEvent) => {
    const dx = ev.clientX - startX;
    const delta = Math.round(dx / pxPerDay.value);
    activeDrag.value = { key: row.key, dxPx: delta * pxPerDay.value, deltaDays: delta };
  };
  const onUp = () => {
    window.removeEventListener('pointermove', onMove);
    window.removeEventListener('pointerup', onUp);
    const drag = activeDrag.value;
    activeDrag.value = null;
    if (drag && drag.deltaDays !== 0) {
      const shifted = shiftGanttTaskDates(row, drag.deltaDays);
      pendingChange.value = {
        row,
        deltaDays: drag.deltaDays,
        dxPx: drag.dxPx,
        oldPlanStart: row.plan_start || row.start || shifted.plan_start,
        oldDueDate: row.due_date || row.end || shifted.due_date,
        newPlanStart: shifted.plan_start,
        newDueDate: shifted.due_date,
      };
    }
  };
  window.addEventListener('pointermove', onMove);
  window.addEventListener('pointerup', onUp);
}

async function confirmPendingChange(retryPc?: NonNullable<typeof pendingChange.value>) {
  const pc = retryPc ?? pendingChange.value;
  if (!pc) return;
  try {
    const res = await updateRecord('task', pc.row.id, {
      plan_start: pc.newPlanStart,
      due_date: pc.newDueDate,
    }, { ifMatch: getWorkspaceRevision() });
    const updated = res.data.item;
    const dates = [updated.plan_start || pc.newPlanStart, updated.due_date || pc.newDueDate, updated.actual_date].filter(Boolean).sort() as string[];
    const next: GanttRowData = {
      ...pc.row,
      plan_start: updated.plan_start || pc.newPlanStart,
      due_date: updated.due_date || pc.newDueDate,
      start: dates[0],
      end: dates[dates.length - 1],
    };
    rawRows.value = rawRows.value.map((r) => (r.key === pc.row.key ? next : r));
    pendingChange.value = null;
    toast.success('排期已更新', 1800);
  } catch (err) {
    toast.error((err as Error)?.message || '排期保存失败', undefined, () => void confirmPendingChange(pc));
    pendingChange.value = null;
  }
}

function cancelPendingChange() {
  pendingChange.value = null;
  activeDrag.value = null;
}

function focusToday() {
  if (!scrollRef.value) return;
  scrollRef.value.scrollLeft = Math.max(0, todayX.value - (scrollRef.value.clientWidth - treeWidth.value) / 2);
}

onMounted(() => {
  void loadData();
});

onBeforeUnmount(() => {
  activeDrag.value = null;
});

defineExpose({ loadData, setScale });
</script>

<template>
  <div class="gantt-view" :class="{ 'is-compact': compact }" data-testid="gantt-view" data-view-root="gantt" :data-loading="loading && !loadedOnce ? 'true' : 'false'">
    <div class="gantt-header-bar" :class="{ 'is-compact': compact }">
      <div v-if="!compact" class="gantt-title-wrap">
        <h1 class="view-title">甘特</h1>
      </div>
      <div class="gantt-controls">
        <select
          v-if="!compact"
          v-model="workspaceModulesSelect"
          class="module-filter-select"
          aria-label="甘特模块筛选"
          data-testid="gantt-module-filter"
          @change="() => { startDate = startDate; void loadData(); }"
        >
          <option :value="null">全部模块</option>
          <option v-for="m in wsStore.modules.filter(m => !m.archived)" :key="m.id" :value="m.id">{{ m.name }}</option>
        </select>
        <div class="scale-segments" role="group" aria-label="时间缩放">
          <button
            v-for="s in (['day', 'week', 'month'] as GanttScale[])"
            :key="s"
            type="button"
            class="scale-btn"
            :class="{ 'is-active': scale === s }"
            :data-scale="s"
            :aria-pressed="scale === s"
            @click="setScale(s)"
          >{{ SCALE_CONFIG[s].label }}</button>
        </div>
        <button type="button" class="tool-link" data-testid="gantt-today-btn" @click="focusToday">今天</button>
        <template v-if="!compact">
          <input v-model="startDate" type="date" class="range-date tabular" aria-label="开始日期" data-testid="gantt-start-input" />
          <span class="range-sep">至</span>
          <input v-model="endDate" type="date" class="range-date tabular" aria-label="结束日期" data-testid="gantt-end-input" />
          <UiButton size="sm" variant="secondary" data-testid="gantt-apply-range" @click="loadData">应用范围</UiButton>
        </template>
        <UiButton size="sm" variant="ghost" data-testid="gantt-expand-all" @click="expandAll">全部展开</UiButton>
        <UiButton size="sm" variant="ghost" @click="collapseAll">收起任务</UiButton>
        <template v-if="!compact">
          <UiButton size="sm" variant="secondary" data-testid="gantt-shift-prev" @click="beginStageMove(-1)">前移 1 天</UiButton>
          <UiButton size="sm" variant="secondary" data-testid="gantt-shift-next" @click="beginStageMove(1)">后移 1 天</UiButton>
        </template>
      </div>
    </div>

    <div v-if="errorText" class="gantt-error" role="alert">{{ errorText }} <UiButton size="sm" variant="secondary" @click="loadData">重试</UiButton></div>

    <div ref="scrollRef" class="gantt-scroll surface-card" :style="{ height: compact ? '320px' : 'calc(100dvh - 148px)', minHeight: compact ? '300px' : '380px' }" data-testid="gantt-scroll">
      <div class="gantt-canvas-inner" :style="{ width: `${totalWidth}px` }">
        <div class="gantt-head" :style="{ width: `${totalWidth}px` }">
          <div class="gantt-head-tree" :style="{ width: `${treeWidth}px` }">模块 / 阶段 / 工作项</div>
          <div class="gantt-head-timeline" :style="{ position: 'absolute', left: `${treeWidth}px`, width: `${timelineWidth}px` }">
            <span
              v-for="tick in scaleTicks"
              :key="tick.key"
              class="gantt-tick tabular"
              :style="{ position: 'absolute', left: `${tick.x}px`, width: `${tick.width}px` }"
            >{{ tick.label }}</span>
          </div>
        </div>

        <div class="gantt-body" :style="{ height: `${totalSize}px`, width: `${totalWidth}px` }" data-testid="gantt-body">
          <div
            v-if="todayX >= 0 && todayX <= timelineWidth"
            class="gantt-today-line"
            data-testid="gantt-today-line"
            :style="{ left: `${treeWidth + todayX}px` }"
          />
          <UiSkeleton v-if="loading && !loadedOnce" :lines="8" class="gantt-skeleton" />

          <div
            v-for="vr in virtualItems"
            :key="String(vr.key)"
            class="gantt-row"
            :data-gantt-key="visibleRows[vr.index].row.key"
            :data-gantt-kind="visibleRows[vr.index].row.kind"
            :style="{
              position: 'absolute', top: '0px', left: '0px', height: `${GANTT_ROW_HEIGHT}px`,
              width: `${totalWidth}px`, transform: `translateY(${vr.start}px)`,
            }"
          >
            <div class="gantt-tree-cell" :style="{ width: `${treeWidth}px`, paddingLeft: `${8 + visibleRows[vr.index].depth * 14}px` }">
              <button
                v-if="visibleRows[vr.index].hasChildren"
                type="button"
                class="tree-toggle"
                :aria-expanded="visibleRows[vr.index].expanded"
                :aria-label="visibleRows[vr.index].expanded ? '收起' : '展开'"
                @click.stop="toggleRow(visibleRows[vr.index].row.key, visibleRows[vr.index].row.kind)"
              >{{ visibleRows[vr.index].expanded ? '▾' : '▸' }}</button>
              <span v-else class="tree-leaf-dot" aria-hidden="true">·</span>
              <button
                type="button"
                class="tree-label"
                :class="{ 'is-task': visibleRows[vr.index].row.kind === 'task', 'is-selected': selectedKey === visibleRows[vr.index].row.key }"
                :title="visibleRows[vr.index].row.title"
                @click="onRowLabelClick(visibleRows[vr.index].row)"
              >{{ visibleRows[vr.index].row.title }}</button>
            </div>

            <div class="gantt-lane" :style="{ left: `${treeWidth}px`, width: `${timelineWidth}px` }">
              <div
                v-if="barGeometrySafe(visibleRows[vr.index].row)"
                class="gantt-bar"
                :class="[`gantt-bar--${visibleRows[vr.index].row.kind}`, `st-${visibleRows[vr.index].row.status || ''}`, { 'is-overdue': isOverdue(visibleRows[vr.index].row) }]"
                :data-bar-key="visibleRows[vr.index].row.key"
                :style="barStyle(visibleRows[vr.index].row)"
                @pointerdown="onBarPointerDown($event, visibleRows[vr.index].row)"
                @click="selectRow(visibleRows[vr.index].row)"
              >
                <span
                  v-if="visibleRows[vr.index].row.kind === 'stage'"
                  class="bar-progress-fill"
                  :style="{ width: `${Math.min(100, Math.max(0, Number(visibleRows[vr.index].row.progress || 0)))}%` }"
                />
              </div>
            </div>
          </div>

          <svg
            v-if="depPaths.length"
            class="gantt-deps-svg"
            :style="{ left: `${treeWidth}px`, width: `${timelineWidth}px`, height: `${totalSize}px` }"
            :width="timelineWidth"
            :height="totalSize"
            aria-hidden="true"
            data-testid="gantt-deps-svg"
          >
            <path v-for="p in depPaths" :key="p.id" :d="p.d" class="dep-path" data-testid="gantt-dep-path" />
          </svg>
        </div>
      </div>
    </div>

    <div v-if="pendingChange" class="gantt-confirm-bar glass-surface" data-testid="gantt-confirm-bar">
      <span class="tabular confirm-dates">
        从 {{ pendingChange.oldPlanStart.slice(5) }}~{{ pendingChange.oldDueDate.slice(5) }}
        改为 {{ pendingChange.newPlanStart.slice(5) }}~{{ pendingChange.newDueDate.slice(5) }}
      </span>
      <UiButton size="sm" variant="primary" data-testid="gantt-confirm-btn" @click="confirmPendingChange()">确认</UiButton>
      <UiButton size="sm" variant="secondary" data-testid="gantt-cancel-btn" @click="cancelPendingChange">取消</UiButton>
    </div>
  </div>
</template>


<style scoped>
.gantt-view { display: flex; flex-direction: column; gap: var(--space-3); position: relative; }
.gantt-view:not(.is-compact) { padding: var(--space-7); gap: var(--space-6); }
.gantt-view.is-compact { padding: 0; }
.gantt-header-bar { display: flex; align-items: center; justify-content: space-between; gap: var(--space-4); flex-wrap: wrap; }
.gantt-header-bar.is-compact { justify-content: flex-end; }
.gantt-title-wrap { display: flex; align-items: center; gap: var(--space-4); }
.view-title { margin: 0; font-size: var(--fs-xl); color: var(--ink); font-weight: 600; }
.gantt-controls { display: flex; align-items: center; gap: var(--space-4); flex-wrap: wrap; }
.scale-segments { display: flex; border: 1px solid var(--line); border-radius: var(--radius-sm); overflow: hidden; }
.scale-btn { height: 32px; min-height: 32px; padding: 0 var(--space-3); border: 0; background-color: var(--surface); color: var(--secondary); font-size: var(--fs-sm); }
.scale-btn.is-active { background-color: var(--primary); color: var(--on-primary); font-weight: 600; }
.tool-link { background: none; border: 0; color: var(--primary); font-size: var(--fs-sm); padding: 0 var(--space-2); }
.module-filter-select { height: 32px; min-height: 32px; padding: 0 var(--space-2); border: 1px solid var(--line); border-radius: var(--radius-sm); font-size: var(--fs-xs); background: var(--surface); color: var(--text); max-width: 160px; }
.range-date { height: 32px; min-height: 32px; padding: 0 var(--space-2); border: 1px solid var(--line); border-radius: var(--radius-sm); font-size: var(--fs-xs); background: var(--surface); color: var(--text); }
.range-sep { font-size: var(--fs-xs); color: var(--muted); }
.gantt-error { color: var(--danger); font-size: var(--fs-sm); display: flex; align-items: center; gap: var(--space-3); }
.gantt-scroll { overflow: auto; position: relative; }
.gantt-canvas-inner { position: relative; }
.gantt-head {
  position: sticky; top: 0; z-index: 20; height: 32px;
  background-color: var(--surface); border-bottom: 1px solid var(--line);
}
.gantt-head-timeline { top: 0; }
.gantt-head-tree {
  position: sticky; left: 0; z-index: 25; height: 32px; line-height: 32px;
  padding: 0 var(--space-3); font-size: var(--fs-xs); font-weight: 600; color: var(--secondary);
  background-color: var(--surface); border-right: 1px solid var(--line); box-sizing: border-box;
}
.gantt-tick { position: absolute; top: 0; height: 32px; line-height: 32px; font-size: var(--fs-xs); color: var(--muted); border-left: 1px solid var(--line); padding-left: 4px; overflow: hidden; white-space: nowrap; box-sizing: border-box; }
.gantt-body { position: relative; background-color: var(--surface); }
.gantt-today-line { position: absolute; top: 0; bottom: 0; width: 1px; background-color: var(--danger); z-index: 6; pointer-events: none; }
.gantt-skeleton { position: absolute; left: 300px; top: 12px; width: 400px; }
.gantt-row { border-bottom: 1px solid var(--line); }
.gantt-tree-cell {
  position: sticky; left: 0; z-index: 10; height: 32px; display: flex; align-items: center; gap: var(--space-1);
  background-color: var(--surface); border-right: 1px solid var(--line); box-sizing: border-box; overflow: hidden;
}
.tree-toggle { width: 18px; height: 24px; padding: 0; border: 0; background: transparent; color: var(--secondary); font-size: 11px; flex-shrink: 0; }
.tree-leaf-dot { width: 18px; text-align: center; color: var(--muted); font-size: 11px; flex-shrink: 0; }
.tree-label { border: 0; background: transparent; text-align: left; padding: 0; font-size: var(--fs-sm); color: var(--ink); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.tree-label.is-task { font-size: var(--fs-sm); color: var(--text); font-weight: 400; }
.tree-label.is-selected { color: var(--primary); font-weight: 600; }
.gantt-lane { position: absolute; top: 0; height: 32px; }
.gantt-bar {
  position: absolute; top: 7px; height: 18px; border-radius: 4px; z-index: 4;
  overflow: hidden; user-select: none; touch-action: none;
}
.gantt-bar--module { background-color: var(--line-strong); height: 6px; top: 13px; }
.gantt-bar--stage { background-color: var(--accent-soft); border: 1px solid var(--theme-accent-border); }
.gantt-bar--task { background-color: var(--primary); cursor: grab; min-width: 6px; }
.gantt-bar--task:active { cursor: grabbing; }
.gantt-bar--task.st-done { background-color: var(--ok); }
.gantt-bar--task.is-overdue { background-color: var(--danger); }
.bar-progress-fill { position: absolute; left: 0; top: 0; bottom: 0; background-color: var(--primary); opacity: 0.32; }
.gantt-deps-svg { position: absolute; top: 0; pointer-events: none; z-index: 3; overflow: visible; }
.dep-path { fill: none; stroke: var(--secondary); stroke-width: 1.2; opacity: 0.65; }
.gantt-confirm-bar {
  position: sticky; bottom: var(--space-3); align-self: center; z-index: 30;
  display: flex; align-items: center; gap: var(--space-4); padding: var(--space-2) var(--space-5);
}
.confirm-dates { font-size: var(--fs-sm); color: var(--ink); font-weight: 600; }
.gantt-row:has(.gantt-bar--module) .tree-label { font-weight: 600; }
.gantt-row:hover, .gantt-row:hover .gantt-tree-cell { background: var(--surface-subtle); }
@media (max-width: 767px) {
  .gantt-view:not(.is-compact) { padding: 12px; }
  .gantt-controls { gap: 5px; }
}
</style>
