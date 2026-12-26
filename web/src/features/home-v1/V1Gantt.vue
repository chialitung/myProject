<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch, type CSSProperties } from 'vue';
import { useHomeBoardStore } from '../../stores/homeBoard';
import { UiSkeleton } from '../../components/ui';
import { autoUpdate, flip, offset, shift, useFloating } from '@floating-ui/vue';
import type { HomeModule, HomeStage } from './types';
import { STAGE_MAP, STATUS_TEXT, addDays, fmtMD, mdInline, mdText, metricStage, stageDays, stageName } from './v1Utils';

const emit = defineEmits<{
  'open-stage': [stageId: number];
  'add-stage': [moduleId: number];
  'delete-stage': [stage: HomeStage];
  'manage-modules': [];
  'choose-stages': [stages: HomeStage[], currentId: number];
}>();

const store = useHomeBoardStore();

const scRef = ref<HTMLElement | null>(null);
const rootRef = ref<HTMLElement | null>(null);
const toggleBtnRef = ref<HTMLButtonElement | null>(null);
const tableToggleRef = ref<HTMLButtonElement | null>(null);
const tipRef = ref<HTMLElement | null>(null);
const actionsOpen = ref(false);
const tableOpen = ref(false);
const zoom = ref(1);
const labelPx = ref(224);
const railPx = ref(80);
const viewportPx = ref(1300);
const tipHidden = ref(true);
const tipText = ref('');
const tipPos = ref({ left: 10, top: 10 });

const featureAnchor = ref<HTMLElement | null>(null);
const featureTip = ref<HTMLElement | null>(null);
const featureId = ref<number | null>(null);
const featureModule = computed(() => store.indexes.moduleById.get(featureId.value ?? -1));
const { floatingStyles } = useFloating(featureAnchor, featureTip, {
  placement: 'right-start', strategy: 'fixed', middleware: [offset(4), flip(), shift({ padding: 8 })],
  whileElementsMounted: autoUpdate,
});
let showTimer: ReturnType<typeof setTimeout> | undefined;
let hideTimer: ReturnType<typeof setTimeout> | undefined;

function showFeatures(event: MouseEvent | FocusEvent, m: HomeModule) {
  clearTimeout(showTimer);
  if (!m.keyFeatures?.length) return;
  const anchor = event.currentTarget as HTMLElement;
  if (featureAnchor.value === anchor) {
    keepFeatures();
    return;
  }
  const show = () => {
    clearTimeout(hideTimer);
    featureAnchor.value = anchor;
    featureId.value = m.id;
  };
  if (event.type === 'focus' && anchor.matches(':focus-visible')) show();
  else showTimer = setTimeout(show, 200);
}

function keepFeatures() { clearTimeout(hideTimer); }

function hideFeatures() {
  clearTimeout(showTimer);
  clearTimeout(hideTimer);
  hideTimer = setTimeout(() => { featureId.value = null; featureAnchor.value = null; }, 120);
}

function closeFeaturesNow() {
  clearTimeout(showTimer);
  clearTimeout(hideTimer);
  featureId.value = null;
  featureAnchor.value = null;
}

function closeScheduleTable() {
  tableOpen.value = false;
  void nextTick(() => tableToggleRef.value?.focus({ preventScroll: true }));
}

function onSectionKeydown(event: KeyboardEvent) {
  if (event.key !== 'Escape' || event.isComposing) return;
  if (featureId.value !== null) {
    event.preventDefault();
    event.stopPropagation();
    closeFeaturesNow();
    return;
  }
  if (!tipHidden.value) {
    event.preventDefault();
    event.stopPropagation();
    tipHidden.value = true;
    return;
  }
  if (tableOpen.value) {
    event.preventDefault();
    event.stopPropagation();
    closeScheduleTable();
    return;
  }
  if (actionsOpen.value) {
    event.preventDefault();
    event.stopPropagation();
    actionsOpen.value = false;
    toggleBtnRef.value?.focus({ preventScroll: true });
  }
}

onBeforeUnmount(() => {
  clearTimeout(showTimer);
  clearTimeout(hideTimer);
});

const schedulePart = computed(() => store.partitions.schedule);
const corePart = computed(() => store.partitions.core);
const scheduleInitialLoading = computed(() => !schedulePart.value.loaded && !schedulePart.value.error);
const coreMetadataPending = computed(() => !corePart.value.loaded && !corePart.value.error);
const ganttInitialLoading = computed(() => scheduleInitialLoading.value || coreMetadataPending.value);
const coreModuleErrorOnly = computed(() => Boolean(corePart.value.error) && !corePart.value.loaded && !store.board);
const scheduleShowErrorOnly = computed(() => Boolean(schedulePart.value.error) && !schedulePart.value.loaded);
const scheduleShowGrid = computed(() =>
  !ganttInitialLoading.value && !scheduleShowErrorOnly.value && !coreModuleErrorOnly.value && geom.value.modViews.length > 0);

