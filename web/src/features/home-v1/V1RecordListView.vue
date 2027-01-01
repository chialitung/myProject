<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue';
import { runCommands } from '../../api/modules';
import { useHomeBoardStore } from '../../stores/homeBoard';
import { recordKey } from '../../models/home/board';
import { useHomePaths } from './useHomePaths';
import type { HomeRisk, HomeTask } from '../../models/home/types';
import {
  AGENDA_STATUS, AGENDA_TYPE, RISK_STATUS, TASK_TEXT,
  fmtFull, mdText, riskTitle, stageName, taskAlertLabels, taskScheduleText,
} from './v1Utils';

type ListKind = 'task' | 'risk' | 'agenda';
type RecordLike = Record<string, any> & { id: number; status?: string; type?: string };

interface SourceItem {
  key: string;
  id: number;
  record: RecordLike;
  moduleKey: string;
  stageKey: string;
  moduleName: string;
  moduleOrder: number;
  stageSeq: number;
  path: string;
  due: string;
  created: string;
  month: string;
  time: number | null;
  searchText: string;
}

interface ViewRow extends SourceItem {
  titleText: string;
  statusText: string;
  badgeClass: string;
  typeText: string;
  overdue: boolean;
  scheduleText: string;
  alertLabels: string[];
  supplements: string[];
}

const PAGE_SIZE = 10;
const props = defineProps<{
  kind: ListKind;
  active: boolean;
}>();

const emit = defineEmits<{
  'open-record': [kind: ListKind, id: number];
  'add-record': [kind: ListKind, preset: Record<string, unknown>];
  'request-close': [];
}>();

const store = useHomeBoardStore();
const { taskPath, riskPath } = useHomePaths(store);
const scrollRef = ref<HTMLElement | null>(null);
const moreRef = ref<HTMLButtonElement | null>(null);

const label = computed(() => (props.kind === 'task' ? '工作项' : props.kind === 'risk' ? '风险' : '事项'));
const title = computed(() => '全部' + label.value);
const prefix = computed(() => (props.kind === 'task' ? 'tal' : props.kind === 'risk' ? 'rl' : 'fl'));

const advOpen = ref(false);
const grouped = ref(false);
const sortMode = ref('status');
const ungroupedSort = ref('status');
const limit = ref(PAGE_SIZE);
const selectedKey = ref<string | null>(null);
const selectedIndex = ref(-1);
const expandedModule = ref<string | null>(null);

const q = ref('');
const moduleFilter = ref('');
const stageFilter = ref('');
const statusFilter = ref('all');
const monthFilter = ref('');
const fromDate = ref('');
const toDate = ref('');
const typeFilter = ref('all');
const pendingOnly = ref(false);

const statusMap = computed<Record<string, string>>(() =>
  props.kind === 'task' ? TASK_TEXT : props.kind === 'risk' ? RISK_STATUS : AGENDA_STATUS,
);

const activeModules = computed(() =>
  [...(store.board?.modules || [])]
    .filter((m) => !m.archived)
    .sort((a, b) => (a.orderNo || 0) - (b.orderNo || 0)),
);

const moduleOptions = computed(() => [
  ...activeModules.value.map((m) => ({ value: String(m.id), label: mdText(m.name) })),
  { value: 'unknown', label: '待归类' },
]);

const stageOptions = computed(() => {
  const mid = moduleFilter.value;
  let list: Array<{ value: string; label: string }> = [];
  if (mid && mid !== 'unknown') {
    const stages = store.indexes.stagesByModule.get(Number(mid)) || [];
    list = stages.map((s) => ({ value: String(s.id), label: mdText(stageName(s)) }));
  } else if (!mid) {
    for (const m of activeModules.value) {
      const stages = store.indexes.stagesByModule.get(m.id) || [];
      for (const s of stages) {
        list.push({ value: String(s.id), label: `${mdText(m.name)} · ${mdText(stageName(s))}` });
      }
    }
  }
  return [...list, { value: 'unknown', label: '未分阶段' }];
});

