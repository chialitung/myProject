import { defineStore } from 'pinia';
import { computed, ref } from 'vue';

export const DRAFT_STORAGE_PREFIX = 'tm2.draft.';
const TEST_DRAFT_STORAGE_PREFIX = 'tm2.draft.test.';

function activeDraftPrefix(): string {
  try {
    if (localStorage.getItem('tm2.activeEnvironment') === 'test') return TEST_DRAFT_STORAGE_PREFIX;
  } catch {
    // storage unavailable
  }
  return DRAFT_STORAGE_PREFIX;
}

export interface DraftEntry {
  draftKey: string;
  kind: string;
  id: string | number;
  baseRevision: number;
  values: Record<string, unknown>;
  baseValues: Record<string, unknown>;
  dirtyFields: string[];
  updatedAt: string;
  conflict: boolean;
  serverItem: Record<string, unknown> | null;
  serverRevision: number | null;
}

function storageAvailable(): boolean {
  try {
    return typeof localStorage !== 'undefined';
  } catch {
    return false;
  }
}

function isEqual(a: unknown, b: unknown): boolean {
  return JSON.stringify(a ?? null) === JSON.stringify(b ?? null);
}

export function makeDraftKey(kind: string, id: string | number): string {
  return `${kind}:${id}`;
}

export function draftHasConflict(draft: DraftEntry, currentRevision: number, serverItem: Record<string, unknown>): boolean {
  const serverRevision = typeof serverItem.revision === 'number' ? serverItem.revision : currentRevision;
  if (serverRevision <= draft.baseRevision && currentRevision <= draft.baseRevision) return false;
  return draft.dirtyFields.some((field) => !isEqual(serverItem[field], draft.baseValues[field]));
}

function loadStoredDrafts(): Record<string, DraftEntry> {
  const result: Record<string, DraftEntry> = {};
  if (!storageAvailable()) return result;
  try {
    const prefix = activeDraftPrefix();
    for (let i = 0; i < localStorage.length; i += 1) {
      const key = localStorage.key(i);
      if (!key || !key.startsWith(prefix)) continue;
      if (prefix === DRAFT_STORAGE_PREFIX && key.startsWith(TEST_DRAFT_STORAGE_PREFIX)) continue;
      const raw = localStorage.getItem(key);
      if (!raw) continue;
      const parsed = JSON.parse(raw) as DraftEntry;
      if (parsed && parsed.draftKey && Array.isArray(parsed.dirtyFields)) {
        if (!parsed.baseValues) parsed.baseValues = { ...parsed.values };
        result[parsed.draftKey] = parsed;
      }
    }
  } catch {
    return {};
  }
  return result;
}