const scheduleStagesByModule = computed(() => {
  const map = new Map<number, HomeStage[]>();
  for (const s of store.ganttStages) {
    if (s.archived || store.indexes.moduleById.get(s.moduleId)?.archived) continue;
    const list = map.get(s.moduleId) || [];
    list.push(s);
    map.set(s.moduleId, list);
  }
  for (const list of map.values()) list.sort((a, b) => (a.seq || 0) - (b.seq || 0) || a.id - b.id);
  return map;
});

const range = computed(() => {
  const t = store.today;
  let first = '';
  let last = '';
  for (const s of store.ganttStages) {
    if (store.indexes.moduleById.get(s.moduleId)?.archived) continue;
    const left = s.planStart || s.planEnd || '';
    const right = s.planEnd || s.planStart || '';
    if (left && (!first || left < first)) first = left;
    if (right && right > last) last = right;
  }
  return {
    start: first || last || addDays(t, -30),
    end: last || first || addDays(t, 180),
  };
});

const monthOf = (v: string) => Number(v.slice(0, 4)) * 12 + Number(v.slice(5, 7)) - 1;

const geom = computed(() => {
  const r = range.value;
  const start = monthOf(r.start);
  const count = Math.max(1, monthOf(r.end) - start + 1);
  const label = labelPx.value;
  const rail = railPx.value;
  const scW = viewportPx.value;
  const width = Math.round(Math.max(scW - label - rail, Math.min(count * 55, 12000), 360) * zoom.value);
  const monthWidth = width / count;
  const xOf = (v: string, inclusive = false) => {
    const mo = monthOf(v);
    const days = new Date(Math.floor(mo / 12), mo % 12 + 1, 0).getDate();
    return (mo - start + (Number(v.slice(8, 10)) - (inclusive ? 0 : 1)) / days) * monthWidth;
  };
  const today = store.today;
  const soon = addDays(today, 7);
  const todayX = xOf(today);
  const inRange = todayX >= 0 && todayX < width;
  const stride = Math.max(1, Math.ceil(30 / monthWidth));
  const quarters: Array<{ left: number; width: number; text: string }> = [];
  const months: Array<{ left: number; width: number; text: string; monthIndex: number }> = [];
  const grid: Array<{ left: number; q: boolean }> = [];
  for (let i = 0; i < count; i += stride) {
    const m = (start + i) % 12;
    const year = Math.floor((start + i) / 12);
    const left = i * monthWidth;
    const cellW = (span: number) => Math.min(count - i, span) * monthWidth;
    grid.push({ left, q: m % 3 === 0 });
    months.push({ left, width: cellW(stride), text: `${m + 1}月`, monthIndex: start + i });
    if (stride === 1 && (m % 3 === 0 || !i)) quarters.push({ left, width: cellW(3 - (m % 3)), text: `${year} Q${1 + Math.floor(m / 3)}` });
    if (stride > 1 && !(i % (2 * stride))) quarters.push({ left, width: cellW(2 * stride), text: `${year}年` });
  }

  interface PlannedItem {
    s: HomeStage;
    meta: { abbr: string; color: string };
    left: number;
    w: number;
    lane: number;
    index?: number;
  }
  interface BarView {
    s: HomeStage;
    left: number;
    w: number;
    top: number;
    cls: string;
    captionCls: string;
    abbr: string;
    mark: boolean;
    tip: string;
    ariaLabel: string;
    compact: boolean;
  }
  const plannedBar = (s: HomeStage): PlannedItem | null => {
    if (!s.planStart || !s.planEnd) return null;
    const meta = STAGE_MAP[s.stageKey] || { abbr: '?', color: '#64748b' };
    const left = xOf(s.planStart);
    const w = Math.max(xOf(s.planEnd, true) - left, 5);
    return { s, meta, left, w, lane: 0 };
  };
  const makeBar = (item: PlannedItem, prev?: PlannedItem, next?: PlannedItem): BarView => {
    const { s, meta, left, w, lane } = item;
    const days = stageDays(s);
    const done = s.status === 'done';
    const due = done ? 'done' : !metricStage(s) ? '' : (s.planEnd || '') < today ? 'overdue' : (s.planEnd || '') <= soon ? 'soon' : '';
    const desc = [STATUS_TEXT[s.status], s.isEstimated ? '推算排期' : '', due === 'overdue' ? '已逾期' : '', due === 'soon' ? '7 天内到期' : ''].filter(Boolean);
    const tip = `${meta.abbr} · ${mdText(stageName(s))} · ${s.planStart} → ${s.planEnd} · ${days} 天 · ${desc.join(' · ')}`;
    const inside = w >= 12 + meta.abbr.length * 7;
    const cap = 8 + meta.abbr.length * 7;
    const rightFits = (!prev || left + w >= prev.left + prev.w) && left + w + cap <= ((next?.left ?? width + 8));
    const leftFits = left - cap >= (prev ? prev.left + prev.w : 0);
    const captionCls = inside ? 'bar-text' : rightFits ? 'bar-out' : leftFits ? 'bar-out flip' : '';
    return {
      s, left, w, top: lane * 29 + 7,
      cls: `bar ${due}${days === 1 ? ' bar-single' : ''}${s.isEstimated ? ' est' : ''}`,
      captionCls,
      abbr: meta.abbr,
      mark: done && w >= 32 + meta.abbr.length * 7,
      tip,
      ariaLabel: `${mdText(store.indexes.moduleById.get(s.moduleId)?.name)} · ${tip}`,
      compact: !inside,
    };
  };
  const layoutBars = (stages: HomeStage[]) => {
    const items = stages.map(plannedBar).filter((x): x is PlannedItem => Boolean(x)).sort((a, b) =>
      (a.s.planStart || '').localeCompare(b.s.planStart || '') || (a.s.planEnd || '').localeCompare(b.s.planEnd || ''));
    const lanes: Array<{ items: PlannedItem[]; endDay: string }> = [];
    const overlaps = new Map<string, { day: string; lane: number }>();
    for (const item of items) {
      const { s } = item;
      const single = s.planStart === s.planEnd;
      let lane = lanes.findIndex((row) => row.endDay <= (s.planStart || '') || single);
      if (lane < 0) { lane = lanes.length; lanes.push({ items: [], endDay: '' }); }
      const row = lanes[lane];
      if (row.endDay >= (s.planStart || '')) overlaps.set(`${lane}:${s.planStart}`, { day: s.planStart || '', lane });
      item.lane = lane;
      item.index = row.items.length;
      row.items.push(item);
      if ((s.planEnd || '') > row.endDay) row.endDay = s.planEnd || '';
    }
    const overlayViews = [...overlaps.values()].map(({ day, lane }) => {
      const left = xOf(day);
      return { left, w: xOf(day, true) - left, top: lane * 29 + 7 };
    });
    const barViews = items.map((item) => {
      const row = lanes[item.lane].items;
      const i = item.index || 0;
      return makeBar(item, row[i - 1], row[i + 1]);
    });
    return { bars: barViews, overlays: overlayViews, lanes: lanes.length };
  };

  const modViews = store.indexes.activeModules.map((m) => {
    const stages = scheduleStagesByModule.value.get(m.id) || [];
    const { bars, overlays, lanes } = layoutBars(stages);
    const hasPartial = stages.some((s) => s.planStart || s.planEnd);
    return { m, stages, bars, overlays, lanes: Math.max(1, lanes), emptyNote: bars.length ? '' : (hasPartial ? '排期不完整' : '未排期') };
  });

  const stageBarMap = new Map<number, BarView>();
  for (const mv of modViews) {
    for (const s of mv.stages) {
      const item = plannedBar(s);
      if (item) stageBarMap.set(s.id, makeBar(item));
    }
  }

  return { start, count, stride, monthWidth, width, label, rail, todayX, inRange, today, quarters, months, grid, modViews, stageBarMap };
});

