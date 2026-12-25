import { describe, expect, it } from 'vitest';
import {
  defaultTableFilters,
  filtersToApiParams,
  parseTableQuery,
  serializeTableQuery,
} from '../table/filterCodec';
import {
  buildKanbanMovePlan,
  buildKanbanColumns,
  defaultKanbanDateRange,
  itemMatchesColumn,
  queryForColumn,
} from '../kanban/kanbanLogic';
import { addDays, isRecordDone, localToday, statusesForKind } from '../records/format';
import {
  barGeometry,
  computeVisibleRows,
  dateToX,
  pxPerDayForScale,
  shiftGanttTaskDates,
} from '../gantt/ganttLogic';
import { computeNeighborSet, filterEdgesByTypes } from '../graph/graphLogic';
import { moveColumnKey, normalizeColumnConfig, replaceRowByKey } from '../table/columnConfig';
import type { GanttRowData } from '../../api/modules';
import type { ModuleNode, RecordStatus } from '../../api/types';

describe('filterCodec', () => {
  it('round-trips canonical filter state', () => {
    const f = { ...defaultTableFilters(), kind: 'task', status: 'todo,doing', module_id: 3, stage_id: 12, owner: '张三', q: '上线', date_from: '2026-12-01', date_to: '2026-12-31', need_info: 1, sort: 'due_date', order: 'desc' as const };
    expect(parseTableQuery(serializeTableQuery(f))).toEqual(f);
    const overdue = { ...defaultTableFilters(), overdue: true };
    expect(parseTableQuery(serializeTableQuery(overdue))).toEqual(overdue);
  });

  it('translates overdue KPI drilldown into exact backend filters', () => {
    const params = filtersToApiParams(parseTableQuery({ overdue: '1' }));
    expect(params.kind).toBe('task');
    expect(params.status).toBe('todo,doing');
    expect(params.date_to).toBe(addDays(localToday(), -1));
  });
});

