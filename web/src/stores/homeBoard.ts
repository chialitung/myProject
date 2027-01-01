import { computed, reactive, ref, shallowRef } from 'vue';
import { defineStore } from 'pinia';
import { apiClient } from '../api/client';
import { buildHomeIndexes, normalizeScheduleStage } from '../models/home/board';
import type { HomeBoardData, HomeStage, RelationEdge } from '../models/home/types';

export interface HomePartitionState {
  loading: boolean;
  loaded: boolean;
  error: string;
  status: number | null;
  code: string;
  lastUpdated: string | null;
}

function createPartitionState(): HomePartitionState {
  return reactive<HomePartitionState>({
    loading: false, loaded: false, error: '', status: null, code: '', lastUpdated: null,
  });
}

function readPartitionError(err: unknown, fallback: string) {
  const e = err as { status?: number; code?: string; message?: string };
  return {
    error: e?.message ? e.message : fallback,
    status: typeof e?.status === 'number' && e.status > 0 ? e.status : null,
    code: e?.code || '',
  };
}

export const useHomeBoardStore = defineStore('homeBoard', () => {
  const board = shallowRef<HomeBoardData | null>(null);
  const ganttStages = shallowRef<HomeStage[]>([]);
  const partitions = reactive({ core: createPartitionState(), schedule: createPartitionState() });
  const coreRevision = ref(0);
  const revision = coreRevision;
  const scheduleRevision = ref(0);
  const noticeRevision = ref(0);
  const loading = ref(false);
  const loaded = ref(false);
  const loadError = ref('');

  const expanded = reactive(new Set<number>());

  const today = computed(() => board.value?.today || new Date().toISOString().slice(0, 10));
  const mentionNames = computed(() => {
    const names: string[] = [];
    for (const p of board.value?.stakeholders || []) {
      if (p.name) names.push(p.name);
      for (const alias of p.aliases || []) if (alias) names.push(alias);
    }
    return [...new Set(names)].sort((a, b) => b.length - a.length);
  });

  const indexes = computed(() => buildHomeIndexes(board.value, today.value));

  let coreInflight: Promise<void> | null = null;
  let coreAgain = false;
  let scheduleInflight: Promise<void> | null = null;
  let scheduleAgain = false;
  let debounceTimer: ReturnType<typeof setTimeout> | null = null;
  let eventSource: EventSource | null = null;

  function syncLoading() {
    loading.value = partitions.core.loading || partitions.schedule.loading;
  }

  async function doLoadCore(): Promise<void> {
    const p = partitions.core;
    p.loading = true;
    syncLoading();
    try {
      const res = await apiClient.get<HomeBoardData>('/home-board');
      if (typeof res.revision === 'number' && res.revision < coreRevision.value) {
        coreAgain = true;
        return;
      }
      board.value = res.data;
      coreRevision.value = res.revision ?? coreRevision.value;
      loaded.value = true;
      loadError.value = '';
      p.loaded = true;
      p.error = '';
      p.status = null;
      p.code = '';
      p.lastUpdated = new Date().toISOString();
    } catch (err) {
      const info = readPartitionError(err, '首页概览与列表加载失败');
      p.error = info.error;
      p.status = info.status;
      p.code = info.code;
      loadError.value = p.error;
    } finally {
      p.loading = false;
      syncLoading();
    }
  }

  async function doLoadSchedule(): Promise<void> {
    const p = partitions.schedule;
    p.loading = true;
    syncLoading();
    try {
      const res = await apiClient.get<HomeStage[] | { items?: unknown; stages?: unknown }>('/stages');
      const rawList = Array.isArray(res.data)
        ? res.data
        : Array.isArray(res.data?.items) ? res.data.items : Array.isArray(res.data?.stages) ? res.data.stages : null;
      if (!rawList) throw new Error('排期接口返回的数据格式不正确');
      if (typeof res.revision === 'number' && res.revision < scheduleRevision.value) {
        scheduleAgain = true;
        return;
      }
      ganttStages.value = (rawList as Record<string, unknown>[]).map((row) => normalizeScheduleStage(row));
      scheduleRevision.value = res.revision ?? scheduleRevision.value;
      p.loaded = true;
      p.error = '';
      p.status = null;
      p.code = '';
      p.lastUpdated = new Date().toISOString();
    } catch (err) {
      const info = readPartitionError(err, '甘特排期加载失败');
      p.error = info.error;
      p.status = info.status;
      p.code = info.code;
    } finally {
      p.loading = false;
      syncLoading();
    }
  }

  function loadCore(): Promise<void> {
    if (coreInflight) {
      coreAgain = true;
      return coreInflight;
    }
    coreInflight = (async () => {
      try {
        do {
          coreAgain = false;
          await doLoadCore();
        } while (coreAgain);
      } finally {
        coreInflight = null;
      }
    })();
    return coreInflight;
  }

  function loadSchedule(): Promise<void> {
    if (scheduleInflight) {
      scheduleAgain = true;
      return scheduleInflight;
    }
    scheduleInflight = (async () => {
      try {
        do {
          scheduleAgain = false;
          await doLoadSchedule();
        } while (scheduleAgain);
      } finally {
        scheduleInflight = null;
      }
    })();
    return scheduleInflight;
  }

  function load(): Promise<void> {
    return Promise.all([loadCore(), loadSchedule()]).then(() => undefined);
  }

  function scheduleLoad() {
    if (debounceTimer !== null) clearTimeout(debounceTimer);
    debounceTimer = setTimeout(() => {
      debounceTimer = null;
      void load();
    }, 200);
  }

  function startRealtime() {
    if (eventSource || typeof window === 'undefined' || typeof EventSource === 'undefined') return;
    const source = new EventSource('/api/v2/events');
    eventSource = source;
    const onNotice = (event: MessageEvent) => {
      try {
        const parsed = JSON.parse(String(event.data || '{}')) as { revision?: number };
        if (typeof parsed.revision === 'number') {
          noticeRevision.value = Math.max(noticeRevision.value, parsed.revision);
          if (noticeRevision.value > coreRevision.value) scheduleLoad();
        }
      } catch {
        // ignore non-JSON frames
      }
    };
    source.onmessage = onNotice;
    source.addEventListener('revision', onNotice as EventListener);
  }

  function stopRealtime() {
    if (debounceTimer !== null) {
      clearTimeout(debounceTimer);
      debounceTimer = null;
    }
    if (eventSource) {
      eventSource.close();
      eventSource = null;
    }
  }

  function toggleExpanded(id: number) {
    if (expanded.has(id)) expanded.delete(id); else expanded.add(id);
  }

  function edgesFor(key: string): RelationEdge[] {
    return indexes.value.edgesByKey.get(key) || [];
  }

  function relatedCount(key: string): number {
    const peers = new Set(edgesFor(key).map((e) => (e.from === key ? e.to : e.from)));
    return peers.size;
  }

  return {
    board, ganttStages, partitions, revision, coreRevision, scheduleRevision, noticeRevision, loading, loaded, loadError, today, mentionNames,
    expanded,
    indexes,
    load, loadCore, loadSchedule, startRealtime, stopRealtime, scheduleLoad, toggleExpanded, edgesFor, relatedCount,
  };
});
