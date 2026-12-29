import type { VersionFull } from '../../api/library';

export const MATERIAL_KINDS = [
  { value: 'prototype', label: '原型' },
  { value: 'deliverable', label: '签发交付物' },
  { value: 'screenshot', label: '截图' },
  { value: 'rule', label: '规则' },
  { value: 'other', label: '其他' },
] as const;

export const LINK_TARGET_KINDS = [
  { value: 'module', label: '模块' },
  { value: 'stage', label: '阶段' },
  { value: 'task', label: '工作项' },
  { value: 'risk', label: '风险项' },
  { value: 'agenda', label: '事项' },
  { value: 'requirement', label: '需求' },
] as const;

export function materialKindLabel(kind: string | null | undefined): string {
  return MATERIAL_KINDS.find((k) => k.value === kind)?.label ?? (kind || '其他');
}

export function materialKindBadgeVariant(kind: string): 'info' | 'primary' | 'warn' | 'ok' | 'neutral' {
  switch (kind) {
    case 'prototype': return 'info';
    case 'deliverable': return 'primary';
    case 'screenshot': return 'warn';
    case 'rule': return 'ok';
    default: return 'neutral';
  }
}

export function linkTargetKindLabel(kind: string): string {
  return LINK_TARGET_KINDS.find((k) => k.value === kind)?.label ?? kind;
}

export function versionModeLabel(mode: string): string {
  switch (mode) {
    case 'latest': return '跟随最新';
    case 'final': return '最终版';
    case 'pinned': return '锁定版本';
    default: return mode || '跟随最新';
  }
}

export function parseTagsInput(input: string): string[] {
  const out: string[] = [];
  for (const part of input.split(/[,，]/)) {
    const trimmed = part.trim();
    if (trimmed && !out.includes(trimmed)) out.push(trimmed);
  }
  return out;
}

export function formatBytes(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined || !Number.isFinite(bytes)) return '—';
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${bytes} B`;
}

export function formatVersionDate(value: string | undefined | null): string {
  return (value || '').slice(0, 16).replace('T', ' ') || '—';
}

export function versionIndexBadge(v: Pick<VersionFull, 'chunk_count' | 'index_status' | 'index_error'>): {
  label: string;
  variant: 'ok' | 'warn' | 'danger' | 'neutral';
  title?: string;
} {
  if (v.index_error) return { label: '索引失败', variant: 'danger', title: v.index_error };
  if (v.chunk_count > 0) return { label: `已索引 · ${v.chunk_count} 块`, variant: 'ok' };
  if (v.index_status === 'scanned') return { label: '扫描件未向量化', variant: 'warn' };
  return { label: '未索引', variant: 'neutral' };
}

export function sortVersionsAsc<T extends { version_seq: number; id: number }>(versions: T[]): T[] {
  return [...versions].sort((a, b) => (a.version_seq - b.version_seq) || (a.id - b.id));
}

export interface MaterialEditForm {
  title: string;
  kind: string;
  category_id: number | null;
  note: string;
}

export interface LinkFormState {
  target_kind: 'module' | 'stage' | 'task' | 'risk' | 'agenda' | 'requirement';
  target_id: string;
  version_mode: 'latest' | 'final' | 'pinned';
  pinned_version_id: number | null;
}

export interface RelFormState {
  dst_material_id: number | null;
  rel_type: string;
}

export interface AddVersionFormState {
  file_path: string;
  version_label: string;
  tagsText: string;
}

export interface ScanFormState {
  folder_path: string;
  recursive: boolean;
}

export interface HighlightPart {
  text: string;
  hit: boolean;
}

export function extractHighlightTerms(query: string): string[] {
  const tokens = query.match(/[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)*|[一-鿿]+/g) ?? [];
  const terms = new Set<string>();
  for (const token of tokens) {
    if (token.length >= 2) terms.add(token.toLowerCase());
  }
  return Array.from(terms).sort((a, b) => b.length - a.length);
}

export function splitFuzzyHighlight(text: string, query: string): HighlightPart[] {
  if (!text) return [];
  const terms = extractHighlightTerms(query);
  if (!terms.length) return [{ text, hit: false }];
  const lower = text.toLowerCase();
  const parts: HighlightPart[] = [];
  let pos = 0;
  while (pos < text.length) {
    let bestStart = -1;
    let bestTerm = '';
    for (const term of terms) {
      const idx = lower.indexOf(term, pos);
      if (idx !== -1 && (bestStart === -1 || idx < bestStart || (idx === bestStart && term.length > bestTerm.length))) {
        bestStart = idx;
        bestTerm = term;
      }
    }
    if (bestStart === -1) {
      parts.push({ text: text.slice(pos), hit: false });
      break;
    }
    if (bestStart > pos) parts.push({ text: text.slice(pos, bestStart), hit: false });
    parts.push({ text: text.slice(bestStart, bestStart + bestTerm.length), hit: true });
    pos = bestStart + bestTerm.length;
  }
  return parts;
}
