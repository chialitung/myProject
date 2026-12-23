<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue';
import { useRouter } from 'vue-router';
import { fetchDashboardSummary, fetchRecords, type DashboardSummaryData } from '../../api/modules';
import type { RecordSummary } from '../../api/types';
import CompletionDialog from '../../components/record/CompletionDialog.vue';
import { useDrawerStack } from '../../components/layout/useDrawerStack';
import { useWorkspaceStore } from '../../stores/workspace';
import { UiBadge, UiButton } from '../../components/ui';
import { openCreateDialog } from '../records/createBus';
import { localToday, statusBadgeVariant, STATUS_LABELS } from '../records/format';
import { cacheRecordSummaries } from '../records/recordCache';
import { useCompletionDialog } from '../records/useCompletionDialog';
import GanttView from '../gantt/GanttView.vue';

const router = useRouter();
const { push } = useDrawerStack();
const workspace = useWorkspaceStore();

const summary = ref<DashboardSummaryData | null>(null);
const summaryLoaded = ref(false);
const summaryError = ref('');

const today = localToday();

async function loadSummary() {
  try {
    const res = await fetchDashboardSummary();
    summary.value = res.data;
    summaryLoaded.value = true;
  } catch (err) {
    summaryError.value = (err as Error)?.message || '汇总加载失败';
  }
}

const kpis = computed(() => {
  const h = summary.value?.health;
  return [
    {
      key: 'total',
      label: '总工作项',
      value: h?.task_count ?? 0,
      sub: h ? `完成率 ${Math.round(h.completion_rate * 100)}% · 已完成 ${h.done_task_count}` : '',
      testId: 'kpi-task-value',
      query: { kind: 'task' },
      tone: 'primary',
    },
    {
      key: 'doing',
      label: '进行中',
      value: h?.doing_count ?? 0,
      sub: '工作项执行中',
      testId: 'kpi-doing-value',
      query: { kind: 'task', status: 'doing' },
      tone: 'info',
    },
    {
      key: 'overdue',
      label: '逾期工作项',
      value: h?.overdue_count ?? 0,
      sub: '超过截止日期未完成',
      testId: 'kpi-overdue-value',
      query: { overdue: '1' },
      tone: 'danger',
    },
    {
      key: 'risk',
      label: '未解决风险',
      value: h?.open_risk_count ?? 0,
      sub: '待应对风险',
      testId: 'kpi-risk-value',
      query: { kind: 'risk', status: 'open' },
      tone: 'warn',
    },
    {
      key: 'agenda',
      label: '开放事项',
      value: h?.open_agenda_count ?? 0,
      sub: '汇报、沟通与决策待办',
      testId: 'kpi-agenda-value',
      query: { kind: 'agenda', status: 'open' },
      tone: 'neutral',
    },
  ];
});

function drillKpi(kpi: { query: Record<string, string | undefined> }) {
  void router.push({ path: '/table', query: kpi.query });
}

interface QueueState {
  key: string;
  title: string;
  emptyLabel: string;
  params: { kind: string; status?: string; sort?: string; order?: 'asc' | 'desc' };
  items: RecordSummary[];
  nextCursor: string | null;
  hasMore: boolean;
  loading: boolean;
  loadingMore: boolean;
  error: string;
}

const queues = reactive<QueueState[]>([
  { key: 'due', title: '近期到期工作项', emptyLabel: '暂无待办工作项', params: { kind: 'task', status: 'todo,doing', sort: 'due_date', order: 'asc' }, items: [], nextCursor: null, hasMore: false, loading: true, loadingMore: false, error: '' },
  { key: 'risk', title: '未解决风险', emptyLabel: '暂无开放风险', params: { kind: 'risk', status: 'open', sort: 'due_date', order: 'asc' }, items: [], nextCursor: null, hasMore: false, loading: true, loadingMore: false, error: '' },
  { key: 'agenda', title: '开放事项', emptyLabel: '暂无开放事项', params: { kind: 'agenda', status: 'open', sort: 'due_date', order: 'asc' }, items: [], nextCursor: null, hasMore: false, loading: true, loadingMore: false, error: '' },
]);