function barStyle(b: { left: number; w: number; top: number; s: HomeStage }): CSSProperties {
  return { left: `${b.left}px`, width: `${b.w}px`, top: `${b.top}px`, '--color': (STAGE_MAP[b.s.stageKey] || { color: '#64748b' }).color } as CSSProperties;
}

function scheduleNote(s: HomeStage) {
  return s.planStart ? '缺截止日' : s.planEnd ? '缺开始日' : '未排期';
}

function measure() {
  const sc = scRef.value;
  if (!sc) return;
  viewportPx.value = sc.clientWidth || viewportPx.value;
  labelPx.value = Math.min(224, Math.max(130, Math.round(sc.clientWidth * 0.32)));
  if (toggleBtnRef.value) {
    const rect = sc.getBoundingClientRect();
    railPx.value = Math.max(48, Math.ceil(rect.left + sc.clientWidth - toggleBtnRef.value.getBoundingClientRect().left) + 4);
  }
}

let cachedCells: Array<{ node: HTMLElement; left: number; right: number; quarter: boolean; text: string }> = [];
function rebuildCellCache() {
  const root = rootRef.value;
  if (!root) { cachedCells = []; return; }
  cachedCells = Array.from(root.querySelectorAll<HTMLElement>('.axis-q div, .axis-m div')).map((node) => {
    const left = parseFloat(node.style.left);
    return {
      node, left, right: left + parseFloat(node.style.width),
      quarter: node.parentElement?.classList.contains('axis-q') ?? false,
      text: node.textContent || '',
    };
  });
}

function placeAxis() {
  const sc = scRef.value;
  if (!sc) return;
  const label = labelPx.value;
  const rail = railPx.value;
  const start = sc.scrollLeft;
  const end = start + sc.clientWidth - label - rail;
  const g = geom.value;
  const todayX = g.todayX;
  const flag = rootRef.value?.querySelector<HTMLElement>('.today-flag');
  const show = g.inRange && todayX >= start && todayX <= end + rail;
  const center = Math.max(start + 19, Math.min(end - 19, todayX));
  if (flag) {
    flag.hidden = !show;
    flag.style.left = `${center}px`;
  }
  for (const { node, left, right, quarter, text } of cachedCells) {
    let a = Math.max(left, start);
    let b = Math.min(right, end);
    if (quarter && show && a < center + 21 && b > center - 21) {
      if (center - a > b - center) b = center - 21;
      else a = center + 21;
    }
    const visible = b - a >= (quarter ? 32 : 29);
    node.style.visibility = visible ? '' : 'hidden';
    if (!visible) continue;
    node.style.paddingLeft = `${a - left + 3}px`;
    const value = quarter && b - a < 56 ? text.slice(0, 4) : text;
    if (node.textContent !== value) node.textContent = value;
  }
}

