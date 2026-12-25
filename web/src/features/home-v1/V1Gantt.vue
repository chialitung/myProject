<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch, type CSSProperties } from 'vue';
import { useHomeBoardStore } from '../../stores/homeBoard';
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
const tipRef = ref<HTMLElement | null>(null);
const actionsOpen = ref(false);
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
onBeforeUnmount(() => {
  clearTimeout(showTimer);
  clearTimeout(hideTimer);
});

const range = computed(() => {
  const t = store.today;
  let first = '';
  let last = '';
  for (const s of store.board?.stages || []) {
    if (!store.indexes.visibleOnHome(s)) continue;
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
  const months: Array<{ left: number; width: number; text: string }> = [];
  const grid: Array<{ left: number; q: boolean }> = [];
  for (let i = 0; i < count; i += stride) {
    const m = (start + i) % 12;
    const year = Math.floor((start + i) / 12);
    const left = i * monthWidth;
    const cellW = (span: number) => Math.min(count - i, span) * monthWidth;
    grid.push({ left, q: m % 3 === 0 });
    months.push({ left, width: cellW(stride), text: `${m + 1}月` });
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
    const { bars, overlays, lanes } = layoutBars(m.stages);
    const hasPartial = m.stages.some((s) => s.planStart || s.planEnd);
    return { m, bars, overlays, lanes: Math.max(1, lanes), emptyNote: bars.length ? '' : (hasPartial ? '排期不完整' : '未排期') };
  });

  const stageBarMap = new Map<number, BarView>();
  for (const m of store.indexes.activeModules) {
    for (const s of m.stages) {
      const item = plannedBar(s);
      if (item) stageBarMap.set(s.id, makeBar(item));
    }
  }

  return { start, count, monthWidth, width, label, rail, todayX, inRange, today, quarters, months, grid, modViews, stageBarMap };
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
  const clamped = Math.min(3, Math.max(0.6, next));
  if (clamped === zoom.value) return;
  const sc = scRef.value;
  const before = geom.value;
  const viewport = (sc ? sc.clientWidth : viewportPx.value) - before.label;
  const center = before.start + ((sc ? sc.scrollLeft : 0) + viewport / 2) / before.monthWidth;
  zoom.value = clamped;
  void nextTick(() => {
    measure();
    if (sc) {
      const after = geom.value;
      sc.scrollLeft = (center - after.start) * after.monthWidth - (sc.clientWidth - after.label) / 2;
    }
    rebuildCellCache();
    placeAxis();
  });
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
</script>

<template>
  <section class="gantt-wrap" aria-label="项目排期">
    <div class="gantt-tools">
      <button
        id="gantt-toggle"
        ref="toggleBtnRef"
        type="button"
        aria-label="项目排期工具和图例"
        aria-controls="gantt-actions"
        :aria-expanded="actionsOpen"
        :title="zoom === 1 ? '项目排期工具和图例' : `项目排期工具和图例 · 当前缩放 ${Math.round(zoom * 100)}%`"
        @click="actionsOpen = !actionsOpen"
      >
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 7h4m4 0h10M3 17h10m4 0h4" /><circle cx="9" cy="7" r="2" /><circle cx="15" cy="17" r="2" /></svg>
        <span class="gantt-toggle-text">图例与工具</span>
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
            <button type="button" class="btn ghost" id="zoom-out" aria-label="缩小时间轴" :disabled="zoom <= 0.6" @click="setZoom(zoom / 1.25)">−</button>
            <button type="button" class="btn ghost" id="zoom-reset" aria-label="重置时间轴缩放" title="恢复默认比例" @click="setZoom(1)">{{ Math.round(zoom * 100) }}%</button>
            <button type="button" class="btn ghost" id="zoom-in" aria-label="放大时间轴" :disabled="zoom >= 3" @click="setZoom(zoom * 1.25)">＋</button>
          </div>
        </div>
      </div>
    </div>
    <div v-show="!tipHidden" id="gantt-tip" ref="tipRef" role="tooltip" :style="{ left: tipPos.left + 'px', top: tipPos.top + 'px' }">{{ tipText }}</div>
    <div id="gantt-scroll" ref="scRef" class="gantt-scroll" tabindex="0" aria-label="甘特图，可滚动查看排期" :style="{ '--label': labelPx + 'px' }" @scroll.passive="onScroll">
      <div id="gantt" ref="rootRef" class="gantt" :style="geom.modViews.length ? { width: (geom.label + geom.width + geom.rail) + 'px' } : undefined" @focusin="showBarTip" @focusout="hideBarTip">
        <template v-if="geom.modViews.length">
          <div class="g-row g-head">
            <div class="g-label" :style="labelStyle">模块 / 阶段<span class="cnt">已完成</span></div>
            <div class="g-track">
              <div class="axis-q"><div v-for="(q, i) in geom.quarters" :key="'q' + i" :style="{ left: q.left + 'px', width: q.width + 'px' }">{{ q.text }}</div></div>
              <div class="axis-m"><div v-for="(m, i) in geom.months" :key="'m' + i" :style="{ left: m.left + 'px', width: m.width + 'px' }">{{ m.text }}</div></div>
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
                @keydown.esc="hideFeatures" :aria-describedby="featureId === item.m.id && item.m.keyFeatures?.length ? 'module-features' : undefined" :aria-expanded="store.expanded.has(item.m.id)" :aria-controls="'children-' + item.m.id" @click="store.toggleExpanded(item.m.id)">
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
                <div v-for="s in item.m.stages" :key="s.id" class="g-row stg">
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
        <div v-else-if="!store.loaded" class="empty-mini" style="padding:60px">正在加载…</div>
        <div v-else class="empty-mini" style="padding:60px">{{ store.indexes.modulesWithStages.length ? '所有模块均已归档。' : '暂无模块。' }}<button type="button" class="btn tiny" id="gantt-add-module" @click="emit('manage-modules')">{{ store.indexes.modulesWithStages.length ? '管理模块' : '新增模块' }}</button></div>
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
</style>
