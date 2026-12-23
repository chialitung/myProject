import { describe, expect, it } from 'vitest';
import {
  defaultTableFilters,
  filtersToApiParams,
  parseTableQuery,
  serializeTableQuery,
} from '../table/filterCodec';
import { buildKanbanMovePlan, buildKanbanColumns } from '../kanban/kanbanLogic';
import { addDays, localToday } from '../records/format';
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
import type { ModuleNode } from '../../api/types';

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

  it('builds stage columns excluding archived modules and maps stage move with module_id', () => {
    const cols = buildKanbanColumns('stage', ['task'], modules);
    expect(cols.map((c) => c.key)).toEqual(['11', '21']);
    const plan = buildKanbanMovePlan('stage', '21', { id: 1, kind: 'task', title: 'a', status: 'todo', stage_id: 11, module_id: 1, revision: 1 }, modules);
    expect(plan).toMatchObject({ ok: true, changes: { stage_id: 21, module_id: 2 } });
  });

  it('asks for stage pick on cross-module stage mismatch and validates status by kind', () => {
    const item = { id: 1, kind: 'task' as const, title: 'a', status: 'todo' as const, stage_id: 11, module_id: 1, revision: 1 };
    const cross = buildKanbanMovePlan('module', '2', item, modules);
    expect(cross.ok).toBe(false);
    if (!cross.ok) expect(cross.needsStagePick?.moduleId).toBe(2);
    const badStatus = buildKanbanMovePlan('status', 'resolved', item, modules);
    expect(badStatus.ok).toBe(false);
    const donePlan = buildKanbanMovePlan('status', 'done', item, modules);
    expect(donePlan).toMatchObject({ ok: true, targetStatus: 'done' });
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