async function loadQueue(q: QueueState, append = false) {
  if (append) {
    if (!q.hasMore || q.loadingMore) return;
    q.loadingMore = true;
  } else {
    q.loading = true;
    q.error = '';
  }
  try {
    const res = await fetchRecords({
      ...q.params,
      limit: 15,
      cursor: append ? q.nextCursor : undefined,
    });
    const incoming = res.data.items ?? [];
    cacheRecordSummaries(incoming, res.revision ?? 0);
    if (append) {
      const existing = new Set(q.items.map((i) => `${i.kind}:${i.id}`));
      const fresh = incoming.filter((i) => !existing.has(`${i.kind}:${i.id}`));
      q.items = [...q.items, ...fresh];
    } else {
      q.items = incoming;
    }
    q.nextCursor = res.data.page?.next_cursor ?? null;
    q.hasMore = Boolean(res.data.page?.has_more);
  } catch (err) {
    q.error = (err as Error)?.message || '列表加载失败';
  } finally {
    q.loading = false;
    q.loadingMore = false;
  }
}

const { completionState, requestCompletion, submitCompletion } = useCompletionDialog();

function quickComplete(q: QueueState, item: RecordSummary) {
  requestCompletion(item, {}, (updated) => {
    q.items = q.items.filter((r) => !(r.id === updated.id && r.kind === updated.kind));
    void loadSummary();
  });
}

function isOverdue(item: RecordSummary): boolean {
  return Boolean(item.due_date && item.due_date < today && item.status !== 'done');
}

onMounted(() => {
  void loadSummary();
  for (const q of queues) void loadQueue(q);
  (window as unknown as Record<string, unknown>).__workbenchInteractive = true;
});
</script>

<template>
  <div class="workbench-view" data-testid="workbench-view" data-view-root="workbench" :data-summary-loaded="summaryLoaded ? 'true' : 'false'">
    <header class="wb-header">
      <div class="wb-title-wrap">
        <h1 class="view-title">工作台总览</h1>
        <span class="module-total-pill tabular" data-testid="module-total">模块 {{ workspace.modules.length }}</span>
      </div>
      <UiButton size="sm" variant="primary" data-testid="wb-create-task" @click="openCreateDialog('task')">新建工作项</UiButton>
    </header>

    <div class="kpi-grid" data-testid="kpi-grid">
      <button
        v-for="kpi in kpis"
        :key="kpi.key"
        type="button"
        class="kpi-card surface-card"
        :data-testid="`kpi-card-${kpi.key}`"
        :data-kpi="kpi.key"
        @click="drillKpi(kpi)"
      >
        <span class="kpi-label">{{ kpi.label }}</span>
        <span class="kpi-value tabular" :class="`tone-${kpi.tone}`" :data-testid="kpi.testId">{{ summaryLoaded ? kpi.value : '—' }}</span>
        <span class="kpi-sub">{{ kpi.sub }}</span>
      </button>
    </div>
    <p v-if="summaryError" class="wb-error" role="alert">{{ summaryError }}</p>

    <section class="wb-gantt surface-card" aria-label="甘特总览">
      <div class="wb-section-head">
        <h2 class="wb-section-title">甘特主线</h2>
        <button type="button" class="more-link" @click="router.push('/gantt')">打开甘特 →</button>
      </div>
      <div class="wb-gantt-body">
        <GanttView compact />
      </div>
    </section>

    <section class="wb-queues" aria-label="工作队列">
      <div v-for="q in queues" :key="q.key" class="queue-card surface-card" :data-queue="q.key" :data-testid="`queue-${q.key}`">
        <div class="queue-head">
          <h2 class="queue-title">{{ q.title }}</h2>
          <span class="queue-count tabular">{{ q.items.length }}</span>
        </div>
        <p v-if="q.error" class="queue-error" role="alert">{{ q.error }}</p>
        <ul v-else class="queue-list">
          <li v-for="item in q.items" :key="`${item.kind}:${item.id}`" class="queue-item" :data-item-key="`${item.kind}:${item.id}`">
            <button type="button" class="queue-open" @click="push(`${item.kind}:${item.id}`)">
              <span class="queue-item-title">{{ item.title }}</span>
              <span class="queue-item-meta">
                <UiBadge v-if="item.kind !== 'task'" :variant="statusBadgeVariant(item.status)" size="sm">{{ STATUS_LABELS[item.status] }}</UiBadge>
                <span v-if="item.owner" class="meta-owner">{{ item.owner }}</span>
                <span class="meta-date tabular" :class="{ 'is-overdue': isOverdue(item) }">{{ item.due_date || item.due || '无日期' }}</span>
              </span>
            </button>
            <button
              v-if="item.status !== 'done' && item.kind !== 'risk'"
              type="button"
              class="quick-done-btn"
              :aria-label="`快速完成 ${item.title}`"
              :data-complete-key="`${item.kind}:${item.id}`"
              @click="quickComplete(q, item)"
            >完成</button>
          </li>
        </ul>
        <p v-if="!q.loading && !q.items.length" class="queue-empty">{{ q.emptyLabel }}</p>
        <div class="queue-footer">
          <UiButton
            v-if="q.hasMore"
            size="sm"
            variant="secondary"
            :loading="q.loadingMore"
            :data-testid="`queue-load-more-${q.key}`"
            @click="loadQueue(q, true)"
          >加载更多</UiButton>
          <span v-else-if="q.items.length" class="queue-all-loaded">已加载全部 {{ q.items.length }} 条</span>
        </div>
      </div>
    </section>

    <CompletionDialog
      :open="completionState.open"
      :item="completionState.item"
      :on-submit="submitCompletion"
      @update:open="(v) => { completionState.open = v; }"
    />
  </div>