export const useDraftStore = defineStore('draft', () => {
  const drafts = ref<Record<string, DraftEntry>>(loadStoredDrafts());
  const keys = computed(() => Object.keys(drafts.value));

  function persist(draft: DraftEntry) {
    if (!storageAvailable()) return;
    try {
      localStorage.setItem(`${activeDraftPrefix()}${draft.draftKey}`, JSON.stringify(draft));
    } catch {
      // quota or storage unavailable
    }
  }

  function touch(draft: DraftEntry) {
    draft.updatedAt = new Date().toISOString();
    persist(draft);
  }

  function openDraft(kind: string, id: string | number, serverItem: Record<string, unknown>): DraftEntry {
    const draftKey = makeDraftKey(kind, id);
    const existing = drafts.value[draftKey];
    if (existing) return existing;
    const baseRevision = typeof serverItem.revision === 'number' ? serverItem.revision : 0;
    const entry: DraftEntry = {
      draftKey,
      kind,
      id,
      baseRevision,
      values: { ...serverItem },
      baseValues: { ...serverItem },
      dirtyFields: [],
      updatedAt: new Date().toISOString(),
      conflict: false,
      serverItem: null,
      serverRevision: null,
    };
    drafts.value[draftKey] = entry;
    persist(entry);
    return entry;
  }

  function ensureDraft(kind: string, id: string | number, baseItem: Record<string, unknown> = {}): DraftEntry {
    return openDraft(kind, id, baseItem);
  }

  function getDraft(kindOrKey: string, id?: string | number): DraftEntry | undefined {
    const key = id === undefined ? kindOrKey : makeDraftKey(kindOrKey, id);
    return drafts.value[key];
  }

  function updateField(kind: string, id: string | number, field: string, value: unknown) {
    const key = makeDraftKey(kind, id);
    const draft = drafts.value[key] ?? openDraft(kind, id, { [field]: undefined });
    draft.values[field] = value;
    if (!draft.dirtyFields.includes(field)) draft.dirtyFields.push(field);
    touch(draft);
  }

  function setField(kind: string, id: string | number, field: string, value: unknown, baseItem?: Record<string, unknown>) {
    const draft = openDraft(kind, id, baseItem ?? {});
    draft.values[field] = value;
    if (!draft.dirtyFields.includes(field)) draft.dirtyFields.push(field);
    touch(draft);
  }

  function setFields(kind: string, id: string | number, changes: Record<string, unknown>, baseItem?: Record<string, unknown>) {
    const draft = openDraft(kind, id, baseItem ?? {});
    for (const [field, value] of Object.entries(changes)) {
      draft.values[field] = value;
      if (!draft.dirtyFields.includes(field)) draft.dirtyFields.push(field);
    }
    touch(draft);
  }

  function hasConflict(draftKey: string, currentRevision: number, serverItem: Record<string, unknown>): boolean;
  function hasConflict(kind: string, id: string | number, currentRevision: number, serverItem: Record<string, unknown>): boolean;
  function hasConflict(
    first: string,
    second: string | number | Record<string, unknown>,
    third?: number | Record<string, unknown>,
    fourth?: Record<string, unknown>,
  ): boolean {
    if (fourth !== undefined && typeof third === 'number') {
      const draft = drafts.value[makeDraftKey(first, second as string | number)];
      return draft ? draftHasConflict(draft, third, fourth) : false;
    }
    if (typeof second === 'number' && third && typeof third === 'object') {
      const draft = drafts.value[first];
      return draft ? draftHasConflict(draft, second, third) : false;
    }
    return false;
  }

  function markConflict(kindOrKey: string, serverItem: Record<string, unknown>, id?: string | number) {
    const draft = getDraft(kindOrKey, id);
    if (!draft) return;
    draft.conflict = true;
    draft.serverItem = { ...serverItem };
    draft.serverRevision = typeof serverItem.revision === 'number' ? serverItem.revision : null;
    touch(draft);
  }

  function mergeServer(kind: string, id: string | number, serverItem: Record<string, unknown>) {
    const draft = getDraft(kind, id);
    if (!draft) return;
    for (const [field, value] of Object.entries(serverItem)) {
      if (field === 'revision') continue;
      if (!draft.dirtyFields.includes(field)) {
        draft.values[field] = value;
        draft.baseValues[field] = value;
      }
    }
    const serverRevision = typeof serverItem.revision === 'number' ? serverItem.revision : draft.baseRevision;
    if (!draftHasConflict(draft, serverRevision, serverItem)) {
      draft.baseRevision = serverRevision;
      draft.conflict = false;
      draft.serverItem = null;
    } else {
      draft.conflict = true;
      draft.serverItem = { ...serverItem };
      draft.serverRevision = serverRevision;
    }
    touch(draft);
  }

  function saveDraft(kindOrKey: string, id?: string | number) {
    const draft = getDraft(kindOrKey, id);
    if (!draft) return null;
    touch(draft);
    return draft;
  }

  function clearDraft(kindOrKey: string, id?: string | number) {
    const key = id === undefined ? kindOrKey : makeDraftKey(kindOrKey, id);
    delete drafts.value[key];
    if (storageAvailable()) {
      try {
        localStorage.removeItem(`${activeDraftPrefix()}${key}`);
      } catch {
        // ignore storage failure
      }
    }
  }

  function restoreFromStorage() {
    drafts.value = loadStoredDrafts();
  }

  return {
    drafts,
    keys,
    openDraft,
    ensureDraft,
    getDraft,
    updateField,
    setField,
    setFields,
    hasConflict,
    markConflict,
    mergeServer,
    saveDraft,
    clearDraft,
    restoreFromStorage,
  };
});
