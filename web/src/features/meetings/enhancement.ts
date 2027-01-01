import { computed, onBeforeUnmount, reactive, ref, watch, type Ref } from 'vue';
import { connection, type Meeting } from './recorder';
import { endAiBusy, startAiBusy, updateAiBusy } from '../../composables/aiBusyOverlay';

type Kind = 'audio' | 'text';
type Status = {
  state: 'idle' | 'running' | 'failed';
  kind?: Kind;
  progress?: number;
  error?: string;
  audio: boolean;
  edits: Record<string, string> | null;
};

export function enhancementSummary(count: number, droppedCount: number): string {
  const parts: string[] = [];
  if (count - droppedCount > 0) parts.push(`已清理 ${count - droppedCount} 段发言中的口头语`);
  if (droppedCount > 0) parts.push(`折叠 ${droppedCount} 段无意义短句`);
  return parts.length ? parts.join('，') : '未发现可删除的口头语，已保留原稿';
}

export function useEnhancement(meeting: Ref<Meeting | undefined>, request: ReturnType<typeof connection>) {
  const id = computed(() => meeting.value?.finished ? meeting.value.id : '');
  const status = ref<Status>();
  const error = ref('');
  const pending = ref(false);
  const audio = ref(false);
  const text = ref(false);
  const running = computed(() => status.value?.state === 'running');
  const count = computed(() => Object.keys(status.value?.edits ?? {}).length);
  const droppedCount = computed(() => Object.values(status.value?.edits ?? {}).filter(value => value === '').length);
  let timer = 0;
  let version = 0;

  function clear() {
    version++;
    window.clearTimeout(timer);
  }

  async function update(kind?: Kind) {
    if (!id.value) return;
    clear();
    const current = version;
    const path = '/' + id.value + '/enhancement';
    pending.value = true;
    try {
      const next = await request<Status>(kind ? path + '/' + kind : path, kind ? {} : undefined);
      if (current !== version) return;
      const previous = status.value;
      status.value = next;
      error.value = next.error || '';
      if (next.state === 'running') timer = window.setTimeout(() => update(), 1000);
      if (previous?.state === 'running' && next.state === 'idle') {
        if (previous.kind === 'audio') audio.value = next.audio;
        if (previous.kind === 'text') text.value = !!next.edits;
      }
    } catch (e) {
      if (current === version) {
        error.value = e instanceof Error ? e.message : '读取会后处理状态失败';
        status.value = undefined;
        audio.value = text.value = false;
      }
    } finally {
      if (current === version) pending.value = false;
    }
  }

  let busyToken: symbol | null = null;
  const clearBusy = () => {
    if (busyToken !== null) {
      endAiBusy(busyToken);
      busyToken = null;
    }
  };
  watch([() => running.value && status.value?.kind === 'text', () => status.value?.progress ?? 0, id], ([active, progress]) => {
    if (!active) {
      clearBusy();
      return;
    }
    const detail = `已处理 ${Math.round(Number(progress) || 0)}%`;
    if (busyToken === null) {
      busyToken = startAiBusy({
        title: '正在进行高级转写',
        description: '模型正在清理口头语与识别错误，期间请勿修改发言归属',
        detail,
      });
    } else {
      updateAiBusy(busyToken, { detail });
    }
  });
  watch(id, () => {
    clearBusy();
    clear();
    status.value = undefined;
    pending.value = audio.value = text.value = false;
    error.value = '';
    void update();
  }, { immediate: true });
  onBeforeUnmount(() => {
    clear();
    clearBusy();
  });
  return reactive({ status, audio, text, count, droppedCount, pending, running, error, update });
}
