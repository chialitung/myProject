<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { createSavedView, fetchViews, updateSavedView, type DashboardSummaryData } from '../../api/modules';
import { fetchDashboardSummary } from '../../api/modules';
import type { SavedViewData } from '../../api/modules';
import { useToast } from '../../composables/useToast';
import { useDrawerStack } from '../../components/layout/useDrawerStack';
import { UiBadge, UiButton, UiSkeleton, UiTag } from '../../components/ui';
import { localToday, STAGE_STATUS_LABELS, STATUS_LABELS } from '../records/format';
import { applyViewExtras, registerViewExtras, unregisterViewExtras } from '../views/viewExtras';

interface DashLayout {
  order: string[];
  hidden: string[];
  spans: Record<string, number>;
}

const CARD_DEFS = [
  { id: 'health', title: '项目健康概览' },
  { id: 'stageStatus', title: '阶段状态分布' },
  { id: 'riskStatus', title: '风险状态统计' },
  { id: 'ownerLoad', title: '负责人负荷 Top 10' },
  { id: 'dueTrend', title: '未来 14 天到期趋势' },
  { id: 'recentAudit', title: '最近动态' },
];

const STORAGE_KEY = 'tm2.dashboard.layout.v1';
const SAVED_ID_KEY = 'tm2.dashboard.savedViewId';

const route = useRoute();
const router = useRouter();
const toast = useToast();
const { push } = useDrawerStack();

const summary = ref<DashboardSummaryData | null>(null);
const loading = ref(true);
const errorText = ref('');
const editing = ref(false);
const savingLayout = ref(false);
const savedViewId = ref<string | null>(null);
const savedViews = ref<SavedViewData[]>([]);

function defaultLayout(): DashLayout {
  return {
    order: CARD_DEFS.map((c) => c.id),
    hidden: [],
    spans: { health: 1, stageStatus: 1, riskStatus: 1, ownerLoad: 1, dueTrend: 1, recentAudit: 1 },
  };
}

function normalizeLayout(raw: unknown): DashLayout {
  const def = defaultLayout();
  if (!raw || typeof raw !== 'object') return def;
  const r = raw as Partial<DashLayout>;
  const order: string[] = [];
  if (Array.isArray(r.order)) {
    for (const id of r.order) if (CARD_DEFS.some((c) => c.id === id) && !order.includes(String(id))) order.push(String(id));
  }
  for (const c of CARD_DEFS) if (!order.includes(c.id)) order.push(c.id);
  const hidden = Array.isArray(r.hidden) ? r.hidden.map(String).filter((id) => CARD_DEFS.some((c) => c.id === id)) : [];
  const spans: Record<string, number> = { ...def.spans, ...(r.spans && typeof r.spans === 'object' ? r.spans : {}) };
  for (const id of Object.keys(spans)) spans[id] = Number(spans[id]) === 2 ? 2 : 1;
  return { order, hidden, spans };
}

function loadStoredLayout(): DashLayout {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (raw) return normalizeLayout(JSON.parse(raw));
  } catch {
    // ignore
  }
  return defaultLayout();
}

const layout = ref<DashLayout>(loadStoredLayout());

try {
  const sid = localStorage.getItem(SAVED_ID_KEY);
  if (sid) savedViewId.value = sid;
} catch {
  // ignore
}

function persistLocal() {
  try { localStorage.setItem(STORAGE_KEY, JSON.stringify(layout.value)); } catch { /* ignore */ }
}

const extrasHandler = {
  getConfig: () => ({ layout: layout.value }),
  applyConfig: (cfg: Record<string, unknown>) => {
    if (cfg.layout) {
      layout.value = normalizeLayout(cfg.layout);
      persistLocal();
    }
  },
};

const visibleCards = computed(() => {
  return layout.value.order
    .filter((id) => !layout.value.hidden.includes(id))
    .map((id) => CARD_DEFS.find((c) => c.id === id))
    .filter((c): c is { id: string; title: string } => Boolean(c));
});

function goTable(query: Record<string, string>) {
  void router.push({ path: '/table', query });
}

function moveCard(id: string, delta: number) {
  const order = layout.value.order.slice();
  const idx = order.indexOf(id);
  const target = idx + delta;
  if (idx < 0 || target < 0 || target >= order.length) return;
  order.splice(idx, 1);
  order.splice(target, 0, id);
  layout.value = { ...layout.value, order };
}