describe('kanbanLogic', () => {
  const modules: ModuleNode[] = [
    { id: 1, name: 'M1', order_no: 1, stages: [{ id: 11, module_id: 1, stage_key: 'dev', name: '开发', status: 'in_progress', progress: 10, order_no: 1 }] },
    { id: 2, name: 'M2', order_no: 2, stages: [{ id: 21, module_id: 2, stage_key: 'st', name: '测试', status: 'not_started', progress: 0, order_no: 1 }] },
  ];

  it('defaults to the 21-day range from previous Monday to next Sunday starting on Monday', () => {
    expect(defaultKanbanDateRange('2026-12-25')).toEqual({ date_from: '2026-12-14', date_to: '2027-01-03' });
    expect(defaultKanbanDateRange('2026-12-21')).toEqual({ date_from: '2026-12-14', date_to: '2027-01-03' });
    expect(defaultKanbanDateRange('2026-12-27')).toEqual({ date_from: '2026-12-14', date_to: '2027-01-03' });
    const crossYear = defaultKanbanDateRange('2027-01-04');
    expect(crossYear).toEqual({ date_from: '2026-12-28', date_to: '2027-01-17' });
    const spanDays = (Date.parse(`${crossYear.date_to}T00:00:00Z`) - Date.parse(`${crossYear.date_from}T00:00:00Z`)) / 86_400_000 + 1;
    expect(spanDays).toBe(21);
  });

  it('builds only status or module columns and queries and matches module columns', () => {
    const withArchived: ModuleNode[] = [
      ...modules,
      { id: 3, name: 'M3', order_no: 3, archived: true, stages: [] },
    ];
    expect(buildKanbanColumns('module', ['task'], withArchived)).toEqual([
      { key: '1', label: 'M1', sublabel: '模块' },
      { key: '2', label: 'M2', sublabel: '模块' },
    ]);
    expect(queryForColumn('module', '2')).toEqual({ module_id: 2 });
    const item = { id: 1, kind: 'task' as const, title: 'a', status: 'todo' as const, stage_id: 11, module_id: 1, revision: 1 };
    expect(itemMatchesColumn('module', '1', item)).toBe(true);
    expect(itemMatchesColumn('module', '2', item)).toBe(false);
    expect(buildKanbanMovePlan('module', '1', item, modules)).toMatchObject({ ok: false, reason: '已在目标模块' });
    expect(buildKanbanMovePlan('module', '3', item, modules)).toMatchObject({ ok: false });
  });

  it('asks for stage pick on cross-module stage mismatch and builds normalized status moves', () => {
    const item = { id: 1, kind: 'task' as const, title: 'a', status: 'todo' as const, stage_id: 11, module_id: 1, revision: 1 };
    const cross = buildKanbanMovePlan('module', '2', item, modules);
    expect(cross.ok).toBe(false);
    if (!cross.ok) expect(cross.needsStagePick?.moduleId).toBe(2);
    expect(buildKanbanMovePlan('status', 'resolved', item, modules).ok).toBe(false);
    expect(buildKanbanMovePlan('status', 'done', item, modules)).toMatchObject({ ok: true, changes: { status: 'done' }, targetStatus: 'done' });
  });

  it('keeps current stage inside target module without stage pick', () => {
    const item = { id: 2, kind: 'task' as const, title: 'b', status: 'todo' as const, stage_id: 11, module_id: 1, revision: 1 };
    const dualStageModules: ModuleNode[] = [
      modules[0],
      { id: 2, name: 'M2', order_no: 2, stages: [{ id: 11, module_id: 1, stage_key: 'uat', name: '共享', status: 'in_progress', progress: 10, order_no: 1 }] },
    ];
    const plan = buildKanbanMovePlan('module', '2', { ...item, stage_id: 11 }, dualStageModules);
    expect(plan).toEqual({ ok: true, changes: { module_id: 2 } });
  });

  it('always builds exactly the three normalized status columns', () => {
    for (const kinds of [['task'] as const, ['risk'] as const, ['task', 'risk', 'agenda'] as const]) {
      expect(buildKanbanColumns('status', [...kinds], modules)).toEqual([
        { key: 'todo', label: '待办' },
        { key: 'doing', label: '进行中' },
        { key: 'done', label: '已完成' },
      ]);
    }
  });

  it('queries status unions per selected kinds so task-only never queries open or resolved', () => {
    expect(queryForColumn('status', 'todo', ['task'])).toEqual({ status: 'todo' });
    expect(queryForColumn('status', 'done', ['task'])).toEqual({ status: 'done' });
    expect(queryForColumn('status', 'todo', ['risk'])).toEqual({ status: 'open' });
    expect(queryForColumn('status', 'done', ['risk'])).toEqual({ status: 'resolved,ignored' });
    expect(queryForColumn('status', 'todo', ['task', 'risk', 'agenda'])).toEqual({ status: 'todo,open' });
    expect(queryForColumn('status', 'doing', ['task', 'risk', 'agenda'])).toEqual({ status: 'doing' });
    expect(queryForColumn('status', 'done', ['task', 'risk', 'agenda'])).toEqual({ status: 'done,resolved,ignored' });
  });

  it('normalizes itemMatchesColumn by kind and completion status', () => {
    const row = (kind: 'task' | 'risk' | 'agenda', status: RecordStatus) => ({ id: 1, kind, title: 'x', status, revision: 1 });
    expect(itemMatchesColumn('status', 'todo', row('risk', 'open'))).toBe(true);
    expect(itemMatchesColumn('status', 'todo', row('agenda', 'open'))).toBe(true);
    expect(itemMatchesColumn('status', 'todo', row('task', 'todo'))).toBe(true);
    expect(itemMatchesColumn('status', 'doing', row('risk', 'doing'))).toBe(true);
    expect(itemMatchesColumn('status', 'doing', row('agenda', 'doing'))).toBe(true);
    expect(itemMatchesColumn('status', 'done', row('risk', 'resolved'))).toBe(true);
    expect(itemMatchesColumn('status', 'done', row('risk', 'ignored'))).toBe(true);
    expect(itemMatchesColumn('status', 'done', row('risk', 'open'))).toBe(false);
    expect(statusesForKind('risk')).toEqual(['open', 'doing', 'resolved', 'ignored']);
    expect(statusesForKind('agenda')).toEqual(['open', 'doing', 'done']);
    expect(isRecordDone('risk', 'resolved')).toBe(true);
    expect(isRecordDone('risk', 'ignored')).toBe(true);
    expect(isRecordDone('risk', 'doing')).toBe(false);
  });

  it('maps todo/doing by kind, leaves risk done choice to dialog, and ignores same-column drops', () => {
    const row = (kind: 'task' | 'risk' | 'agenda', status: RecordStatus) => ({ id: 1, kind, title: 'x', status, revision: 1 });
    expect(buildKanbanMovePlan('status', 'doing', row('risk', 'open'), modules)).toMatchObject({ ok: true, changes: { status: 'doing' } });
    expect(buildKanbanMovePlan('status', 'todo', row('risk', 'doing'), modules)).toMatchObject({ ok: true, changes: { status: 'open' } });
    expect(buildKanbanMovePlan('status', 'todo', row('agenda', 'doing'), modules)).toMatchObject({ ok: true, changes: { status: 'open' } });
    expect(buildKanbanMovePlan('status', 'todo', row('task', 'doing'), modules)).toMatchObject({ ok: true, changes: { status: 'todo' } });

    const riskDone = buildKanbanMovePlan('status', 'done', row('risk', 'doing'), modules);
    expect(riskDone).toMatchObject({ ok: true, changes: {}, targetStatus: 'done' });
    if (riskDone.ok) expect('status' in riskDone.changes).toBe(false);
    expect(buildKanbanMovePlan('status', 'done', row('agenda', 'open'), modules)).toMatchObject({ ok: true, changes: { status: 'done' } });

    for (const [kind, status] of [['task', 'todo'], ['risk', 'open'], ['agenda', 'open']] as const) {
      expect(buildKanbanMovePlan('status', 'todo', row(kind, status), modules)).toMatchObject({ ok: false, reason: expect.stringMatching(/^已在/) });
    }
    expect(buildKanbanMovePlan('status', 'done', row('risk', 'resolved'), modules)).toMatchObject({ ok: false, reason: expect.stringMatching(/^已在/) });
  });
});

