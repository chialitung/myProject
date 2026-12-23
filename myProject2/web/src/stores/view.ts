import { defineStore } from 'pinia';
import { ref, shallowRef } from 'vue';
import type { Facets, PageInfo, RecordSummary } from '../api/types';

export type ViewFilter = Record<string, unknown>;

export interface ServerPageInput {
  items: RecordSummary[];
  page?: Partial<PageInfo>;
  next_cursor?: string | null;
  has_more?: boolean;
  facets?: Facets;
  revision?: number;
}

export interface ApplyPageOptions {
  append?: boolean;
  revision?: number;
}

type RevisionListener = (revision: number) => void;

export function itemKey(item: Pick<RecordSummary, 'kind' | 'id'>): string {
  return `${item.kind}:${item.id}`;
}

export const useViewStore = defineStore('view', () => {
  const viewKind = ref('workbench');
  const filter = ref<ViewFilter>({});
  const sort = ref('order_no:asc');
  const groupBy = ref('none');
  const savedViewId = ref<string | null>(null);
  const items = shallowRef<RecordSummary[]>([]);
  const facets = ref<Facets>({});
  const next_cursor = ref<string | null>(null);
  const has_more = ref(false);
  const revision = ref(0);
  const stale = ref(false);
  const loading = ref(false);
  const loadingMore = ref(false);

  const listeners = new Set<RevisionListener>();
  let debounceTimer: ReturnType<typeof setTimeout> | null = null;
  let pendingRevision = 0;
  let debounceMs = 150;

  function applyServerPage(payload: ServerPageInput, optionsOrAppend: ApplyPageOptions | boolean = {}) {
    const opts: ApplyPageOptions = typeof optionsOrAppend === 'boolean' ? { append: optionsOrAppend } : optionsOrAppend;
    const incoming = payload.items ?? [];
    if (!opts.append) {
      const seen = new Set<string>();
      const deduped: RecordSummary[] = [];
      for (const row of incoming) {
        const key = itemKey(row);
        if (!seen.has(key)) {
          seen.add(key);
          deduped.push(row);
        }
      }
      items.value = deduped;
    } else {
      const indexByKey = new Map(items.value.map((row, idx) => [itemKey(row), idx]));
      const next = [...items.value];
      for (const row of incoming) {
        const key = itemKey(row);
        const existingIndex = indexByKey.get(key);
        if (existingIndex !== undefined) {
          next[existingIndex] = row;
        } else {
          indexByKey.set(key, next.length);
          next.push(row);
        }
      }
      items.value = next;
    }
    next_cursor.value = payload.next_cursor ?? payload.page?.next_cursor ?? null;
    has_more.value = payload.has_more ?? payload.page?.has_more ?? false;
    if (payload.facets) facets.value = payload.facets;
    const rev = opts.revision ?? payload.revision;
    if (typeof rev === 'number') {
      revision.value = rev;
      if (stale.value) stale.value = false;
    } else {
      stale.value = false;
    }
  }

  function upsertItem(item: RecordSummary) {
    const key = itemKey(item);
    const index = items.value.findIndex((row) => itemKey(row) === key);
    if (index >= 0) {
      const next = items.value.slice();
      next[index] = item;
      items.value = next;
      return;
    }
    items.value = [...items.value, item];
  }

  function applyRevisionNotice(nextRevision: number) {
    if (nextRevision <= revision.value) return;
    stale.value = true;
    pendingRevision = Math.max(pendingRevision, nextRevision);
    if (debounceTimer !== null) clearTimeout(debounceTimer);
    debounceTimer = setTimeout(() => {
      debounceTimer = null;
      const target = pendingRevision;
      pendingRevision = 0;
      for (const listener of listeners) listener(target);
    }, debounceMs);
  }

  function onRevisionNotice(listener: RevisionListener): () => void {
    listeners.add(listener);
    return () => listeners.delete(listener);
  }

  function configureDebounce(ms: number) {
    debounceMs = Math.max(0, ms);
  }

  function resetWindow() {
    items.value = [];
    facets.value = {};
    next_cursor.value = null;
    has_more.value = false;
    stale.value = false;
  }

  function dispose() {
    if (debounceTimer !== null) clearTimeout(debounceTimer);
    debounceTimer = null;
    listeners.clear();
  }

  return {
    viewKind,
    filter,
    sort,
    groupBy,
    savedViewId,
    items,
    facets,
    next_cursor,
    has_more,
    revision,
    stale,
    loading,
    loadingMore,
    applyServerPage,
    upsertItem,
    applyRevisionNotice,
    onRevisionNotice,
    configureDebounce,
    resetWindow,
    dispose,
  };
});
