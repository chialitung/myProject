import type { LocationQuery, LocationQueryRaw } from 'vue-router';

export const MAX_DRAWER_DEPTH = 3;
export const DRAWER_REF_PATTERN = /^(?:task|risk|agenda):\d+$/;

export function parseDrawerRefs(rec: unknown): string[] {
  const raw = Array.isArray(rec) ? rec[0] : rec;
  if (typeof raw !== 'string' || !raw) return [];
  return raw
    .split(',')
    .map((part) => part.trim())
    .filter((part) => DRAWER_REF_PATTERN.test(part))
    .slice(0, MAX_DRAWER_DEPTH);
}

export function parseEndpoint(ref: string): { kind: string; id: number } | null {
  if (!DRAWER_REF_PATTERN.test(ref)) return null;
  const [kind, idText] = ref.split(':');
  return { kind, id: Number(idText) };
}

export function pushDrawerRef(refs: string[], next: string): string[] {
  if (!DRAWER_REF_PATTERN.test(next)) return refs.slice(0, MAX_DRAWER_DEPTH);
  const existing = refs.indexOf(next);
  if (existing >= 0) {
    const copy = refs.slice(0, MAX_DRAWER_DEPTH);
    copy.splice(existing, 1);
    copy.push(next);
    return copy;
  }
  if (refs.length >= MAX_DRAWER_DEPTH) {
    return [...refs.slice(0, MAX_DRAWER_DEPTH - 1), next];
  }
  return [...refs, next];
}

export function closeTopDrawerRef(refs: string[]): string[] {
  return refs.slice(0, -1);
}

export function buildDrawerQuery(query: LocationQuery | Record<string, unknown>, refs: string[]): LocationQueryRaw {
  const { rec: _ignored, ...rest } = query as Record<string, unknown>;
  if (!refs.length) return rest as LocationQueryRaw;
  return { ...(rest as LocationQueryRaw), rec: refs.join(',') };
}
