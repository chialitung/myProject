import { shallowRef } from 'vue';
import type { RecordDetail, RecordSummary } from '../../api/types';

export interface CachedRecordEntry {
  item: RecordDetail;
  workspaceRevision: number;
  fetchedAt: number;
}

const detailCache = new Map<string, CachedRecordEntry>();
export const recordCacheVersion = shallowRef(0);

export type RecordChangeEvent = {
  upserts?: Array<RecordSummary & Record<string, unknown>>;
  deletedKeys?: string[];
  workspaceRevision?: number;
  source?: string;
};

type Listener = (event: RecordChangeEvent) => void;
const listeners = new Set<Listener>();

export function recordKey(kind: string, id: number | string): string {
  return `${kind}:${id}`;
}

export function getCachedRecord(key: string): CachedRecordEntry | undefined {
  return detailCache.get(key);
}

export function cacheRecordDetail(item: RecordDetail, workspaceRevision: number): void {
  const key = recordKey(item.kind, item.id);
  detailCache.set(key, { item, workspaceRevision, fetchedAt: performance.now() });
  recordCacheVersion.value += 1;
}

export function cacheRecordSummaries(items: Array<RecordSummary & Record<string, unknown>>, workspaceRevision: number): void {
  let changed = false;
  for (const item of items) {
    const key = recordKey(item.kind, item.id);
    const prev = detailCache.get(key);
    if (!prev) {
      detailCache.set(key, { item: { ...item }, workspaceRevision, fetchedAt: 0 });
      changed = true;
      continue;
    }
    if (typeof item.revision === 'number' && item.revision < (prev.item.revision ?? 0)) continue;
    detailCache.set(key, {
      item: { ...prev.item, ...item },
      workspaceRevision: Math.max(prev.workspaceRevision, workspaceRevision),
      fetchedAt: prev.fetchedAt,
    });
    changed = true;
  }
  if (changed) recordCacheVersion.value += 1;
}

export function removeCachedRecords(keys: string[]): void {
  let changed = false;
  for (const key of keys) {
    if (detailCache.delete(key)) changed = true;
  }
  if (changed) recordCacheVersion.value += 1;
}

export function invalidateCachedRecord(key: string): void {
  detailCache.delete(key);
  recordCacheVersion.value += 1;
}

export function notifyRecordsChanged(event: RecordChangeEvent): void {
  for (const item of event.upserts ?? []) {
    if (item && typeof item.id === 'number') cacheRecordSummaries([item], event.workspaceRevision ?? 0);
  }
  if (event.deletedKeys?.length) removeCachedRecords(event.deletedKeys);
  for (const fn of Array.from(listeners)) fn(event);
}

export function onRecordsChanged(fn: Listener): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}