function toggleSpan(id: string) {
  const nextSpans = { ...layout.value.spans, [id]: layout.value.spans[id] === 2 ? 1 : 2 };
  layout.value = { ...layout.value, spans: nextSpans };
}

function setHidden(id: string, hidden: boolean) {
  const set = new Set(layout.value.hidden);
  if (hidden) set.add(id); else set.delete(id);
  layout.value = { ...layout.value, hidden: Array.from(set) };
}

async function refreshViews() {
  try {
    const res = await fetchViews('dashboard');
    savedViews.value = res.data || [];
    return savedViews.value;
  } catch {
    return [];
  }
}

async function restoreSavedLayoutOnMount() {
  const viewParam = typeof route.query.view === 'string' ? route.query.view : null;
  const targetId = viewParam || savedViewId.value;
  if (!targetId) return;
  try {
    const list = await refreshViews();
    const found = list.find((v) => v.id === targetId);
    if (found?.config?.layout) {
      layout.value = normalizeLayout(found.config.layout);
      savedViewId.value = found.id;
      persistLocal();
    }
  } catch {
    // keep local layout
  }
}

watch(
  () => route.query.view,
  (v) => {
    const id = typeof v === 'string' ? v : null;
    if (id && id !== savedViewId.value) void restoreSavedLayoutOnMount();
  },
);

async function saveLayoutToBackend() {
  persistLocal();
  savingLayout.value = true;
  try {
    const list = await refreshViews();
    const cfg = { route: '/dashboard', query: {}, layout: layout.value };
    if (savedViewId.value && list.some((v) => v.id === savedViewId.value)) {
      await updateSavedView(savedViewId.value, { config: cfg });
    } else {
      const res = await createSavedView({ name: '仪表盘自定义布局', view_kind: 'dashboard', config: cfg, is_default: false });
      savedViewId.value = res.data.id;
      try { localStorage.setItem(SAVED_ID_KEY, res.data.id); } catch { /* ignore */ }
      await router.replace({ path: '/dashboard', query: { ...route.query, view: res.data.id } });
    }
    toast.success('仪表盘布局已保存', 2000);
  } catch (err) {
    toast.error((err as Error)?.message || '布局保存失败', undefined, () => void saveLayoutToBackend());
  } finally {
    savingLayout.value = false;
  }
}

const today = localToday();
const maxTrendCount = computed(() => Math.max(1, ...(summary.value?.due_trend.map((d) => d.count) ?? [1])));
const maxOwnerCount = computed(() => Math.max(1, ...(summary.value?.owner_load.map((o) => o.count) ?? [1])));
const maxStageCount = computed(() => Math.max(1, ...(summary.value?.stage_status.map((s) => s.count) ?? [1])));
const maxRiskCount = computed(() => Math.max(1, ...(summary.value?.risk_status.map((r) => r.count) ?? [1])));

const ringDash = computed(() => {
  const rate = summary.value?.health.completion_rate ?? 0;
  const c = 2 * Math.PI * 48;
  return `${(rate * c).toFixed(1)} ${c.toFixed(1)}`;
});

function openAudit(item: DashboardSummaryData['recent_audit'][number]) {
  if (['task', 'risk', 'agenda'].includes(item.entity_kind) && /^\d+$/.test(item.entity_id)) {
    void push(`${item.entity_kind}:${item.entity_id}`);
  }
}


onMounted(async () => {
  registerViewExtras('dashboard', extrasHandler);
  void loadSummary();
  await restoreSavedLayoutOnMount();
});

async function loadSummary() {
  loading.value = true;
  errorText.value = '';
  try {
    const res = await fetchDashboardSummary();
    summary.value = res.data;
  } catch (err) {
    errorText.value = (err as Error)?.message || '仪表盘数据加载失败';
  } finally {
    loading.value = false;
  }
}

onBeforeUnmount(() => unregisterViewExtras('dashboard', extrasHandler));
</script>