const monthOptions = computed(() => {
  const months = [...new Set(sourceItems.value.map((it) => it.month).filter((m) => m !== 'unknown'))].sort().reverse();
  return months.map((m) => ({ value: m, label: m }));
});

function peerTitleOf(key: string): string {
  const item = store.indexes.recordByKey(key) as { title?: string; desc?: string } | null;
  if (!item) return '';
  return key.startsWith('risk:') ? String(riskTitle(item as HomeRisk) || '') : String(item.title || '');
}

const sourceItems = computed<SourceItem[]>(() => {
  const b = store.board;
  if (!b) return [];
  const rawList: RecordLike[] = props.kind === 'task' ? (b.tasks as unknown as RecordLike[])
    : props.kind === 'risk' ? (b.risks as unknown as RecordLike[])
      : (b.agenda as unknown as RecordLike[]);
  const modMap = new Map(activeModules.value.map((m, i) => [m.id, { index: i, name: mdText(m.name) }]));
  return rawList.map((r) => {
    const stg = r.stageId ? store.indexes.stageById.get(Number(r.stageId)) : undefined;
    const mid = stg ? stg.moduleId : (r.moduleId != null ? Number(r.moduleId) : null);
    const mod = mid != null ? modMap.get(mid) : undefined;
    const moduleName = mod ? mod.name : '待归类';
    const stageLabel = stg ? mdText(stageName(stg)) : '未分阶段';
    const due = String(props.kind === 'risk' ? (r.due || '') : (r.dueDate || ''));
    const created = String(r.createdAt || '');
    const key = recordKey(props.kind, r.id);
    const titleRaw = props.kind === 'risk' ? String(riskTitle(r as unknown as HomeRisk) || '') : String(r.title || '');
    const parts = [titleRaw, ...[String(r.detail || ''), String(r.owner || '')].map((x) => mdText(x))];
    if (props.kind === 'task') {
      const t = r as unknown as HomeTask;
      parts.push(taskPath(t), mdText(t.result || ''));
      for (const p of r.progress || []) parts.push(String(p.date || ''), mdText(p.body || ''));
    } else if (props.kind === 'risk') {
      parts.push(mdText(r.desc || ''), mdText(r.action || ''), mdText(r.note || ''), riskPath(r as unknown as HomeRisk));
    } else {
      parts.push(mdText(r.conclusion || ''), AGENDA_TYPE[r.type || ''] || '');
    }
    parts.push(moduleName, stageLabel);
    for (const e of store.edgesFor(key)) {
      const peer = e.from === key ? e.to : e.from;
      const pt = peerTitleOf(peer);
      if (pt) parts.push(pt);
    }
    return {
      key,
      id: r.id,
      record: r,
      moduleKey: mod ? String(mid) : 'unknown',
      stageKey: stg ? String(stg.id) : 'unknown',
      moduleName,
      moduleOrder: mod ? mod.index : Infinity,
      stageSeq: stg ? Number(stg.seq) || 0 : Infinity,
      path: `${moduleName} / ${stageLabel}`,
      due,
      created,
      month: created.length >= 7 ? created.slice(0, 7) : 'unknown',
      time: created && Number.isFinite(Date.parse(created)) ? Date.parse(created) : null,
      searchText: parts.join(' ').toLowerCase(),
    };
  });
});

const invalidRange = computed(() => Boolean(fromDate.value && toDate.value && fromDate.value > toDate.value));

function optionLabel(options: Array<{ value: string; label: string }>, value: string, allLabel: string): string {
  if (!value || value === 'all') return allLabel;
  return options.find((o) => o.value === value)?.label || value;
}

