import { computed, reactive, ref, shallowRef } from 'vue';
import { defineStore } from 'pinia';
import { apiClient } from '../api/client';
import { readStoredBoardPrefs } from '../features/settings/boardPrefLogic';
import type {
  HomeAgenda, HomeBoardData, HomeModule, HomeProgress, HomeRisk, HomeStage, HomeTask,
  MetricItem, StageRowView,
} from '../features/home-v1/types';
import {
  addDays, escapeHtml, fmtMD, mdInline, mdText, metricStage, nextWeekSunday, riskTitle, stageName, taskAlerts,
} from '../features/home-v1/v1Utils';

export type KeyPeriod = 'all' | 'late' | 'week' | 'next';
export type RiskPeriod = 'all' | 'late' | 'soon';

export interface RelationEdge {
  from: string;
  to: string;
  type: string;
  progressId: string | number | null;
  origin: string;
}

export function recordKey(kind: string, id: number | string): string {
  return `${kind}:${id}`;
}

export const useHomeBoardStore = defineStore('homeBoard', () => {
  const board = shallowRef<HomeBoardData | null>(null);
  const revision = ref(0);
  const loading = ref(false);
  const loaded = ref(false);
  const loadError = ref('');
  const sseState = ref<'connecting' | 'open' | 'reconnecting'>('connecting');

  const keyPeriod = ref<KeyPeriod>('all');
  const riskPeriod = ref<RiskPeriod>('all');
  const agendaByDue = ref(false);
  let boardPrefsApplied = false;

  function applyStoredBoardPrefs() {
    if (boardPrefsApplied) return;
    const prefs = readStoredBoardPrefs();
    if (prefs) {
      keyPeriod.value = prefs.workScope;
      agendaByDue.value = prefs.agendaOrder === 'due';
      boardPrefsApplied = true;
    }
  }
  applyStoredBoardPrefs();
  const expanded = reactive(new Set<number>());
  const openRiskDetails = reactive(new Set<number>());

  const today = computed(() => board.value?.today || new Date().toISOString().slice(0, 10));
  const mentionNames = computed(() => {
    const names: string[] = [];
    for (const p of board.value?.stakeholders || []) {
      if (p.name) names.push(p.name);
      for (const alias of p.aliases || []) if (alias) names.push(alias);
    }
    return [...new Set(names)].sort((a, b) => b.length - a.length);
  });

  const indexes = computed(() => {
    const b = board.value;
    const modules: HomeModule[] = b?.modules || [];
    const stages: HomeStage[] = b?.stages || [];
    const tasks: HomeTask[] = b?.tasks || [];
    const risks: HomeRisk[] = b?.risks || [];
    const agenda: HomeAgenda[] = b?.agenda || [];

    const moduleById = new Map(modules.map((m) => [m.id, m]));
    const stageById = new Map(stages.map((s) => [s.id, s]));
    const taskById = new Map(tasks.map((t) => [t.id, t]));
    const riskById = new Map(risks.map((r) => [r.id, r]));
    const agendaById = new Map(agenda.map((a) => [a.id, a]));

    const group = <T, K>(list: T[], keyOf: (item: T) => K, cmp?: (a: T, b: T) => number) => {
      const map = new Map<K, T[]>();
      for (const item of list) {
        const k = keyOf(item);
        const arr = map.get(k);
        if (arr) arr.push(item); else map.set(k, [item]);
      }
      if (cmp) for (const arr of map.values()) arr.sort(cmp);
      return map;
    };

    const stagesByModule = group(stages, (s) => s.moduleId, (a, b2) => (a.seq || 0) - (b2.seq || 0));
    const tasksByStage = group(tasks, (t) => t.stageId ?? -1, (a, b2) => String(a.dueDate || '9999').localeCompare(String(b2.dueDate || '9999')));
    const risksByTask = group(risks, (r) => r.taskId ?? -1);

    const sortedModules = [...modules].sort((a, b2) => (a.orderNo || 0) - (b2.orderNo || 0));
    const modulesWithStages: StageRowView[] = sortedModules.map((m) => {
      const list = stagesByModule.get(m.id) || [];
      const planned = list.filter(metricStage);
      return {
        ...m,
        stages: list,
        completedCount: list.filter((s) => s.status === 'done').length,
        plannedCount: planned.length,
        doneCount: planned.filter((s) => s.status === 'done').length,
      };
    });

    const contextOf = (row: { moduleId?: number | null; stageId?: number | null; taskId?: number | null }) => {
      const task = row.taskId != null ? taskById.get(row.taskId) : undefined;
      const stage = stageById.get((row.stageId ?? task?.stageId) || -1);
      const mod = moduleById.get((row.moduleId || stage?.moduleId || task?.moduleId || -1));
      return { task, stage, module: mod };
    };
    const visibleOnHome = (row: { moduleId?: number | null; stageId?: number | null; taskId?: number | null }) =>
      !contextOf(row).module?.archived;

    const t = b?.today || today.value;
    const soon = addDays(t, 7);
    const planned = stages.filter((s) => metricStage(s) && visibleOnHome(s));
    const done = planned.filter((s) => s.status === 'done');
    const pending = planned.filter((s) => s.status !== 'done');
    const percent = planned.length ? Math.round(done.length * 100 / planned.length) : 0;
    const metrics: MetricItem[] = [
      { label: '整体进度', rows: planned, tone: 'progress', icon: 'M11 3a9 9 0 1 0 10 10H11z M14 2v8h8a9 9 0 0 0-8-8' },
      { label: '已完成阶段', rows: done, tone: 'complete', icon: 'M20 12a8 8 0 1 1-6-8M9 11l3 3 9-10' },
      { label: '逾期阶段', rows: pending.filter((s) => (s.planEnd || '') < t), tone: 'danger', icon: 'M12 3a9 9 0 1 0 .01 0M12 8v5m0 3v.1' },
      { label: '7 天内到期', rows: pending.filter((s) => (s.planEnd || '') >= t && (s.planEnd || '') <= soon), tone: 'warn', icon: 'M4 5h16v15H4zM4 10h16M8 3v4m8-4v4m-8 7h4' },
      { label: '待解决风险', rows: risks.filter((r) => r.status === 'open' && visibleOnHome(r)), tone: 'risk', icon: 'M6 21V4c5-4 8 4 14 0v10c-6 4-9-4-14 0' },
    ];

    const until = nextWeekSunday(t);
    const sunday = addDays(until, -7);
    const work = tasks
      .filter((x) => x.status !== 'done' && x.dueDate && x.dueDate <= until && visibleOnHome(x))
      .sort((a, b2) => String(a.dueDate).localeCompare(String(b2.dueDate)));
    const taskBuckets: Record<KeyPeriod, HomeTask[]> = { all: work, late: [], week: [], next: [] };
    for (const x of work) {
      taskBuckets[(x.dueDate || '') < t ? 'late' : (x.dueDate || '') <= sunday ? 'week' : 'next'].push(x);
    }

    const openRisks = risks
      .filter((r) => r.status === 'open' && visibleOnHome(r))
      .sort((a, b2) => String(a.due || '9999').localeCompare(String(b2.due || '9999')));
    const riskBuckets: Record<RiskPeriod, HomeRisk[]> = {
      all: openRisks,
      late: openRisks.filter((r) => r.due && r.due < t),
      soon: openRisks.filter((r) => r.due && r.due >= t && r.due <= soon),
    };

    const pendingAgendas = agenda
      .filter((x) => x.status !== 'done' && visibleOnHome(x))
      .sort((a, b2) => (agendaByDue.value && String(a.dueDate || '9999~').localeCompare(String(b2.dueDate || '9999~'))) || b2.id - a.id);

    const recordByKey = (key: string) => {
      const [type, rawId] = String(key).split(':');
      const id = Number(rawId);
      if (!id || `${type}:${id}` !== key) return null;
      if (type === 'task') return taskById.get(id) || null;
      if (type === 'risk') return riskById.get(id) || null;
      if (type === 'agenda') return agendaById.get(id) || null;
      return null;
    };

    const edges: RelationEdge[] = [];
    const bySig = new Set<string>();
    const addEdge = (from: string, to: string, type: string, origin: string, progressId: string | number | null = null) => {
      if (from === to || !recordByKey(from) || !recordByKey(to)) return;
      const sig = `${from}|${to}|${type}|${progressId || ''}`;
      if (bySig.has(sig)) return;
      bySig.add(sig);
      edges.push({ from, to, type, progressId, origin });
    };
    for (const edge of b?.recordLinks || []) {
      addEdge(edge.from, edge.to, edge.type, 'manual', edge.progressId ?? null);
    }
    for (const item of agenda) {
      const from = recordKey('agenda', item.id);
      for (const id of item.taskIds || []) addEdge(from, recordKey('task', id), 'related', 'legacy');
      for (const id of item.riskIds || []) addEdge(from, recordKey('risk', id), 'related', 'legacy');
    }
    const edgesByKey = new Map<string, RelationEdge[]>();
    for (const edge of edges) {
      for (const ep of [edge.from, edge.to]) {
        const arr = edgesByKey.get(ep);
        if (arr) arr.push(edge); else edgesByKey.set(ep, [edge]);
      }
    }

    const alertItems = tasks
      .filter(visibleOnHome)
      .map((task) => ({ task, alerts: taskAlerts(task, t) }))
      .filter((x) => x.alerts.lateDays || x.alerts.shouldStart || x.alerts.pending)
      .sort((a, b2) => b2.alerts.lateDays - a.alerts.lateDays ||
        String(a.task.planStart || '9999-12-31').localeCompare(String(b2.task.planStart || '9999-12-31')) ||
        a.task.id - b2.task.id);

    return {
      modulesWithStages,
      activeModules: modulesWithStages.filter((m) => !m.archived),
      moduleById, stageById, taskById, riskById, agendaById,
      stagesByModule, tasksByStage, risksByTask,
      contextOf, visibleOnHome,
      metricsBundle: { today: t, soon, planned, done, percent, metrics },
      until, sunday, taskBuckets, riskBuckets, pendingAgendas,
      edges, edgesByKey, recordByKey, alertItems,
    };
  });

  const taskPath = (t?: HomeTask | null) => {
    if (!t) return '';
    const s = t.stageId != null ? indexes.value.stageById.get(t.stageId) : undefined;
    const m = s ? indexes.value.moduleById.get(s.moduleId) : undefined;
    return [m?.name, s ? stageName(s) : ''].filter(Boolean).map((x) => mdText(x)).join(' · ');
  };
  const riskPath = (r: HomeRisk) => {
    const { module: m, stage: s, task: t } = indexes.value.contextOf(r);
    return [m?.name ? mdText(m.name) : '', s ? mdText(stageName(s)) : '', t?.title ? String(t.title) : ''].filter(Boolean).join(' · ');
  };
  const homePathHtml = (row: { moduleId?: number | null; stageId?: number | null; taskId?: number | null; owner?: string }) => {
    const { module: m, stage: s, task: t } = indexes.value.contextOf(row);
    const parts = [m?.name, s ? stageName(s) : '', row.owner].filter(Boolean) as string[];
    const title = [...parts, t?.title].filter(Boolean).map((x) => mdText(x)).join(' · ');
    const html = parts.map((x) => mdInline(x, mentionNames.value)).join(' · ') || '未关联';
    return `<span class="home-path" title="${escapeHtml(title)}">${html}</span>`;
  };

  const syncLabel = computed(() => (sseState.value === 'reconnecting' ? '重连中' : '已自动同步'));
  const syncDotState = computed(() => (sseState.value === 'reconnecting' ? 'syncing' : 'synced'));

  let inflight: Promise<void> | null = null;
  let pendingAgain = false;
  let debounceTimer: ReturnType<typeof setTimeout> | null = null;
  let eventSource: EventSource | null = null;

  async function doLoadOnce(): Promise<void> {
    loading.value = true;
    try {
      const res = await apiClient.get<HomeBoardData>('/home-board');
      board.value = res.data;
      revision.value = res.revision ?? revision.value;
      loaded.value = true;
      loadError.value = '';
    } catch (err) {
      loadError.value = err instanceof Error ? err.message : '看板数据加载失败';
      throw err;
    } finally {
      loading.value = false;
    }
  }

  function load(): Promise<void> {
    applyStoredBoardPrefs();
    if (inflight) {
      pendingAgain = true;
      return inflight;
    }
    inflight = (async () => {
      try {
        do {
          pendingAgain = false;
          await doLoadOnce();
        } while (pendingAgain);
      } finally {
        inflight = null;
      }
    })();
    return inflight.catch(() => undefined);
  }

  function scheduleLoad() {
    if (debounceTimer !== null) clearTimeout(debounceTimer);
    debounceTimer = setTimeout(() => {
      debounceTimer = null;
      void load();
    }, 200);
  }

  function startRealtime() {
    if (eventSource || typeof window === 'undefined' || typeof EventSource === 'undefined') return;
    const source = new EventSource('/api/v2/events');
    eventSource = source;
    const onNotice = (event: MessageEvent) => {
      try {
        const parsed = JSON.parse(String(event.data || '{}')) as { revision?: number };
        if (typeof parsed.revision === 'number' && parsed.revision > revision.value) scheduleLoad();
      } catch {
        // ignore non-JSON frames
      }
    };
    source.onopen = () => {
      if (eventSource === source) sseState.value = 'open';
    };
    source.onerror = () => {
      if (eventSource === source) sseState.value = 'reconnecting';
    };
    source.onmessage = onNotice;
    source.addEventListener('revision', onNotice as EventListener);
  }

  function stopRealtime() {
    if (debounceTimer !== null) {
      clearTimeout(debounceTimer);
      debounceTimer = null;
    }
    if (eventSource) {
      eventSource.close();
      eventSource = null;
    }
    sseState.value = 'connecting';
  }

  function toggleExpanded(id: number) {
    if (expanded.has(id)) expanded.delete(id); else expanded.add(id);
  }

  function edgesFor(key: string): RelationEdge[] {
    return indexes.value.edgesByKey.get(key) || [];
  }

  function relatedCount(key: string): number {
    const peers = new Set(edgesFor(key).map((e) => (e.from === key ? e.to : e.from)));
    return peers.size;
  }

  return {
    board, revision, loading, loaded, loadError, sseState, today, mentionNames,
    keyPeriod, riskPeriod, agendaByDue, expanded, openRiskDetails,
    indexes, taskPath, riskPath, homePathHtml,
    syncLabel, syncDotState,
    load, startRealtime, stopRealtime, scheduleLoad, toggleExpanded, edgesFor, relatedCount,
    riskTitle,
  };
});