<template>
  <div class="dash-view" data-testid="dashboard-view" data-view-root="dashboard" :data-loading="loading ? 'true' : 'false'">
    <header class="dash-header">
      <div class="dash-title-wrap">
        <h1 class="view-title">仪表盘</h1>
        <UiTag v-if="layout.hidden.length" variant="neutral" class="tabular">隐藏 {{ layout.hidden.length }} 张卡片</UiTag>
      </div>
      <div class="dash-actions">
        <UiButton v-if="editing" size="sm" variant="primary" :loading="savingLayout" data-testid="dashboard-save-layout" @click="saveLayoutToBackend">保存布局到后端</UiButton>
        <UiButton size="sm" variant="secondary" data-testid="dashboard-edit-btn" @click="editing = !editing">{{ editing ? '完成编辑' : '编辑布局' }}</UiButton>
        <UiButton size="sm" variant="ghost" @click="loadSummary">刷新</UiButton>
      </div>
    </header>

    <div v-if="editing && layout.hidden.length" class="hidden-cards-bar surface-card" data-testid="hidden-cards-bar">
      <span class="hc-label">显示卡片：</span>
      <button
        v-for="id in layout.hidden"
        :key="id"
        type="button"
        class="hc-chip"
        :data-testid="`card-show-${id}`"
        @click="setHidden(id, false)"
      >+ {{ CARD_DEFS.find((c) => c.id === id)?.title }}</button>
    </div>

    <p v-if="errorText" class="dash-error" role="alert">{{ errorText }}</p>
    <UiSkeleton v-if="loading && !summary" :lines="8" class="surface-card dash-skeleton" />

    <div class="dash-grid" data-testid="dashboard-grid">
      <article
        v-for="card in visibleCards"
        :key="card.id"
        class="dash-card surface-card"
        :class="{ 'span-full': layout.spans[card.id] === 2 }"
        :data-card-id="card.id"
        :data-testid="`dash-card-${card.id}`"
      >
        <header class="dash-card-head">
          <h2 class="dash-card-title">{{ card.title }}</h2>
          <div v-if="editing" class="card-edit-ops">
            <button type="button" :data-testid="`card-span-${card.id}`" @click="toggleSpan(card.id)">{{ layout.spans[card.id] === 2 ? '半宽' : '全宽' }}</button>
            <button type="button" :aria-label="`上移 ${card.title}`" :data-testid="`card-up-${card.id}`" @click="moveCard(card.id, -1)">↑</button>
            <button type="button" :aria-label="`下移 ${card.title}`" :data-testid="`card-down-${card.id}`" @click="moveCard(card.id, 1)">↓</button>
            <button type="button" :data-testid="`card-hide-${card.id}`" @click="setHidden(card.id, true)">隐藏</button>
          </div>
        </header>

        <template v-if="summary">
          <!-- Health overview -->
          <div v-if="card.id === 'health'" class="health-body">
            <div class="ring-wrap">
              <svg viewBox="0 0 112 112" width="108" height="108" aria-hidden="true">
                <circle cx="56" cy="56" r="48" class="ring-bg" />
                <circle cx="56" cy="56" r="48" class="ring-val" :stroke-dasharray="ringDash" />
              </svg>
              <div class="ring-center tabular">{{ Math.round(summary.health.completion_rate * 100) }}%</div>
            </div>
            <div class="health-metrics">
              <button type="button" class="metric-row" data-testid="dash-health-task" @click="goTable({ kind: 'task' })">
                <span>工作项总数</span><strong class="tabular">{{ summary.health.task_count }}</strong>
              </button>
              <button type="button" class="metric-row" data-testid="dash-health-doing" @click="goTable({ kind: 'task', status: 'doing' })">
                <span>进行中</span><strong class="tabular info-text">{{ summary.health.doing_count }}</strong>
              </button>
              <button type="button" class="metric-row" data-testid="dash-health-overdue" @click="goTable({ overdue: '1' })">
                <span>逾期工作项</span><strong class="tabular danger-text">{{ summary.health.overdue_count }}</strong>
              </button>
            </div>
          </div>

          <!-- Stage status -->
          <div v-else-if="card.id === 'stageStatus'" class="bar-list">
            <button
              v-for="s in summary.stage_status"
              :key="s.status"
              type="button"
              class="bar-row"
              :data-stage-status="s.status"
              @click="router.push({ path: '/board', query: { group: 'stage' } })"
            >
              <span class="bar-label">{{ STAGE_STATUS_LABELS[s.status] || s.status }}</span>
              <span class="bar-track"><span class="bar-fill stage-fill" :style="{ width: `${Math.max(2, (s.count / maxStageCount) * 100)}%` }" /></span>
              <span class="bar-num tabular">{{ s.count }}</span>
            </button>
            <p v-if="!summary.stage_status.length" class="empty-note">暂无阶段数据</p>
          </div>

          <!-- Risk status -->
          <div v-else-if="card.id === 'riskStatus'" class="bar-list">
            <button
              v-for="r in summary.risk_status"
              :key="r.status"
              type="button"
              class="bar-row"
              :data-risk-status="r.status"
              :data-count="r.count"
              :data-testid="`dash-risk-bar-${r.status}`"
              @click="goTable({ kind: 'risk', status: r.status })"
            >
              <span class="bar-label">{{ STATUS_LABELS[r.status] || r.status }}</span>
              <span class="bar-track"><span class="bar-fill risk-fill" :class="`rf-${r.status}`" :style="{ width: `${Math.max(2, (r.count / maxRiskCount) * 100)}%` }" /></span>
              <span class="bar-num tabular">{{ r.count }}</span>
            </button>
          </div>

          <!-- Owner load -->
          <div v-else-if="card.id === 'ownerLoad'" class="bar-list">
            <button
              v-for="(o, idx) in summary.owner_load"
              :key="o.owner"
              type="button"
              class="bar-row"
              :data-owner="o.owner"
              :data-count="o.count"
              :data-testid="`dash-owner-bar-${idx}`"
              @click="goTable(o.owner === '未分配' ? { kind: 'task', status: 'todo,doing' } : { kind: 'task', status: 'todo,doing', owner: o.owner })"
            >
              <span class="bar-label owner-label">{{ o.owner }}</span>
              <span class="bar-track">
                <span class="bar-fill owner-fill" :style="{ width: `${Math.max(2, (o.count / maxOwnerCount) * 100)}%` }" />
                <span class="bar-subfill" :style="{ width: `${Math.max(0, (o.doing_count / maxOwnerCount) * 100)}%` }" />
              </span>
              <span class="bar-num tabular">{{ o.count }}</span>
            </button>
          </div>

          <!-- Due trend -->
          <div v-else-if="card.id === 'dueTrend'" class="trend-wrap">
            <div class="trend-bars">
              <button
                v-for="d in summary.due_trend"
                :key="d.date"
                type="button"
                class="trend-col"
                :data-testid="`dash-trend-${d.date}`"
                :data-date="d.date"
                :data-count="d.count"
                @click="goTable({ kind: 'task', status: 'todo,doing', date_from: d.date, date_to: d.date })"
              >
                <span class="trend-num tabular">{{ d.count || '' }}</span>
                <span class="trend-bar-holder">
                  <span class="trend-bar" :class="{ 'is-today': d.date === today }" :style="{ height: `${Math.max(3, Math.round((d.count / maxTrendCount) * 112))}px` }" />
                </span>
                <span class="trend-date tabular">{{ d.date.slice(5) }}</span>
              </button>
            </div>
          </div>

          <!-- Recent audit -->
          <ul v-else-if="card.id === 'recentAudit'" class="audit-list">
            <li v-for="item in summary.recent_audit.slice(0, 10)" :key="item.id">
              <button
                type="button"
                class="audit-btn"
                :data-audit-entity="`${item.entity_kind}:${item.entity_id}`"
                @click="openAudit(item)"
              >
                <span class="audit-type">{{ item.command_type }}</span>
                <span class="audit-entity tabular">{{ item.entity_kind }}:{{ item.entity_id }}</span>
                <span class="audit-time tabular">{{ (item.created_at || '').slice(5, 16).replace('T', ' ') }}</span>
              </button>
            </li>
          </ul>
        </template>
      </article>
    </div>
  </div>