</template>

<style scoped>
.workbench-view { padding: var(--space-5) var(--space-6); display: flex; flex-direction: column; gap: var(--space-5); }
.wb-header { display: flex; align-items: center; justify-content: space-between; }
.wb-title-wrap { display: flex; align-items: center; gap: var(--space-3); }
.module-total-pill { font-size: var(--fs-xs); color: var(--secondary); padding: 2px 8px; border-radius: var(--radius-pill); background-color: var(--surface); border: 1px solid var(--line); }
.view-title { margin: 0; font-size: var(--fs-xl); color: var(--ink); font-weight: 600; }
.kpi-grid { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: var(--space-4); }
.kpi-card {
  display: flex; flex-direction: column; align-items: flex-start; gap: var(--space-1);
  padding: var(--space-4) var(--space-5); text-align: left; cursor: pointer; color: var(--text);
  transition: background-color var(--motion-fast) var(--ease-standard);
}
.kpi-card:hover { background-color: var(--accent-soft); }
.kpi-label { font-size: var(--fs-sm); color: var(--secondary); font-weight: 500; }
.kpi-value { font-size: var(--fs-2xl); font-weight: 700; line-height: 1.2; color: var(--ink); }
.kpi-value.tone-danger { color: var(--danger); }
.kpi-value.tone-info { color: var(--info); }
.kpi-value.tone-warn { color: var(--warn); }
.kpi-value.tone-primary { color: var(--primary); }
.kpi-sub { font-size: var(--fs-xs); color: var(--muted); }
.wb-error { margin: 0; color: var(--danger); font-size: var(--fs-sm); }
.wb-gantt { padding: var(--space-4); }
.wb-section-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: var(--space-3); }
.wb-section-title { margin: 0; font-size: var(--fs-md); color: var(--ink); font-weight: 600; }
.more-link { background: none; border: 0; color: var(--primary); font-size: var(--fs-sm); }
.wb-queues { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: var(--space-4); }
.queue-card { display: flex; flex-direction: column; padding: var(--space-4); min-height: 340px; }
.queue-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: var(--space-3); }
.queue-title { margin: 0; font-size: var(--fs-md); color: var(--ink); font-weight: 600; }
.queue-count { font-size: var(--fs-xs); color: var(--secondary); background-color: var(--neutral-soft); padding: 1px 8px; border-radius: var(--radius-pill); }
.queue-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: var(--space-2); }
.queue-item { display: flex; align-items: center; gap: var(--space-2); padding: var(--space-2) var(--space-3); border: 1px solid var(--line); border-radius: var(--radius-sm); background-color: var(--surface); }
.queue-open { flex: 1; min-width: 0; border: 0; background: transparent; padding: 0; text-align: left; display: flex; flex-direction: column; gap: var(--space-1); }
.queue-open:hover .queue-item-title { color: var(--primary); }
.queue-item-title { font-size: var(--fs-sm); color: var(--text); font-weight: 500; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.queue-item-meta { display: flex; align-items: center; gap: var(--space-3); font-size: var(--fs-xs); color: var(--muted); }
.meta-date.is-overdue { color: var(--danger); font-weight: 600; }
.quick-done-btn { flex-shrink: 0; border: 1px solid var(--line); background: var(--surface); color: var(--primary); font-size: var(--fs-xs); border-radius: var(--radius-sm); padding: 2px 8px; }
.quick-done-btn:hover { background-color: var(--accent-soft); }
.queue-empty { margin: var(--space-5) 0; text-align: center; color: var(--muted); font-size: var(--fs-sm); }
.queue-error { color: var(--danger); font-size: var(--fs-sm); }
.queue-footer { margin-top: auto; padding-top: var(--space-3); display: flex; justify-content: center; }
.queue-all-loaded { font-size: var(--fs-xs); color: var(--muted); }
@media (max-width: 1279px) { .kpi-grid { grid-template-columns: repeat(3, minmax(0, 1fr)); } }
@media (max-width: 960px) { .wb-queues { grid-template-columns: 1fr; } }
</style>