function centerToday() {
  const sc = scRef.value;
  if (!sc || !geom.value.inRange) return;
  sc.scrollLeft = Math.max(0, geom.value.todayX - (sc.clientWidth - labelPx.value) / 2);
  placeAxis();
}

function setZoom(next: number) {
  const clamped = Math.min(3, Math.max(0.6, Math.round(next * 10000) / 10000));
  if (clamped === zoom.value) return;
  const sc = scRef.value;
  const before = geom.value;
  const clientW = sc ? sc.clientWidth : viewportPx.value;
  const scrollLeftBefore = sc ? sc.scrollLeft : 0;
  const centerTrackX = scrollLeftBefore + clientW / 2 - before.label;
  zoom.value = clamped;
  void nextTick(() => {
    measure();
    if (sc) {
      const after = geom.value;
      const nextCenterTrackX = centerTrackX * (after.monthWidth / before.monthWidth);
      sc.scrollLeft = nextCenterTrackX - (clientW / 2 - after.label);
    }
    rebuildCellCache();
    placeAxis();
  });
}

function panTimeline(delta: number) {
  const sc = scRef.value;
  if (!sc) return;
  sc.scrollLeft = sc.scrollLeft + delta;
  placeAxis();
}

function onScrollKeydown(event: KeyboardEvent) {
  if (event.isComposing || event.altKey || event.ctrlKey || event.metaKey) return;
  const target = event.target as HTMLElement | null;
  if (target && ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName)) return;
  const step = Math.max(80, Math.round((scRef.value?.clientWidth || 800) * 0.12));
  if (event.key === 'ArrowLeft') {
    event.preventDefault();
    panTimeline(-step);
  } else if (event.key === 'ArrowRight') {
    event.preventDefault();
    panTimeline(step);
  } else if (event.key === '+' || event.key === '=') {
    event.preventDefault();
    setZoom(zoom.value * 1.25);
  } else if (event.key === '-' || event.key === '_') {
    event.preventDefault();
    setZoom(zoom.value / 1.25);
  } else if (event.key === '0') {
    event.preventDefault();
    setZoom(1);
  }
}

function onScroll() {
  placeAxis();
}

const allExpanded = computed(() => {
  const ids = store.indexes.activeModules.map((m) => m.id);
  return ids.length > 0 && ids.every((id) => store.expanded.has(id));
});

function toggleExpandAll() {
  const ids = store.indexes.activeModules.map((m) => m.id);
  const all = allExpanded.value;
  store.expanded.clear();
  if (!all) ids.forEach((id) => store.expanded.add(id));
}

function onBarClick(item: HomeStage, event: MouseEvent) {
  const btn = event.currentTarget as HTMLElement | null;
  if (!btn || !btn.closest('.g-row.mod')) {
    emit('open-stage', item.id);
    return;
  }
  const parent = btn.parentElement;
  const current = item;
  const candidates: HomeStage[] = [];
  if (parent) {
    const nodes = Array.from(parent.querySelectorAll<HTMLElement>('.bar'));
    for (const node of nodes) {
      const id = Number(node.dataset.stage);
      const other = id === current.id ? current : store.indexes.stageById.get(id);
      if (!other) continue;
      if (node !== btn && node.offsetTop !== btn.offsetTop) continue;
      if ((other.planStart || '') > (current.planEnd || '') || (other.planEnd || '') < (current.planStart || '')) continue;
      if (event.detail) {
        const box = node.getBoundingClientRect();
        if (!(event.clientX >= box.left && event.clientX < box.right)) continue;
      }
      candidates.push(other);
    }
  }
  if (candidates.length >= 2) emit('choose-stages', candidates, current.id);
  else emit('open-stage', item.id);
}

function showBarTip(event: FocusEvent) {
  const target = event.target as HTMLElement | null;
  if (!target || !target.matches('.bar[data-compact]') || !tipRef.value) return;
  const sc = scRef.value;
  if (!sc) return;
  const r = target.getBoundingClientRect();
  const pane = sc.getBoundingClientRect();
  if (r.right < pane.left + labelPx.value || r.left > pane.right || r.bottom < pane.top + 46 || r.top > pane.bottom) {
    tipHidden.value = true;
    return;
  }
  tipText.value = target.title;
  tipHidden.value = false;
  void nextTick(() => {
    if (!tipRef.value) return;
    const tw = tipRef.value.offsetWidth, th = tipRef.value.offsetHeight;
    tipPos.value = {
      left: Math.max(10, Math.min(r.left, window.innerWidth - tw - 10)),
      top: r.top > th + 10 ? r.top - th - 6 : r.bottom + 6,
    };
  });
}

function hideBarTip() {
  tipHidden.value = true;
}

