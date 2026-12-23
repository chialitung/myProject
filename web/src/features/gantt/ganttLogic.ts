import type { GanttRowData } from '../../api/modules';
import { addDays, diffDays } from '../records/format';

export type GanttScale = 'day' | 'week' | 'month';

export const GANTT_ROW_HEIGHT = 32;
export const GANTT_TREE_WIDTH = 280;
export const SCALE_CONFIG: Record<GanttScale, { pxPerDay: number; tickDays: number; label: string }> = {
  day: { pxPerDay: 36, tickDays: 1, label: '日' },
  week: { pxPerDay: 120 / 7, tickDays: 7, label: '周' },
  month: { pxPerDay: 6, tickDays: 30, label: '月' },
};

export function pxPerDayForScale(scale: GanttScale): number {
  return SCALE_CONFIG[scale].pxPerDay;
}

export function dateToX(dateStr: string, rangeStart: string, scale: GanttScale): number {
  return diffDays(rangeStart, dateStr) * pxPerDayForScale(scale);
}

export function xToDate(x: number, rangeStart: string, scale: GanttScale): string {
  return addDays(rangeStart, Math.round(x / pxPerDayForScale(scale)));
}

export function barGeometry(
  start: string | null | undefined,
  end: string | null | undefined,
  rangeStart: string,
  scale: GanttScale,
  fallbackStart: string,
): { x: number; width: number } {
  const s = start || end || fallbackStart;
  const e = end || start || s;
  const sAdj = diffDays(rangeStart, s) < diffDays(rangeStart, e) || s <= e ? s : e;
  const eAdj = s <= e ? e : s;
  const x = dateToX(sAdj, rangeStart, scale);
  const width = Math.max(6, (diffDays(sAdj, eAdj) + 1) * pxPerDayForScale(scale) - 2);
  return { x, width };
}

export interface GanttVisibleRow {
  row: GanttRowData;
  depth: number;
  hasChildren: boolean;
  expanded: boolean;
}

export function computeVisibleRows(
  rows: GanttRowData[],
  expandedModules: ReadonlySet<string>,
  expandedStages: ReadonlySet<string>,
): GanttVisibleRow[] {
  const childrenCount = new Map<string, number>();
  for (const r of rows) {
    if (r.parent_key) childrenCount.set(r.parent_key, (childrenCount.get(r.parent_key) ?? 0) + 1);
  }
  const out: GanttVisibleRow[] = [];
  let moduleOpen = true;
  for (const row of rows) {
    if (row.kind === 'module') {
      moduleOpen = expandedModules.has(row.key);
      out.push({
        row,
        depth: 0,
        hasChildren: (childrenCount.get(row.key) ?? 0) > 0,
        expanded: moduleOpen,
      });
    } else if (row.kind === 'stage') {
      if (!moduleOpen) continue;
      const open = expandedStages.has(row.key);
      out.push({
        row,
        depth: 1,
        hasChildren: (childrenCount.get(row.key) ?? 0) > 0,
        expanded: open,
      });
    } else {
      if (!moduleOpen) continue;
      const pk = row.parent_key ?? '';
      if (pk.startsWith('stage:')) {
        if (!expandedStages.has(pk)) continue;
      } else if (pk.startsWith('module:')) {
        if (!expandedModules.has(pk)) continue;
      }
      out.push({
        row,
        depth: pk.startsWith('stage:') ? 2 : 1,
        hasChildren: false,
        expanded: false,
      });
    }
  }
  return out;
}

export function shiftGanttTaskDates(
  row: { plan_start?: string | null; due_date?: string | null; start?: string | null; end?: string | null },
  deltaDays: number,
): { plan_start: string; due_date: string; start: string; end: string } {
  const baseStart = row.plan_start || row.start || '';
  const baseEnd = row.due_date || row.end || baseStart;
  return {
    plan_start: addDays(baseStart, deltaDays),
    due_date: addDays(baseEnd, deltaDays),
    start: addDays(baseStart, deltaDays),
    end: addDays(baseEnd, deltaDays),
  };
}

export interface ScaleTick {
  key: string;
  x: number;
  width: number;
  label: string;
}

export function buildScaleTicks(start: string, end: string, scale: GanttScale): ScaleTick[] {
  const cfg = SCALE_CONFIG[scale];
  const totalDays = Math.max(1, diffDays(start, end) + 1);
  const ticks: ScaleTick[] = [];
  if (scale === 'month') {
    let cursor = start.slice(0, 7) + '-01';
    if (cursor < start) cursor = addDays(cursor, 32).slice(0, 7) + '-01';
    const pushMonth = (mStart: string) => {
      const next = mStart.slice(8, 10) === '01' ? nextMonthStart(mStart) : addDays(mStart, 30);
      const visStart = mStart < start ? start : mStart;
      const visEnd = next > end ? end : next;
      if (visStart > visEnd) return;
      const x = dateToX(visStart, start, scale);
      const w = (diffDays(visStart, visEnd) + (visEnd === end ? 1 : 0)) * cfg.pxPerDay;
      ticks.push({ key: mStart, x, width: Math.max(24, w), label: mStart.slice(0, 7) });
    };
    pushMonth(cursor);
    while (true) {
      const last = ticks[ticks.length - 1];
      const nextStart = last ? nextMonthStart(last.key) : cursor;
      if (diffDays(start, nextStart) >= totalDays) break;
      pushMonth(nextStart);
      if (ticks.length > 400) break;
    }
    return ticks;
  }
  for (let offset = 0; offset < totalDays; offset += cfg.tickDays) {
    const d = addDays(start, offset);
    const label = scale === 'day' ? d.slice(5) : `${d.slice(5)} 周`;
    ticks.push({
      key: d,
      x: offset * cfg.pxPerDay,
      width: cfg.tickDays * cfg.pxPerDay,
      label,
    });
  }
  return ticks;
}

function nextMonthStart(ymd: string): string {
  const [y, m] = ymd.slice(0, 7).split('-').map(Number);
  const nm = m === 12 ? 1 : m + 1;
  const ny = m === 12 ? y + 1 : y;
  return `${ny}-${String(nm).padStart(2, '0')}-01`;
}
