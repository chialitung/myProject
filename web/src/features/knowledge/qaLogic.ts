import type { QaSourceItem } from '../../api/qa';

export const QA_INCLUDE_TYPES = [
  { value: 'file', label: '文件' },
  { value: 'task', label: '工作项' },
  { value: 'risk', label: '风险项' },
  { value: 'agenda', label: '事项' },
  { value: 'requirement', label: '需求' },
  { value: 'progress', label: '进展' },
] as const;

export const QA_ENTITY_FLAG_OPTIONS = [
  { value: 'task', label: '工作项' },
  { value: 'risk', label: '风险项' },
  { value: 'agenda', label: '事项' },
  { value: 'requirement', label: '需求' },
  { value: 'progress', label: '进展' },
] as const;

export type QaEntityFlagKey = 'task' | 'risk' | 'agenda' | 'requirement' | 'progress';

export function originKindLabel(kind: string): string {
  switch (kind) {
    case 'file':
    case 'file_version':
    case 'material':
    case 'document':
      return '文件';
    case 'task':
      return '工作项';
    case 'risk':
      return '风险';
    case 'agenda':
      return '事项';
    case 'requirement':
      return '需求';
    case 'progress':
      return '进展';
    default:
      return kind || '来源';
  }
}

export function originBadgeVariant(kind: string): 'info' | 'primary' | 'warn' | 'ok' | 'neutral' | 'danger' {
  switch (kind) {
    case 'file':
    case 'file_version':
    case 'material':
    case 'document':
      return 'info';
    case 'task':
      return 'primary';
    case 'risk':
      return 'danger';
    case 'agenda':
      return 'warn';
    case 'requirement':
      return 'ok';
    case 'progress':
      return 'neutral';
    default:
      return 'neutral';
  }
}

export function isFileSource(item: Pick<QaSourceItem, 'origin_kind' | 'ref'>): boolean {
  if (item.ref.startsWith('file_version:')) return true;
  return ['file', 'file_version', 'material', 'document'].includes(item.origin_kind);
}

export function parseVersionIdFromRef(ref: string): number | null {
  const match = /^file_version:(\d+)/.exec(ref || '');
  if (!match) return null;
  const id = Number(match[1]);
  return Number.isInteger(id) && id > 0 ? id : null;
}

export interface RefSegment {
  type: 'text' | 'ref';
  text: string;
  ref?: string;
}

export function splitRefSegments(text: string): RefSegment[] {
  if (!text) return [];
  const segments: RefSegment[] = [];
  const pattern = /\[ref:([^\]\n]+)\]/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  while ((match = pattern.exec(text)) !== null) {
    if (match.index > lastIndex) {
      segments.push({ type: 'text', text: text.slice(lastIndex, match.index) });
    }
    segments.push({ type: 'ref', text: match[0], ref: match[1].trim() });
    lastIndex = match.index + match[0].length;
  }
  if (lastIndex < text.length) segments.push({ type: 'text', text: text.slice(lastIndex) });
  return segments;
}

export function conclusionBadge(conclusion: string): {
  label: string;
  variant: 'ok' | 'danger' | 'warn' | 'neutral';
} {
  const value = (conclusion || '').trim();
  if (value === '可以') return { label: value, variant: 'ok' };
  if (value === '不可以') return { label: value, variant: 'danger' };
  if (value === '有条件可以') return { label: value, variant: 'warn' };
  if (value === '未找到明确依据') return { label: value, variant: 'warn' };
  if (value === '情况说明') return { label: value, variant: 'neutral' };
  return { label: value || '结论', variant: 'neutral' };
}

export function findBasisSource(items: QaSourceItem[], basisRef: string): QaSourceItem | undefined {
  if (!basisRef) return undefined;
  return items.find((item) => item.ref === basisRef);
}

export function formatLatency(done: { search_ms?: number; latency_ms?: number; cache_hit?: boolean }): string {
  if (done.cache_hit) return '已缓存结果';
  const parts: string[] = [];
  if (typeof done.search_ms === 'number') parts.push(`检索 ${Math.round(done.search_ms)} ms`);
  if (typeof done.latency_ms === 'number') parts.push(`生成 ${(done.latency_ms / 1000).toFixed(1)} s`);
  return parts.join(' · ');
}

function splitModelNameTag(model: string): { name: string; tag: string } {
  const value = model.trim();
  const colon = value.lastIndexOf(':');
  const slash = value.lastIndexOf('/');
  if (colon > slash) return { name: value.slice(0, colon), tag: value.slice(colon + 1) };
  return { name: value, tag: 'latest' };
}

export function isOllamaModelReady(ollamaModels: string[] | null | undefined, qaModel: string | null | undefined): boolean {
  const target = (qaModel || '').trim();
  if (!target || !Array.isArray(ollamaModels) || !ollamaModels.length) return false;
  const t = splitModelNameTag(target);
  return ollamaModels.some((raw) => {
    const item = (raw || '').trim();
    if (!item) return false;
    if (item === target) return true;
    const m = splitModelNameTag(item);
    return m.name === t.name && m.tag === t.tag;
  });
}
