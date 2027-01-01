import type {
  HomeAgenda, HomeBoardData, HomeModule, HomeRisk, HomeStage, HomeTask, MetricItem, RelationEdge, StageRowView,
} from './types';
import { addDays, metricStage, taskAlerts } from './schedule';

const byDueAsc = <T>(dueOf: (item: T) => string | null | undefined) => (a: T, b: T): number => {
  const da = dueOf(a) || '';
  const db = dueOf(b) || '';
  if (!da) return db ? 1 : 0;
  if (!db) return -1;
  return da.localeCompare(db);
};

export function recordKey(kind: string, id: number | string): string {
  return `${kind}:${id}`;
}

type RawStageRow = Record<string, unknown>;

export function normalizeScheduleStage(raw: RawStageRow): HomeStage {
  const id = Number(raw.id);
  const moduleId = Number(raw.moduleId ?? raw.module_id);
  if (!Number.isFinite(id) || !Number.isFinite(moduleId) || id <= 0 || moduleId <= 0) {
    throw new Error('排期数据缺少有效的阶段或模块标识');
  }
  const camel = 'moduleId' in raw || 'planStart' in raw || 'stageKey' in raw;
  const strOrNull = (v: unknown) => (typeof v === 'string' && v ? v : null);
  return {
    id,
    moduleId,
    seq: Number(camel ? raw.seq ?? 0 : raw.seq ?? raw.order_no ?? 0) || 0,
    stageKey: String(camel ? raw.stageKey ?? '' : raw.stage_key ?? ''),
    name: (raw.name as string | null | undefined) ?? null,
    status: String(raw.status || 'not_started'),
    planStart: strOrNull(camel ? raw.planStart : raw.plan_start),
    planEnd: strOrNull(camel ? raw.planEnd : raw.plan_end),
    actualStart: strOrNull(camel ? raw.actualStart : raw.actual_start),
    actualEnd: strOrNull(camel ? raw.actualEnd : raw.actual_end),
    progress: Number(raw.progress ?? 0) || 0,
    isEstimated: camel ? (raw.isEstimated as number | boolean | undefined) ?? 0 : Number(raw.is_estimated ?? 0) || 0,
    nextAction: (camel ? raw.nextAction : raw.next_action) as string | null | undefined ?? null,
    note: (raw.note as string | null | undefined) ?? null,
    archived: Boolean(raw.archived),
    orderNo: Number(camel ? raw.orderNo ?? 0 : raw.order_no ?? 0) || 0,
  };
}

export function buildHomeIndexes(b: HomeBoardData | null, today: string) {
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

  const t = b?.today || today;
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

  const workTasks = tasks
    .filter((x) => x.status !== 'done' && visibleOnHome(x))
    .sort(byDueAsc((x) => x.dueDate));

  const openRisks = risks
    .filter((r) => (r.status === 'open' || r.status === 'doing') && visibleOnHome(r))
    .sort(byDueAsc((r) => r.due));

  const pendingAgendas = agenda
    .filter((x) => (x.status === 'open' || x.status === 'doing') && visibleOnHome(x))
    .sort(byDueAsc((x) => x.dueDate));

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
    workTasks, openRisks, pendingAgendas,
    edges, edgesByKey, recordByKey, alertItems,
  };
}
