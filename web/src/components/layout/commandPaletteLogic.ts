import type { ThemeName } from '../../api/types';

export interface SearchGroupItem {
  id?: number | string | null;
  kind?: string;
  title?: string;
  name?: string;
  stage_key?: string;
  [key: string]: unknown;
}

export interface SearchResponseData {
  records?: SearchGroupItem[] | null;
  modules?: SearchGroupItem[] | null;
  stages?: SearchGroupItem[] | null;
  requirements?: SearchGroupItem[] | null;
}

export type PaletteItemKind = 'action' | 'record' | 'module' | 'stage' | 'requirement';

export interface PaletteItem {
  id: string;
  kind: PaletteItemKind;
  group: string;
  label: string;
  ref?: string;
  path?: string;
  theme?: ThemeName;
  actionKey?: string;
  badge?: string;
}

export const PAGE_NAMES: Readonly<Record<string, string>> = Object.freeze({
  '/': '项目进展总览',
  '/board': '工作看板',
  '/requirements': '需求管理',
  '/reports': '周报中心',
  '/settings': '配置中心',
});

export function pageNameFor(to: string): string {
  const path = (to || '/').split(/[?#]/, 1)[0] || '/';
  return PAGE_NAMES[path] ?? '';
}

export function backLabelFor(to: string, targetLabel?: string): string {
  if (targetLabel === undefined) {
    const path = (to || '/').split(/[?#]/, 1)[0] || '/';
    if (path === '/') return '返回';
  }
  const name = targetLabel ?? pageNameFor(to);
  return name ? `返回${name}` : '返回';
}

export const VIEW_ACTIONS: ReadonlyArray<{ key: string; label: string; path: string }> = [
  { key: 'view-workbench', label: PAGE_NAMES['/'], path: '/' },
  { key: 'view-board', label: PAGE_NAMES['/board'], path: '/board' },
  { key: 'view-gantt', label: '甘特', path: '/gantt' },
];

export function quickActions(): PaletteItem[] {
  return [
    ...VIEW_ACTIONS.map((item) => ({
      id: item.key,
      kind: 'action' as const,
      group: '快速动作',
      label: item.label,
      path: item.path,
      actionKey: 'navigate',
    })),
    { id: 'theme-jade', kind: 'action', group: '快速动作', label: '青绿主题', actionKey: 'theme', theme: 'jade' },
    { id: 'theme-cranberry', kind: 'action', group: '快速动作', label: '莓红主题', actionKey: 'theme', theme: 'cranberry' },
    { id: 'new-record', kind: 'action', group: '快速动作', label: '新建工作项', path: '/board?create=1', actionKey: 'create' },
  ];
}

export function filterQuickActions(query: string): PaletteItem[] {
  const q = query.trim().toLowerCase();
  const all = quickActions();
  if (!q) return all;
  return all.filter((item) => item.label.toLowerCase().includes(q) || item.id.toLowerCase().includes(q));
}

function asArray(value: SearchGroupItem[] | null | undefined): SearchGroupItem[] {
  return Array.isArray(value) ? value : [];
}

export function buildResultItems(data: SearchResponseData | null | undefined): PaletteItem[] {
  if (!data || typeof data !== 'object') return [];
  const items: PaletteItem[] = [];
  for (const rec of asArray(data.records)) {
    if (!rec || rec.id === undefined || rec.id === null || !rec.kind) continue;
    const title = String(rec.title ?? rec.name ?? `${rec.kind}:${rec.id}`);
    items.push({
      id: `record-${rec.kind}-${rec.id}`,
      kind: 'record',
      group: '记录',
      label: title,
      ref: `${rec.kind}:${rec.id}`,
      badge: rec.kind,
    });
  }
  for (const mod of asArray(data.modules)) {
    if (!mod || mod.id === undefined || mod.id === null) continue;
    items.push({
      id: `module-${mod.id}`,
      kind: 'module',
      group: '模块',
      label: String(mod.name ?? mod.title ?? `模块 ${mod.id}`),
      path: `/board?module_id=${encodeURIComponent(String(mod.id))}`,
    });
  }
  for (const stage of asArray(data.stages)) {
    if (!stage || stage.id === undefined || stage.id === null) continue;
    items.push({
      id: `stage-${stage.id}`,
      kind: 'stage',
      group: '阶段',
      label: String(stage.name ?? stage.title ?? `阶段 ${stage.id}`),
      path: `/board?stage_id=${encodeURIComponent(String(stage.id))}`,
    });
  }
  for (const req of asArray(data.requirements)) {
    if (!req || req.id === undefined || req.id === null) continue;
    items.push({
      id: `requirement-${req.id}`,
      kind: 'requirement',
      group: '需求',
      label: String(req.title ?? req.name ?? `需求 ${req.id}`),
      path: `/requirements?req_id=${encodeURIComponent(String(req.id))}`,
    });
  }
  return items;
}

export function buildPaletteItems(query: string, data: SearchResponseData | null | undefined): PaletteItem[] {
  return [...filterQuickActions(query), ...buildResultItems(data)];
}

export function moveSelection(current: number, delta: number, count: number): number {
  if (count <= 0) return -1;
  const base = current >= 0 && current < count ? current : delta >= 0 ? -1 : 0;
  return (((base + delta) % count) + count) % count;
}