const activeFilters = computed<string[]>(() => {
  const out: string[] = [];
  if (q.value.trim()) out.push('搜索：' + q.value.trim());
  if (pendingOnly.value) out.push('仅看待补录');
  if (stageFilter.value) out.push('阶段：' + optionLabel(stageOptions.value, stageFilter.value, ''));
  if (moduleFilter.value) out.push('模块：' + optionLabel(moduleOptions.value, moduleFilter.value, ''));
  if (statusFilter.value !== 'all') {
    out.push('状态：' + (statusFilter.value in statusMap.value ? statusMap.value[statusFilter.value] : statusFilter.value));
  }
  if (props.kind === 'agenda' && typeFilter.value !== 'all') {
    out.push('类型：' + (AGENDA_TYPE[typeFilter.value] || typeFilter.value));
  }
  if (monthFilter.value) out.push('创建月份：' + (monthFilter.value === 'unknown' ? '日期未知' : monthFilter.value));
  if (fromDate.value) out.push('计划完成起：' + fromDate.value);
  if (toDate.value) out.push('计划完成止：' + toDate.value);
  return out;
});

const activeFilterCount = computed(() => activeFilters.value.length);

function compareItems(a: SourceItem, b: SourceItem): number {
  const mode = sortMode.value;
  const dateCmp = (x: string, y: string, desc: boolean) => {
    if (!x || !y) return Number(!x) - Number(!y);
    return desc ? y.localeCompare(x) : x.localeCompare(y);
  };
  const due = dateCmp(a.due, b.due, mode === 'due-desc');
  const stage = a.moduleOrder - b.moduleOrder || a.stageSeq - b.stageSeq;
  const byId = a.id - b.id;
  if (mode === 'stage') return (stage || due || byId) || 0;
  if (mode === 'created-desc' || mode === 'created') {
    const desc = mode === 'created-desc';
    return Number(!a.time) - Number(!b.time) || (desc ? (b.time || 0) - (a.time || 0) : (a.time || 0) - (b.time || 0)) || (desc ? -byId : byId);
  }
  if (mode === 'status') {
    const priority: Record<string, number> = { todo: 0, doing: 0, open: 0, resolved: 1, done: 1, ignored: 2 };
    const pa = priority[a.record.status || ''] ?? 0;
    const pb = priority[b.record.status || ''] ?? 0;
    return pa - pb || due || stage || byId;
  }
  return due || stage || byId;
}

const filteredRows = computed<SourceItem[]>(() => {
  if (invalidRange.value) return [];
  const qs = q.value.trim().toLowerCase();
  return sourceItems.value.filter((it) => {
    const r = it.record;
    if (moduleFilter.value && it.moduleKey !== moduleFilter.value) return false;
    if (stageFilter.value && it.stageKey !== stageFilter.value) return false;
    if (monthFilter.value && it.month !== monthFilter.value) return false;
    if (statusFilter.value !== 'all' && r.status !== statusFilter.value) return false;
    if (props.kind === 'agenda' && typeFilter.value !== 'all' && r.type !== typeFilter.value) return false;
    if (pendingOnly.value && !r.completionTaskPending) return false;
    if (fromDate.value && (!it.due || it.due < fromDate.value)) return false;
    if (toDate.value && (!it.due || it.due > toDate.value)) return false;
    return !qs || it.searchText.includes(qs) || it.path.toLowerCase().includes(qs);
  }).sort(compareItems);
});

const viewRows = computed<ViewRow[]>(() => {
  const today = store.today;
  const creationSort = sortMode.value.startsWith('created');
  return filteredRows.value.map((it) => {
    const r = it.record;
    const st = String(r.status || '');
    const supplements: string[] = [];
    if (r.owner) supplements.push(mdText(r.owner));
    if (Array.isArray(r.progress) && r.progress.length) supplements.push(`进展 ${r.progress.length}`);
    if (props.kind === 'risk' && r.taskId) {
      const t = (store.board?.tasks || []).find((x) => Number(x.id) === Number(r.taskId));
      if (t) supplements.push(String(t.title || ''));
    }
    if (props.kind === 'agenda' && st === 'done' && r.doneDate) supplements.push(`完成 ${fmtFull(r.doneDate)}`);
    const links = store.edgesFor(it.key).length;
    if (links) supplements.push(`关联 ${links}`);
    if (creationSort) supplements.push(it.created ? `创建 ${fmtFull(it.created.slice(0, 10))}` : '创建日期未知');
    const rawTitle = props.kind === 'risk'
      ? (r.title ? String(r.title) : riskTitle(r as unknown as HomeRisk))
      : String(r.title || it.key);
    return {
      ...it,
      titleText: rawTitle,
      statusText: statusMap.value[st] || '状态未知',
      badgeClass: props.kind === 'risk' ? `pill st-${st}` : `tag task ${st}`,
      typeText: props.kind === 'agenda' ? (AGENDA_TYPE[r.type || ''] || '') : '',
      overdue: Boolean(it.due && it.due < today && ['todo', 'doing', 'open'].includes(st)),
      scheduleText: props.kind === 'task' ? taskScheduleText(r as unknown as HomeTask, today) : '',
      alertLabels: props.kind === 'task' ? taskAlertLabels(r as unknown as HomeTask, today) : [],
      supplements,
    };
  });
});

