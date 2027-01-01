import type { HomeStage, HomeTask } from './types';

export const DAY = 86400000;

export function dstr(dt: Date): string {
  const p = (n: number) => String(n).padStart(2, '0');
  return `${dt.getFullYear()}-${p(dt.getMonth() + 1)}-${p(dt.getDate())}`;
}

export function addDays(iso: string, n: number): string {
  const d = new Date(+iso.slice(0, 4), +iso.slice(5, 7) - 1, +iso.slice(8, 10));
  d.setDate(d.getDate() + n);
  return dstr(d);
}

export const metricStage = (stage: HomeStage) => Boolean(stage.planEnd) && stage.status !== 'na';

export function taskAlerts(task: HomeTask, today: string) {
  const done = task.status === 'done';
  const overdue = !done && Boolean(task.dueDate) && (task.dueDate || '') < today;
  const shouldStart = task.status === 'todo' && Boolean(task.planStart) && (task.planStart || '') <= today;
  const pending = !done && Boolean(task.sourceProgress || task.needInfo) && (!task.owner || !task.dueDate);
  const lateDays = overdue ? (Date.parse(today) - Date.parse(task.dueDate || '')) / DAY : 0;
  return { lateDays, shouldStart, pending };
}