let initialCentered = false;
watch(() => [geom.value.modViews.length, geom.value.width], () => {
  void nextTick(() => {
    measure();
    rebuildCellCache();
    if (!initialCentered && geom.value.inRange) {
      centerToday();
      initialCentered = true;
    }
    placeAxis();
  });
}, { immediate: true });

watch(() => store.loaded, (v) => {
  if (v && !initialCentered) {
    void nextTick(() => {
      measure();
      rebuildCellCache();
      centerToday();
      initialCentered = true;
    });
  }
});

let resizeObs: ResizeObserver | null = null;
onMounted(() => {
  measure();
  rebuildCellCache();
  placeAxis();
  if (typeof ResizeObserver !== 'undefined' && scRef.value) {
    resizeObs = new ResizeObserver(() => {
      measure();
      placeAxis();
    });
    resizeObs.observe(scRef.value);
  }
});

onBeforeUnmount(() => {
  resizeObs?.disconnect();
});

const names = computed(() => store.mentionNames);
const labelStyle = computed(() => ({ width: `${labelPx.value}px` }));

interface ScheduleTableRow {
  id: number;
  moduleId: number;
  moduleName: string;
  stageName: string;
  statusText: string;
  planStart: string;
  planEnd: string;
  owner: string;
  progressText: string;
}

const scheduleTableRows = computed<ScheduleTableRow[]>(() => {
  const rows: ScheduleTableRow[] = [];
  for (const mv of geom.value.modViews) {
    for (const b of mv.bars) {
      const s = b.s;
      rows.push({
        id: s.id,
        moduleId: mv.m.id,
        moduleName: mdText(mv.m.name),
        stageName: mdText(stageName(s)),
        statusText: STATUS_TEXT[s.status] || s.status,
        planStart: s.planStart || '',
        planEnd: s.planEnd || '',
        owner: s.owner || '—',
        progressText: s.progress != null ? `${s.progress}%` : '—',
      });
    }
  }
  return rows;
});
</script>