const groups = computed(() => {
  const map = new Map<string, ViewRow[]>();
  for (const item of viewRows.value) {
    const list = map.get(item.moduleKey) || [];
    list.push(item);
    map.set(item.moduleKey, list);
  }
  const out = [...map.entries()].map(([key, items]) => ({
    key,
    name: items[0].moduleName,
    order: items[0].moduleOrder,
    items,
  }));
  return out.sort((a, b) => (a.order - b.order) || 0 || a.key.localeCompare(b.key));
});

const effectiveExpandedKey = computed<string>(() => {
  if (!grouped.value || !groups.value.length) return '';
  if (expandedModule.value === '') return '';
  if (expandedModule.value && groups.value.some((g) => g.key === expandedModule.value)) return expandedModule.value;
  return groups.value[0].key;
});

const displayedRows = computed<ViewRow[]>(() => {
  if (invalidRange.value) return [];
  if (!grouped.value) return viewRows.value;
  if (!effectiveExpandedKey.value) return [];
  return groups.value.find((g) => g.key === effectiveExpandedKey.value)?.items || [];
});

const shownRows = computed(() => displayedRows.value.slice(0, limit.value));
const canLoadMore = computed(() => !invalidRange.value && limit.value < displayedRows.value.length);

const countCaption = computed(() => {
  if (invalidRange.value) return '筛选待修正';
  if (grouped.value) return `共 ${viewRows.value.length} 项`;
  return `已显示 ${shownRows.value.length} / ${viewRows.value.length} 项`;
});

function resetPage(resetSelection = true) {
  limit.value = PAGE_SIZE;
  if (resetSelection) {
    selectedKey.value = null;
    selectedIndex.value = -1;
  }
  if (scrollRef.value) scrollRef.value.scrollTop = 0;
}

watch(
  [q, moduleFilter, stageFilter, statusFilter, monthFilter, fromDate, toDate, typeFilter, pendingOnly, sortMode],
  () => resetPage(true),
);

watch(moduleFilter, (mid) => {
  if (stageFilter.value && stageFilter.value !== 'unknown') {
    const stillValid = stageOptions.value.some((o) => o.value === stageFilter.value);
    if (!stillValid) stageFilter.value = '';
  }
  void mid;
});

watch(filteredRows, () => {
  if (!selectedKey.value) return;
  const idx = displayedRows.value.findIndex((r) => r.key === selectedKey.value);
  if (idx < 0) return;
  if (idx >= limit.value) limit.value = Math.ceil((idx + 1) / PAGE_SIZE) * PAGE_SIZE;
});

function onStageSelect() {
  if (stageFilter.value && stageFilter.value !== 'unknown') {
    const stg = store.indexes.stageById.get(Number(stageFilter.value));
    if (stg) moduleFilter.value = String(stg.moduleId);
  }
}

function toggleAdv(forceOpen?: boolean) {
  const next = forceOpen !== undefined ? forceOpen : !advOpen.value;
  advOpen.value = next;
  if (next) {
    void nextTick(() => {
      const el = invalidRange.value
        ? document.getElementById(`${prefix.value}-from`)
        : document.getElementById(`${prefix.value}-q`);
      el?.focus();
    });
  }
}

function toggleGroup() {
  const next = !grouped.value;
  grouped.value = next;
  if (next) {
    ungroupedSort.value = sortMode.value;
    sortMode.value = 'due';
  } else {
    sortMode.value = ungroupedSort.value;
  }
  expandedModule.value = null;
  resetPage(true);
}

