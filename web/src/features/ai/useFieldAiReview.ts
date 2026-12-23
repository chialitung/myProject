import { computed, reactive, ref } from 'vue';

export interface FieldAiReviewTarget {
  key: string;
  kind: string;
  field: string;
  label: string;
  text: string;
  context?: Record<string, string>;
  get: () => string;
  set: (v: string) => void;
}

export function useFieldAiReview(notify?: (msg: string, isErr?: boolean) => void) {
  const reviewOpen = ref(false);
  const current = ref<FieldAiReviewTarget | null>(null);
  const snapshots = reactive<Record<string, { original: string; output: string }>>({});
  const setters: Record<string, (v: string) => void> = {};

  const reviewProps = computed(() => {
    const rawText = current.value?.text ?? '';
    return {
      kind: current.value?.kind ?? '',
      field: current.value?.field ?? '',
      label: current.value?.label ?? '',
      text: current.value?.field === 'title' ? rawText.trim() : rawText,
      context: current.value?.context,
    };
  });

  function openReview(opts: FieldAiReviewTarget) {
    current.value = opts;
    setters[opts.key] = opts.set;
    reviewOpen.value = true;
  }

  function applyReview(candidate: string) {
    const opts = current.value;
    if (!opts) return;
    const unchanged = opts.field === 'title'
      ? opts.get().trim() === opts.text.trim()
      : opts.get() === opts.text;
    if (!unchanged) {
      notify?.('原文或参考内容已变化，未覆盖你的编辑，请重新分析。', true);
      return;
    }
    opts.set(candidate);
    if (opts.get() !== candidate) return;
    snapshots[opts.key] = { original: opts.text, output: candidate };
    notify?.('已回填 AI 优化结果，保存后生效');
  }

  function canRestore(key: string, currentValue: string): boolean {
    return snapshots[key]?.output === currentValue;
  }

  function restore(key: string) {
    const snapshot = snapshots[key];
    const setter = setters[key];
    if (!snapshot || !setter) return;
    setter(snapshot.original);
    delete snapshots[key];
    notify?.('已恢复原文');
  }

  function clearSnapshots() {
    for (const key of Object.keys(snapshots)) delete snapshots[key];
    for (const key of Object.keys(setters)) delete setters[key];
  }

  return { reviewOpen, reviewProps, openReview, applyReview, canRestore, restore, clearSnapshots };
}