<template>
  <section class="gantt-wrap" aria-label="项目排期" @keydown="onSectionKeydown">
    <div class="gantt-tools">
      <button
        id="gantt-toggle"
        ref="toggleBtnRef"
        type="button"
        aria-label="图例与工具"
        aria-controls="gantt-actions"
        :aria-expanded="actionsOpen"
        :title="zoom === 1 ? '项目排期工具和图例' : `项目排期工具和图例 · 当前缩放 ${Math.round(zoom * 100)}%`"
        @click="actionsOpen = !actionsOpen"
      >
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 7h4m4 0h10M3 17h10m4 0h4" /><circle cx="9" cy="7" r="2" /><circle cx="15" cy="17" r="2" /></svg>
        <span class="gantt-toggle-text">图例与工具</span>
      </button>
      <button
        id="gantt-table-toggle"
        ref="tableToggleRef"
        type="button"
        aria-label="查看排期表格"
        aria-controls="gantt-schedule-table-panel"
        :aria-expanded="tableOpen"
        @click="tableOpen = !tableOpen"
      >
        排期表
      </button>
      <div v-show="actionsOpen" id="gantt-actions" class="gantt-actions" role="group" aria-labelledby="timeline-title">
        <div class="gantt-actions-head">
          <h2 id="timeline-title">项目排期</h2>
          <div class="gantt-legend" aria-label="甘特图图例">
            <span>已逾期</span><span>7 天内到期</span><span>推算排期</span>
          </div>
        </div>
        <div class="gantt-actions-body">
          <div class="tool-group">
            <button type="button" class="btn ghost" id="manage-modules" @click="emit('manage-modules')">管理模块</button>
            <button type="button" class="btn ghost" id="expand-all" aria-controls="gantt" :aria-expanded="allExpanded" @click="toggleExpandAll">{{ allExpanded ? '收起全部' : '展开全部' }}</button>
          </div>
          <div class="tool-group">
            <button type="button" class="btn ghost" id="jump-today" :disabled="!geom.inRange" :title="geom.inRange ? '定位至项目今天 ' + geom.today : '今天不在当前排期范围内'" @click="centerToday">今天</button>
            <button type="button" class="btn ghost" id="zoom-out" aria-label="缩小时间轴" :disabled="zoom <= 0.6 + 1e-6" @click="setZoom(zoom / 1.25)">−</button>
            <button type="button" class="btn ghost" id="zoom-reset" aria-label="重置时间轴缩放" title="恢复默认比例" @click="setZoom(1)">{{ Math.round(zoom * 100) }}%</button>
            <button type="button" class="btn ghost" id="zoom-in" aria-label="放大时间轴" :disabled="zoom >= 3 - 1e-6" @click="setZoom(zoom * 1.25)">＋</button>
          </div>
        </div>
        <p class="gantt-keyboard-help" data-testid="gantt-keyboard-help">
          键盘操作：聚焦时间轴后按 <kbd>←</kbd> <kbd>→</kbd> 方向键平移时间轴，<kbd>+</kbd> 放大、<kbd>-</kbd> 缩小、<kbd>0</kbd> 重置缩放；按 <kbd>Tab</kbd> 切换模块与阶段条目，<kbd>Enter</kbd> 或空格打开详情；按 <kbd>Esc</kbd> 关闭提示框、特性面板或本工具面板。「今天」标记线表示项目当前日期。
        </p>
      </div>
    </div>
    <div v-if="schedulePart.error" class="gantt-error-banner" role="alert" data-testid="gantt-error">
      <div class="gantt-error-text">
        <strong v-if="schedulePart.status === 401">登录状态已失效（401），无法加载排期数据。</strong>
        <strong v-else-if="schedulePart.status === 403">当前账号没有查看排期数据的权限（403），请联系管理员开通权限。</strong>
        <strong v-else>甘特排期加载失败：{{ schedulePart.error }}</strong>
        <span v-if="schedulePart.loaded">当前甘特条显示上次更新数据。</span>
        <span v-else>未显示伪造排期或空计划，请重试。</span>
        <span v-if="schedulePart.status === 401 || schedulePart.status === 403" class="gantt-auth-links">
          <a v-if="schedulePart.status === 401" href="/?reauth=1" class="gantt-auth-link">重新认证</a>
          <a href="/" class="gantt-auth-link">返回首页</a>
        </span>
      </div>
      <button type="button" class="btn tiny" id="gantt-retry" data-testid="gantt-retry" :disabled="schedulePart.loading" @click="store.loadSchedule">重试</button>
    </div>
    <div v-show="!tipHidden" id="gantt-tip" ref="tipRef" role="tooltip" :style="{ left: tipPos.left + 'px', top: tipPos.top + 'px' }">{{ tipText }}</div>
    <div id="gantt-scroll" ref="scRef" class="gantt-scroll" tabindex="0" aria-label="甘特图，可滚动查看排期" :aria-busy="schedulePart.loading || corePart.loading || ganttInitialLoading" :style="{ '--label': labelPx + 'px' }" @scroll.passive="onScroll" @keydown="onScrollKeydown">
      <div id="gantt" ref="rootRef" class="gantt" :style="scheduleShowGrid ? { width: (geom.label + geom.width + geom.rail) + 'px' } : undefined" @focusin="showBarTip" @focusout="hideBarTip">
        <template v-if="scheduleShowGrid">
          <div class="g-row g-head">
            <div class="g-label" :style="labelStyle">模块 / 阶段<span class="cnt">已完成</span></div>
            <div class="g-track">
              <div class="axis-q"><div v-for="(q, i) in geom.quarters" :key="'q' + i" :style="{ left: q.left + 'px', width: q.width + 'px' }">{{ q.text }}</div></div>
              <div class="axis-m"><div v-for="(m, i) in geom.months" :key="'m' + i" :data-month-index="m.monthIndex" :style="{ left: m.left + 'px', width: m.width + 'px' }">{{ m.text }}</div></div>
              <span v-if="geom.inRange" class="today-flag" :style="{ left: geom.todayX + 'px' }">今天</span>
            </div>
          </div>
          <div class="grid-overlay">
            <i v-for="(cell, i) in geom.grid" :key="'g' + i" :class="{ q: cell.q }" :style="{ left: cell.left + 'px' }"></i>
            <span v-if="geom.inRange" class="today-line" :style="{ left: geom.todayX + 'px' }"></span>
          </div>
          <template v-for="item in geom.modViews" :key="item.m.id">
            <div class="g-row mod" :style="{ '--lanes': item.lanes } as CSSProperties" :data-mod="item.m.id">
              <button type="button" class="g-label" :data-toggle="item.m.id"
                @mouseenter="showFeatures($event, item.m)" @mousemove="showFeatures($event, item.m)"
                @mouseleave="hideFeatures" @focus="showFeatures($event, item.m)" @blur="hideFeatures"
                :aria-describedby="featureId === item.m.id && item.m.keyFeatures?.length ? 'module-features' : undefined" :aria-expanded="store.expanded.has(item.m.id)" :aria-controls="'children-' + item.m.id" @click="store.toggleExpanded(item.m.id)">
                <span class="caret" aria-hidden="true">›</span><span class="name" :title="item.m.keyFeatures?.length ? undefined : mdText(item.m.name)" v-html="mdInline(item.m.name, names)"></span>
                <span class="cnt" title="已完成 / 适用且有截止日的阶段">{{ item.m.plannedCount ? item.m.doneCount + '/' + item.m.plannedCount : '—' }}</span>
              </button>
              <div class="g-track">
                <button
                  v-for="b in item.bars"
                  :key="b.s.id"
                  type="button"
                  :class="b.cls"
                  :style="barStyle(b)"
                  :data-stage="b.s.id"
                  :data-compact="b.compact ? '' : undefined"
                  :title="b.tip"
                  :aria-label="b.ariaLabel"
                  @click="onBarClick(b.s, $event)"
                >
                  <span v-if="b.captionCls" :class="b.captionCls">{{ b.abbr }}</span>
                  <span v-if="b.mark" class="bar-mark"><svg class="tick" viewBox="0 0 16 16" aria-hidden="true"><path d="M3 8.4l3.3 3.3L13 4.9" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" /></svg></span>
                </button>
                <span v-for="(ov, i) in item.overlays" :key="'ov' + i" class="bar-overlap" :style="{ left: ov.left + 'px', width: ov.w + 'px', top: ov.top + 'px' }" aria-hidden="true"></span>
                <span v-if="item.emptyNote" class="bar-note">{{ item.emptyNote }}</span>
              </div>
            </div>
            <div :id="'children-' + item.m.id">
              <template v-if="store.expanded.has(item.m.id)">
                <div v-for="s in item.stages" :key="s.id" class="g-row stg">
                  <div class="g-label">
                    <button type="button" class="name entry-heading" :data-stage="s.id" :title="mdText(stageName(s))" @click="emit('open-stage', s.id)" v-html="mdInline(stageName(s), names)"></button>
                    <span class="cnt">{{ s.planEnd ? fmtMD(s.planEnd) : '未排期' }}</span>
                    <button type="button" class="stage-del" :data-del-stage="s.id" title="删除阶段" :aria-label="'删除阶段 ' + mdText(stageName(s))" @click="emit('delete-stage', s)">×</button>
                  </div>
                  <div class="g-track">
                    <button
                      v-if="geom.stageBarMap.get(s.id)"
                      type="button"
                      :class="geom.stageBarMap.get(s.id)!.cls"
                      :style="barStyle(geom.stageBarMap.get(s.id)!)"
                      :data-stage="s.id"
                      :data-compact="geom.stageBarMap.get(s.id)!.compact ? '' : undefined"
                      :title="geom.stageBarMap.get(s.id)!.tip"
                      :aria-label="geom.stageBarMap.get(s.id)!.ariaLabel"
                      @click="emit('open-stage', s.id)"
                    >
                      <span v-if="geom.stageBarMap.get(s.id)!.captionCls" :class="geom.stageBarMap.get(s.id)!.captionCls">{{ geom.stageBarMap.get(s.id)!.abbr }}</span>
                      <span v-if="geom.stageBarMap.get(s.id)!.mark" class="bar-mark"><svg class="tick" viewBox="0 0 16 16" aria-hidden="true"><path d="M3 8.4l3.3 3.3L13 4.9" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" /></svg></span>
                    </button>
                    <span v-else class="bar-note">{{ scheduleNote(s) }}</span>
                  </div>
                </div>
                <div class="g-row stg add-stage">
                  <button type="button" class="g-label" :data-add-stage="item.m.id" @click="emit('add-stage', item.m.id)">＋ 新增阶段</button>
                </div>
              </template>
            </div>
          </template>
        </template>
        <div v-else-if="scheduleShowErrorOnly" class="empty-mini" data-testid="gantt-error-placeholder" style="padding:60px">排期加载失败，未显示排期条。请点击上方「重试」重新加载排期分区。</div>
        <div v-else-if="ganttInitialLoading" class="empty-mini gantt-loading" data-testid="gantt-loading" style="padding:60px">
          <UiSkeleton :lines="4" />
          <p>正在加载模块与排期…</p>
        </div>
        <div v-else-if="coreModuleErrorOnly" class="empty-mini" data-testid="gantt-module-error" style="padding:60px">模块元数据加载失败，暂无法显示模块排期；请使用上方核心分区的「重试」恢复。</div>
        <div v-else class="empty-mini" data-testid="gantt-empty" style="padding:60px"><span>{{ store.indexes.modulesWithStages.length ? '所有模块均已归档，当前尚无排期。' : '尚无模块与排期数据（暂无模块）。' }}</span><button type="button" class="btn tiny" id="gantt-add-module" @click="emit('manage-modules')">{{ store.indexes.modulesWithStages.length ? '管理模块' : '新增模块' }}</button></div>
      </div>
    </div>
    <div v-if="tableOpen" id="gantt-schedule-table-panel" class="gantt-table-panel" data-testid="gantt-schedule-table-panel">
      <div class="gantt-table-head">
        <h3 id="gantt-table-title">排期数据表</h3>
        <button type="button" class="btn tiny" id="gantt-table-close" @click="closeScheduleTable">关闭排期表</button>
      </div>
      <div class="gantt-table-scroll" role="region" aria-label="排期表格滚动区" tabindex="0">
        <table class="gantt-schedule-table">
          <caption>项目排期数据表（与当前甘特图排期一致，共 {{ scheduleTableRows.length }} 个已排期阶段）</caption>
          <thead>
            <tr>
              <th scope="col">模块名称</th>
              <th scope="col">阶段名称</th>
              <th scope="col">状态</th>
              <th scope="col">计划开始日期</th>
              <th scope="col">计划完成日期</th>
              <th scope="col">负责人</th>
              <th scope="col">进度</th>
              <th scope="col">详情</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in scheduleTableRows" :key="row.id" :data-table-stage="row.id" :data-module-id="row.moduleId">
              <td>{{ row.moduleName }}</td>
              <td>{{ row.stageName }}</td>
              <td>{{ row.statusText }}</td>
              <td>{{ row.planStart }}</td>
              <td>{{ row.planEnd }}</td>
              <td>{{ row.owner }}</td>
              <td>{{ row.progressText }}</td>
              <td><button type="button" class="btn tiny" :data-table-open-stage="row.id" @click="emit('open-stage', row.id)">打开详情</button></td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
    <Teleport to="body">
      <div v-if="featureModule?.keyFeatures?.length" id="module-features" ref="featureTip" role="tooltip"
        :style="floatingStyles" @mouseenter="keepFeatures" @mouseleave="hideFeatures">
        <strong>{{ mdText(featureModule.name) }} · 关键功能</strong>
        <ul><li v-for="(point, i) in featureModule.keyFeatures" :key="i">{{ point }}</li></ul>
      </div>
    </Teleport>
  </section>