function clearFilters() {
  q.value = '';
  moduleFilter.value = '';
  stageFilter.value = '';
  statusFilter.value = 'all';
  monthFilter.value = '';
  fromDate.value = '';
  toDate.value = '';
  typeFilter.value = 'all';
  pendingOnly.value = false;
  resetPage(true);
  void nextTick(() => {
    (advOpen.value ? document.getElementById(`${prefix.value}-q`) : document.getElementById(`${prefix.value}-adv-toggle`))?.focus();
  });
}

function changeGroup(key: string) {
  expandedModule.value = effectiveExpandedKey.value === key ? '' : key;
  resetPage(true);
  void nextTick(() => {
    const btn = scrollRef.value?.querySelector<HTMLButtonElement>(`[data-list-group="${CSS.escape(key)}"]`);
    btn?.focus({ preventScroll: true });
  });
}

function loadMore() {
  if (!canLoadMore.value) return;
  const focused = document.activeElement === moreRef.value;
  const start = limit.value;
  limit.value += PAGE_SIZE;
  if (focused) {
    void nextTick(() => {
      const el = scrollRef.value?.querySelectorAll<HTMLElement>('[data-list-key]')[start];
      el?.focus({ preventScroll: true });
    });
  }
}

function onScroll() {
  const sc = scrollRef.value;
  const more = moreRef.value;
  if (!sc || !more || !canLoadMore.value) return;
  if (sc.scrollTop > 0 && more.getBoundingClientRect().top <= sc.getBoundingClientRect().bottom + 28) loadMore();
}

const assigning = ref(false);
const savingAssignment = ref(false);
const assignmentError = ref('');
const targetStage = ref('');
const checked = ref(new Set<number>());
const pendingRows = computed(() => filteredRows.value.filter(item => !item.record.moduleId && !item.record.stageId));
const checkedRows = computed(() => pendingRows.value.filter(item => checked.value.has(item.id)));

function resetAssignment() {
  assigning.value = false;
  targetStage.value = '';
  checked.value.clear();
  assignmentError.value = '';
}

watch([moduleFilter, () => props.kind], resetAssignment);

async function assignChecked() {
  const stage = store.indexes.stageById.get(Number(targetStage.value));
  if (!stage || stage.archived || !checkedRows.value.length || savingAssignment.value) return;
  savingAssignment.value = true;
  assignmentError.value = '';
  try {
    await runCommands(checkedRows.value.map(({ id }) => ({
      op: 'update', type: props.kind, id, data: { module_id: stage.moduleId, stage_id: stage.id },
    })), { ifMatch: store.revision });
    resetAssignment();
    await store.load();
  } catch (error) {
    assignmentError.value = error instanceof Error ? error.message : '归类失败，请刷新后重试';
  } finally {
    savingAssignment.value = false;
  }
}

function openItem(item: ViewRow) {
  if (assigning.value) {
    if (item.record.moduleId || item.record.stageId || savingAssignment.value) return;
    if (checked.value.has(item.id)) checked.value.delete(item.id);
    else checked.value.add(item.id);
    return;
  }
  selectedKey.value = item.key;
  selectedIndex.value = displayedRows.value.findIndex((r) => r.key === item.key);
  emit('open-record', props.kind, item.id);
}

function onListKeydown(event: KeyboardEvent) {
  if (event.isComposing || !['ArrowDown', 'ArrowUp'].includes(event.key)) return;
  event.preventDefault();
  const items = Array.from(scrollRef.value?.querySelectorAll<HTMLButtonElement>('[data-list-group]:not([hidden]), [data-list-key]') || [])
    .filter((b) => b.offsetParent !== null);
  if (!items.length) return;
  const cur = (event.target as HTMLElement).closest('button');
  const idx = cur ? items.indexOf(cur as HTMLButtonElement) : -1;
  const next = event.key === 'ArrowDown'
    ? (idx + 1) % items.length
    : (idx <= 0 ? items.length : idx) - 1;
  items[next]?.focus();
}

