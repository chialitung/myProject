import type { HomeRisk, HomeTask } from '../../models/home/types';
import type { useHomeBoardStore } from '../../stores/homeBoard';
import { escapeHtml, mdInline, mdText, stageName } from './v1Utils';

export function useHomePaths(store: ReturnType<typeof useHomeBoardStore>) {
  const taskPath = (t?: HomeTask | null) => {
    if (!t) return '';
    const s = t.stageId != null ? store.indexes.stageById.get(t.stageId) : undefined;
    const m = s ? store.indexes.moduleById.get(s.moduleId) : undefined;
    return [m?.name, s ? stageName(s) : ''].filter(Boolean).map((x) => mdText(x)).join(' · ');
  };
  const riskPath = (r: HomeRisk) => {
    const { module: m, stage: s, task: t } = store.indexes.contextOf(r);
    return [m?.name ? mdText(m.name) : '', s ? mdText(stageName(s)) : '', t?.title ? String(t.title) : ''].filter(Boolean).join(' · ');
  };
  const homePathHtml = (row: { moduleId?: number | null; stageId?: number | null; taskId?: number | null; owner?: string }) => {
    const { module: m, stage: s, task: t } = store.indexes.contextOf(row);
    const parts = [m?.name, s ? stageName(s) : '', row.owner].filter(Boolean) as string[];
    const title = [...parts, t?.title].filter(Boolean).map((x) => mdText(x)).join(' · ');
    const html = parts.map((x) => mdInline(x, store.mentionNames)).join(' · ') || '未关联';
    return `<span class="home-path" title="${escapeHtml(title)}">${html}</span>`;
  };

  return { taskPath, riskPath, homePathHtml };
}
