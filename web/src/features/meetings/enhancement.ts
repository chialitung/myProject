import { computed, onBeforeUnmount, reactive, ref, watch, type Ref } from 'vue';
import { connection, type Meeting } from './recorder';

type Kind = 'audio' | 'text';
type Status = {
  state: 'idle' | 'running' | 'failed';
  kind?: Kind;
  progress?: number;
  error?: string;
  audio: boolean;
  edits: Record<string, string> | null;
};

export function useEnhancement(meeting: Ref<Meeting | undefined>, request: ReturnType<typeof connection>) {
  const id = computed(() => meeting.value?.finished ? meeting.value.id : '');
  const status = ref<Status>();
  const error = ref('');
  const pending = ref(false);
  const audio = ref(false);
  const text = ref(false);
  const running = computed(() => status.value?.state === 'running');
  const count = computed(() => Object.keys(status.value?.edits ?? {}).length);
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

  watch(id, () => {
    clear();
    status.value = undefined;
    pending.value = audio.value = text.value = false;
    error.value = '';
    void update();
  }, { immediate: true });
  onBeforeUnmount(clear);
  return reactive({ status, audio, text, count, pending, running, error, update });
}