function onAddClick() {
  const preset: Record<string, unknown> = {};
  if (moduleFilter.value && moduleFilter.value !== 'unknown') preset.moduleId = Number(moduleFilter.value);
  else if (grouped.value && effectiveExpandedKey.value && effectiveExpandedKey.value !== 'unknown') preset.moduleId = Number(effectiveExpandedKey.value);
  if (stageFilter.value && stageFilter.value !== 'unknown') preset.stageId = Number(stageFilter.value);
  if (props.kind === 'agenda') preset.type = typeFilter.value !== 'all' ? typeFilter.value : 'report';
  emit('add-record', props.kind, preset);
}
</script>

<template>
  <div ref="scrollRef" class="dr-scroll record-list" @scroll.passive="onScroll" @keydown="onListKeydown">
    <div class="dr-head">
      <div class="record-list-head">
        <h2 :id="active ? 'ws-title' : undefined">{{ title }}</h2>
        <span :id="`${prefix}-count`" aria-live="polite">{{ countCaption }}</span>
        <button v-if="activeFilterCount" type="button" class="btn tiny ghost" data-clear-filters @click="clearFilters">清除筛选</button>
        <button type="button" class="dr-x" aria-label="关闭" @click="emit('request-close')">×</button>
      </div>
      <div class="record-list-tools">
        <button
          type="button"
          class="btn"
          :id="`${prefix}-adv-toggle`"
          :aria-expanded="advOpen"
          :aria-controls="`${prefix}-adv`"
          @click="toggleAdv()"
        >
          搜索和筛选<span v-if="activeFilterCount" data-filter-count :aria-label="`已应用 ${activeFilterCount} 个筛选条件`">{{ activeFilterCount }}</span>
        </button>
        <button type="button" class="btn" :id="`${prefix}-group`" :aria-pressed="grouped" :aria-controls="`${prefix}-list`" @click="toggleGroup">按模块分组</button>
        <select :id="`${prefix}-sort`" v-model="sortMode" :aria-label="grouped ? '组内排序方式' : '排序方式'" title="排序方式：↑ 从早到晚，↓ 从晚到早">
          <option value="due">计划完成 ↑</option>
          <option value="due-desc">计划完成 ↓</option>
          <option value="created-desc">创建时间 ↓</option>
          <option value="created">创建时间 ↑</option>
          <option value="stage">默认阶段顺序</option>
          <option value="status">未完成优先</option>
        </select>
      </div>
      <button
        v-if="!advOpen && activeFilterCount"
        type="button"
        class="filter-summary"
        data-filter-summary
        :aria-controls="`${prefix}-adv`"
        :title="activeFilters.join(' · ')"
        :aria-label="'展开筛选：' + activeFilters.join(' · ')"
        @click="toggleAdv(true)"
      >
        <span>{{ activeFilters[0] }}</span><small>{{ activeFilterCount > 1 ? `另 ${activeFilterCount - 1} 项` : '' }}</small>
      </button>
    </div>

    <form v-show="advOpen" :id="`${prefix}-adv`" class="filter-bar record-filters" role="search" :aria-label="title + '搜索和筛选'" @submit.prevent>
      <label class="field span-all">
        <span>搜索</span>
        <input :id="`${prefix}-q`" v-model="q" type="text" name="q" data-list-q placeholder="搜索标题、内容、模块、阶段、经办人" autocomplete="off">
      </label>
      <label class="field">
        <span>模块</span>
        <select :id="`${prefix}-module`" v-model="moduleFilter" name="module">
          <option value="">全部模块</option>
          <option v-for="o in moduleOptions" :key="o.value" :value="o.value">{{ o.label }}</option>
        </select>
      </label>
      <label class="field">
        <span>阶段</span>
        <select :id="`${prefix}-stage`" v-model="stageFilter" name="stage" @change="onStageSelect">
          <option value="">全部阶段</option>
          <option v-for="o in stageOptions" :key="o.value" :value="o.value">{{ o.label }}</option>
        </select>
      </label>
      <label class="field">
        <span>状态</span>
        <select :id="`${prefix}-status`" v-model="statusFilter" name="status">
          <option value="all">全部状态</option>
          <option v-for="(text, val) in statusMap" :key="val" :value="val">{{ text }}</option>
        </select>
      </label>
      <label class="field">
        <span>创建月份</span>
        <select :id="`${prefix}-month`" v-model="monthFilter" name="month">
          <option value="">全部月份</option>
          <option v-for="o in monthOptions" :key="o.value" :value="o.value">{{ o.label }}</option>
          <option value="unknown">日期未知</option>
        </select>
      </label>
      <label class="field">
        <span>计划完成起</span>
        <input :id="`${prefix}-from`" v-model="fromDate" type="date" name="from" :aria-invalid="invalidRange ? 'true' : undefined" :aria-describedby="invalidRange ? `${prefix}-range-err` : undefined">
      </label>
      <label class="field">
        <span>计划完成止</span>
        <input :id="`${prefix}-to`" v-model="toDate" type="date" name="to" :aria-invalid="invalidRange ? 'true' : undefined" :aria-describedby="invalidRange ? `${prefix}-range-err` : undefined">
      </label>
      <template v-if="kind === 'agenda'">
        <label class="field">
          <span>事项类型</span>
          <select :id="`${prefix}-type`" v-model="typeFilter" name="type">
            <option value="all">全部类型</option>
            <option v-for="(text, val) in AGENDA_TYPE" :key="val" :value="val">{{ text }}</option>
          </select>
        </label>
        <label class="record-pending">
          <input id="fl-pending" v-model="pendingOnly" type="checkbox" name="pending" data-agenda-pending> 仅看待补录
        </label>
      </template>
    </form>

    <div v-show="invalidRange" class="field-err" :id="`${prefix}-range-err`" role="alert">计划完成起不能晚于计划完成止。</div>

    <div v-if="moduleFilter === 'unknown' && (pendingRows.length || assigning)" class="assignment-tools">
      <button v-if="!assigning" type="button" class="btn" @click="assigning = true">批量归类</button>
      <template v-else>
        <label><input type="checkbox" :checked="checkedRows.length > 0 && checkedRows.length === pendingRows.length"
          :indeterminate="checkedRows.length > 0 && checkedRows.length < pendingRows.length"
          @change="checked = new Set(($event.target as HTMLInputElement).checked ? pendingRows.map(row => row.id) : [])"> 全选当前结果</label>
        <select v-model="targetStage" aria-label="目标模块和阶段">
          <option value="">选择模块和阶段</option>
          <optgroup v-for="m in activeModules" :key="m.id" :label="m.name">
            <option v-for="s in (store.indexes.stagesByModule.get(m.id) || []).filter(s => !s.archived)" :key="s.id" :value="String(s.id)">{{ m.name }} · {{ stageName(s) }}</option>
          </optgroup>
        </select>
        <button type="button" class="btn" :disabled="!targetStage || !checkedRows.length || savingAssignment" @click="assignChecked">归类 {{ checkedRows.length }} 项</button>
        <button type="button" class="btn ghost" :disabled="savingAssignment" @click="resetAssignment">取消</button>
        <span v-if="assignmentError" role="alert" class="field-err">{{ assignmentError }}</span>
      </template>
    </div>

    <div :id="`${prefix}-list`">
      <div v-if="invalidRange" class="empty-mini" style="display:none"></div>
      <div v-else-if="!filteredRows.length" class="empty-mini">
        {{ activeFilterCount ? '没有匹配记录，可调整或清除筛选。' : `暂无${label}，点下方「新增${label}」创建。` }}
      </div>
      <template v-else-if="grouped">
        <template v-for="g in groups" :key="g.key">
          <button
            type="button"
            class="record-group"
            :data-list-group="g.key"
            :aria-expanded="g.key === effectiveExpandedKey"
            :aria-controls="`${prefix}-panel-${g.key}`"
            @click="changeGroup(g.key)"
          >
            <span>{{ g.name }}</span><small>{{ g.items.length }} 项</small>
          </button>
          <div v-show="g.key === effectiveExpandedKey" :id="`${prefix}-panel-${g.key}`">
            <button
              v-for="item in (g.key === effectiveExpandedKey ? shownRows : [])"
              :key="item.key"
              type="button"
              class="record-row list-row"
              :class="{ 'is-selected': item.key === selectedKey }"
              :aria-pressed="assigning ? checked.has(item.id) : undefined" :data-list-key="item.key"
              :data-task="kind === 'task' ? item.id : undefined"
              :data-risk="kind === 'risk' ? item.id : undefined"
              :data-agenda="kind === 'agenda' ? item.id : undefined"
              @click="openItem(item)"
            >
              <span class="record-title"><span v-if="assigning" aria-hidden="true">{{ checked.has(item.id) ? '☑' : '☐' }} </span>{{ item.titleText }}</span>
              <span class="record-date" :class="{ 'is-overdue': item.overdue }" title="计划完成时间">{{ item.due ? fmtFull(item.due) : '未定日期' }}</span>
              <span class="record-context">
                <span :class="item.badgeClass">{{ item.statusText }}</span>
                <span v-if="kind === 'agenda' && item.typeText" class="tag" :class="item.record.type">{{ item.typeText }}</span>
                <span class="record-classification" :title="item.path">{{ item.path }}</span>
                <span v-if="item.scheduleText" class="task-plan">{{ item.scheduleText }}</span>
                <span v-for="t in item.alertLabels" :key="t" class="task-alert" :class="{ pending: t === '待补信息' }">{{ t }}</span>
                <span v-if="kind === 'agenda' && item.record.completionTaskPending" class="tag task doing">待补录</span>
                <span v-if="item.supplements.length" class="record-supplement">{{ item.supplements.join(' · ') }}</span>
              </span>
            </button>
          </div>
        </template>
      </template>
      <template v-else>
        <button
          v-for="item in shownRows"
          :key="item.key"
          type="button"
          class="record-row list-row"
          :class="{ 'is-selected': item.key === selectedKey }"
          :aria-pressed="assigning ? checked.has(item.id) : undefined" :data-list-key="item.key"
          :data-task="kind === 'task' ? item.id : undefined"
          :data-risk="kind === 'risk' ? item.id : undefined"
          :data-agenda="kind === 'agenda' ? item.id : undefined"
          @click="openItem(item)"
        >
          <span class="record-title"><span v-if="assigning" aria-hidden="true">{{ checked.has(item.id) ? '☑' : '☐' }} </span>{{ item.titleText }}</span>
          <span class="record-date" :class="{ 'is-overdue': item.overdue }" title="计划完成时间">{{ item.due ? fmtFull(item.due) : '未定日期' }}</span>
          <span class="record-context">
            <span :class="item.badgeClass">{{ item.statusText }}</span>
            <span v-if="kind === 'agenda' && item.typeText" class="tag" :class="item.record.type">{{ item.typeText }}</span>
            <span class="record-classification" :title="item.path">{{ item.path }}</span>
            <span v-if="item.scheduleText" class="task-plan">{{ item.scheduleText }}</span>
            <span v-for="t in item.alertLabels" :key="t" class="task-alert" :class="{ pending: t === '待补信息' }">{{ t }}</span>
            <span v-if="kind === 'agenda' && item.record.completionTaskPending" class="tag task doing">待补录</span>
            <span v-if="item.supplements.length" class="record-supplement">{{ item.supplements.join(' · ') }}</span>
          </span>
        </button>
      </template>
      <button v-show="canLoadMore" :id="`${prefix}-more`" ref="moreRef" type="button" class="btn record-more" @click="loadMore">加载更多</button>
    </div>
  </div>

  <footer class="dr-footer controls">
    <button type="button" class="btn primary" :id="`${prefix}-add`" @click="onAddClick">新增{{ label }}</button>
  </footer>
</template>

<style scoped>
.assignment-tools { display: flex; flex-wrap: wrap; gap: var(--space-2); align-items: center; margin-block: var(--space-2); }
.assignment-tools select { width: auto; min-width: 0; max-width: 100%; }
</style>