</template>

<style scoped>
#module-features {
  z-index: var(--theme-z-dialog); max-width: min(370px, 80vw); max-height: 45dvh; overflow: auto;
  overflow-wrap: anywhere; padding: 12px 16px; border: 1px solid var(--line); border-radius: 10px;
  background: var(--card); color: var(--text); box-shadow: var(--theme-shadow-lg); font-size: 14px; line-height: 1.65;
}
#module-features ul { list-style: disc; padding-left: 18px; margin: 6px 0 0; }

.gantt-tools { gap: 6px; }
#gantt-table-toggle {
  position: relative;
  z-index: calc(var(--theme-z-popover) + 1);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  height: 32px;
  min-width: 36px;
  margin: 0;
  padding: 0 10px;
  pointer-events: auto;
  cursor: pointer;
  color: var(--primary);
  font-size: 12px;
  font-weight: 550;
  line-height: 1;
  white-space: nowrap;
  border: 1px solid transparent;
  border-radius: var(--radius-sm);
  background: transparent;
  box-shadow: none;
}
#gantt-table-toggle:hover,
#gantt-table-toggle:focus-visible,
#gantt-table-toggle[aria-expanded="true"] {
  background: var(--tint);
  border-color: var(--theme-accent-border);
}
#gantt-table-toggle:focus-visible,
#gantt-toggle:focus-visible {
  outline: 2px solid var(--focus-ring, var(--primary));
  outline-offset: 2px;
}
.gantt-wrap .gantt-scroll:focus-visible {
  outline: 2px solid var(--focus-ring, var(--primary));
  outline-offset: -2px;
}
#zoom-out, #zoom-reset, #zoom-in { min-width: 30px; min-height: 28px; padding: 4px 8px; }
#zoom-out:focus-visible, #zoom-reset:focus-visible, #zoom-in:focus-visible,
.gantt-actions .btn:focus-visible, #gantt-retry:focus-visible {
  outline: 2px solid var(--focus-ring, var(--primary));
  outline-offset: 2px;
}
.gantt-keyboard-help {
  margin: 0;
  padding-top: 8px;
  border-top: 1px solid var(--theme-glass-line, var(--line));
  color: var(--text);
  font-size: 12px;
  line-height: 1.7;
}
.gantt-keyboard-help kbd {
  display: inline-block;
  min-width: 18px;
  padding: 0 4px;
  border: 1px solid var(--line);
  border-radius: 4px;
  background: var(--surface);
  color: var(--text);
  font-family: inherit;
  font-size: 11px;
  text-align: center;
}
.gantt .bar { scroll-margin-left: calc(var(--label, 224px) + 16px); scroll-margin-right: 24px; }
.gantt-error-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px 12px;
  margin: 44px 8px 8px;
  padding: 10px 12px;
  border: 1px solid var(--danger);
  border-radius: var(--radius-sm);
  background: var(--surface);
  color: var(--text);
  font-size: 13px;
}
.gantt-error-text { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 10px; }
.gantt-auth-links { display: inline-flex; gap: 12px; }
.gantt-auth-link { color: var(--primary); text-decoration: underline; }
.gantt-auth-link:focus-visible { outline: 2px solid var(--focus-ring, var(--primary)); outline-offset: 2px; }
.gantt-loading p { margin: 10px 0 0; color: var(--text-2); font-size: 13px; }
.gantt-table-panel {
  padding: 12px;
  border-top: 1px solid var(--line);
  border-radius: 0 0 var(--radius) var(--radius);
  background: var(--surface);
  color: var(--text);
}
.gantt-table-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 8px; }
.gantt-table-head h3 { margin: 0; font-size: 14px; color: var(--text); }
.gantt-table-scroll { max-height: 50dvh; overflow: auto; border: 1px solid var(--line); border-radius: var(--radius-sm); background: var(--surface); }
.gantt-table-scroll:focus-visible { outline: 2px solid var(--focus-ring, var(--primary)); outline-offset: -2px; }
.gantt-schedule-table { width: 100%; border-collapse: collapse; background: var(--surface); color: var(--text); font-size: 13px; }
.gantt-schedule-table caption { padding: 8px 10px; text-align: left; font-weight: 600; color: var(--text); background: var(--surface); }
.gantt-schedule-table th, .gantt-schedule-table td {
  padding: 8px 10px;
  border-bottom: 1px solid var(--line);
  text-align: left;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.gantt-schedule-table thead th { position: sticky; top: 0; z-index: 1; background: var(--surface-subtle, var(--surface)); color: var(--text); font-weight: 600; }
</style>