</template>

<style scoped>
.dash-view { padding: var(--space-5) var(--space-6); display: flex; flex-direction: column; gap: var(--space-4); }
.dash-header { display: flex; align-items: center; justify-content: space-between; }
.dash-title-wrap { display: flex; align-items: center; gap: var(--space-3); }
.view-title { margin: 0; font-size: var(--fs-xl); color: var(--ink); font-weight: 600; }
.dash-actions { display: flex; gap: var(--space-2); }
.hidden-cards-bar { display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-2); padding: var(--space-2) var(--space-4); }
.hc-label { font-size: var(--fs-xs); color: var(--secondary); }
.hc-chip { border: 1px dashed var(--line-strong); background: var(--surface); color: var(--primary); font-size: var(--fs-xs); border-radius: var(--radius-pill); padding: 2px 10px; }
.dash-error { color: var(--danger); font-size: var(--fs-sm); margin: 0; }
.dash-skeleton { padding: var(--space-6); }
.dash-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--space-4); align-items: start; }
.dash-card { padding: var(--space-4) var(--space-5); display: flex; flex-direction: column; gap: var(--space-4); min-height: 250px; }
.dash-card.span-full { grid-column: span 2; }
.dash-card-head { display: flex; align-items: center; justify-content: space-between; }
.dash-card-title { margin: 0; font-size: var(--fs-md); color: var(--ink); font-weight: 600; }
.card-edit-ops { display: flex; gap: var(--space-1); }
.card-edit-ops button { border: 1px solid var(--line); background: var(--surface); color: var(--secondary); font-size: var(--fs-xs); border-radius: 4px; padding: 2px 6px; }
.health-body { display: flex; align-items: center; gap: var(--space-7); }
.ring-wrap { position: relative; width: 108px; height: 108px; flex-shrink: 0; }
.ring-bg { fill: none; stroke: var(--neutral-soft); stroke-width: 10; }
.ring-val { fill: none; stroke: var(--primary); stroke-width: 10; stroke-linecap: round; transform: rotate(-90deg); transform-origin: 56px 56px; }
.ring-center { position: absolute; inset: 0; display: flex; align-items: center; justify-content: center; font-size: var(--fs-xl); font-weight: 700; color: var(--primary); }
.health-metrics { flex: 1; display: flex; flex-direction: column; gap: var(--space-2); }
.metric-row { display: flex; align-items: center; justify-content: space-between; padding: var(--space-2) var(--space-3); border: 1px solid var(--line); border-radius: var(--radius-sm); background: var(--surface); color: var(--secondary); font-size: var(--fs-sm); }
.metric-row:hover { background-color: var(--accent-soft); }
.metric-row strong { font-size: var(--fs-lg); color: var(--ink); }
.info-text { color: var(--info) !important; }
.danger-text { color: var(--danger) !important; }
.bar-list { display: flex; flex-direction: column; gap: var(--space-2); }
.bar-row { display: flex; align-items: center; gap: var(--space-3); border: 0; background: transparent; padding: var(--space-1) 0; text-align: left; cursor: pointer; }
.bar-row:hover .bar-label { color: var(--primary); }
.bar-label { width: 88px; flex-shrink: 0; font-size: var(--fs-sm); color: var(--text); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.bar-track { flex: 1; position: relative; height: 14px; background-color: var(--neutral-soft); border-radius: 3px; overflow: hidden; }
.bar-fill { position: absolute; left: 0; top: 0; bottom: 0; background-color: var(--primary); opacity: 0.8; }
.risk-fill.rf-open { background-color: var(--warn); }
.risk-fill.rf-resolved { background-color: var(--ok); }
.risk-fill.rf-ignored { background-color: var(--muted); }
.owner-fill { background-color: var(--primary); opacity: 0.45; }
.bar-subfill { position: absolute; left: 0; top: 0; bottom: 0; background-color: var(--primary); }
.bar-num { width: 40px; text-align: right; font-size: var(--fs-sm); color: var(--ink); font-weight: 600; }
.empty-note { margin: 0; color: var(--muted); font-size: var(--fs-sm); }
.trend-bars { display: flex; align-items: stretch; justify-content: space-between; gap: var(--space-1); height: 168px; }
.trend-col { flex: 1; min-width: 0; display: flex; flex-direction: column; align-items: center; justify-content: flex-end; border: 0; background: transparent; padding: 0; }
.trend-num { font-size: 10px; color: var(--secondary); min-height: 14px; }
.trend-bar-holder { height: 116px; display: flex; align-items: flex-end; justify-content: center; width: 100%; }
.trend-bar { width: 65%; max-width: 24px; border-radius: 3px 3px 0 0; background-color: var(--primary); }
.trend-bar.is-today { background-color: var(--danger); }
.trend-date { font-size: 10px; color: var(--muted); margin-top: 4px; white-space: nowrap; }
.audit-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 2px; }
.audit-btn { width: 100%; display: flex; align-items: center; gap: var(--space-3); border: 0; background: transparent; padding: var(--space-1) 0; font-size: var(--fs-xs); text-align: left; }
.audit-btn:hover { color: var(--primary); }
.audit-type { color: var(--ink); font-weight: 500; min-width: 120px; }
.audit-entity { color: var(--secondary); flex: 1; }
.audit-time { color: var(--muted); }
@media (max-width: 960px) { .dash-grid { grid-template-columns: 1fr; } .dash-card.span-full { grid-column: span 1; } }
</style>