describe('ganttLogic', () => {
  it('converts dates to pixel positions and scale ratios', () => {
    expect(pxPerDayForScale('day')).toBe(36);
    expect(pxPerDayForScale('week')).toBeCloseTo(120 / 7, 5);
    expect(pxPerDayForScale('month')).toBe(6);
    expect(dateToX('2026-12-12', '2026-12-10', 'day')).toBe(72);
    const g = barGeometry('2026-12-10', '2026-12-12', '2026-12-10', 'day', '2026-12-10');
    expect(g.x).toBe(0);
    expect(g.width).toBe(3 * 36 - 2);
  });

  it('computes visible tree rows from expansion sets and shifts dates', () => {
    const rows: GanttRowData[] = [
      { key: 'module:1', kind: 'module', id: 1, parent_key: null, title: 'M1', start: '2026-12-01', end: '2026-12-20' },
      { key: 'stage:11', kind: 'stage', id: 11, parent_key: 'module:1', title: 'S1', start: '2026-12-01', end: '2026-12-20' },
      { key: 'task:1', kind: 'task', id: 1, parent_key: 'stage:11', title: 'T1', start: '2026-12-05', end: '2026-12-10' },
    ];
    expect(computeVisibleRows(rows, new Set(['module:1']), new Set())).toHaveLength(2);
    const vis = computeVisibleRows(rows, new Set(['module:1']), new Set(['stage:11']));
    expect(vis).toHaveLength(3);
    expect(vis[2].depth).toBe(2);
    expect(shiftGanttTaskDates({ plan_start: '2026-12-05', due_date: '2026-12-10' }, 2)).toEqual({
      plan_start: '2026-12-07', due_date: '2026-12-12', start: '2026-12-07', end: '2026-12-12',
    });
  });
});

describe('graphLogic', () => {
  const edges = [
    { id: 1, from: 'task:1', to: 'task:2', type: 'depends' },
    { id: 2, from: 'task:1', to: 'risk:3', type: 'related' },
  ];
  it('filters edges by legend and computes 1-hop highlight set', () => {
    expect(filterEdgesByTypes(edges, new Set(['depends']))).toHaveLength(1);
    const nb = computeNeighborSet('task:1', edges);
    expect(nb?.has('task:2')).toBe(true);
    expect(nb?.has('risk:3')).toBe(true);
    expect(nb?.has('task:9')).toBe(false);
    expect(computeNeighborSet(null, edges)).toBeNull();
  });
});

describe('columnConfig & optimistic merge', () => {
  it('normalizes, moves columns and replaces only target row reference', () => {
    const base = normalizeColumnConfig([{ key: 'title', visible: false, width: 500 }]);
    expect(base[0]).toEqual({ key: 'title', visible: false, width: 500 });
    expect(base.length).toBeGreaterThan(4);
    const moved = moveColumnKey(base, 1, -1);
    expect(moved[0].key).toBe(base[1].key);
    const rows = [{ kind: 'task', id: 1, title: 'a' }, { kind: 'task', id: 2, title: 'b' }];
    const next = replaceRowByKey(rows, { ...rows[0], title: 'c' });
    expect(next[0].title).toBe('c');
    expect(next[1]).toBe(rows[1]);
  });
});
