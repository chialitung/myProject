<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue';
import { getMaterialSources } from '../../api/ai';
import type { MaterialSourceData, MaterialSourceItem } from '../../api/ai';
import { UiBadge, UiButton, UiEmptyState } from '../../components/ui';
import {
  buildHighlightSegments,
  kindLabel,
  resolveEvidenceRange,
  sourceItemEvidences,
  sourceItemText,
  sourceSnapshotRows,
} from './materialLogic';

const props = defineProps<{
  targetKind: string;
  targetId: string | number;
}>();

const data = ref<MaterialSourceData | null>(null);
const loading = ref(false);
const error = ref('');
const activeItemIdx = ref(0);
const activeEvIdx = ref(0);
const scrollTick = ref(0);
const paneRef = ref<HTMLElement | null>(null);
let requestSeq = 0;

const items = computed<MaterialSourceItem[]>(() => data.value?.items ?? []);
const activeItem = computed<MaterialSourceItem | null>(() => items.value[activeItemIdx.value] ?? items.value[0] ?? null);
const activeEvidences = computed(() => (activeItem.value ? sourceItemEvidences(activeItem.value) : []));
const activeText = computed(() => (activeItem.value ? sourceItemText(activeItem.value, data.value?.source_text ?? '') : ''));
const snapshotRows = computed(() => (activeItem.value ? sourceSnapshotRows(activeItem.value) : []));
const docLabel = computed(() => {
  const doc = activeItem.value?.document;
  return (doc?.filename || doc?.title || '').trim();
});

const segments = computed(() => {
  const ranges = activeEvidences.value
    .map((ev, idx) => {
      const r = resolveEvidenceRange(activeText.value, ev.quote, ev.start, ev.end);
      return r ? { start: r.start, end: r.end, active: idx === activeEvIdx.value } : null;
    })
    .filter((r): r is NonNullable<typeof r> => Boolean(r));
  return buildHighlightSegments(activeText.value, ranges);
});

async function load() {
  const seq = ++requestSeq;
  if (!props.targetKind || props.targetId === undefined || props.targetId === null || String(props.targetId) === '') return;
  loading.value = true;
  error.value = '';
  try {
    const res = await getMaterialSources(props.targetKind, props.targetId);
    if (seq !== requestSeq) return;
    data.value = res.data;
    activeItemIdx.value = 0;
    activeEvIdx.value = 0;
  } catch (err) {
    if (seq !== requestSeq) return;
    error.value = err instanceof Error ? err.message : '材料来源加载失败';
  } finally {
    if (seq === requestSeq) loading.value = false;
  }
}

function selectItem(idx: number) {
  activeItemIdx.value = idx;
  activeEvIdx.value = 0;
  scrollTick.value += 1;
}

function locate(idx: number) {
  const total = activeEvidences.value.length;
  if (!total) return;
  activeEvIdx.value = (idx + total) % total;
  scrollTick.value += 1;
}

watch(scrollTick, async () => {
  await nextTick();
  paneRef.value?.querySelector('mark.evidence-mark-active')?.scrollIntoView?.({ block: 'center', behavior: 'auto' });
});

watch(() => [props.targetKind, String(props.targetId)], () => { void load(); });
onMounted(load);

defineExpose({ reload: load });
</script>

<template>
  <div class="material-source-panel" data-testid="material-source-panel" :data-target-kind="targetKind" :data-target-id="String(targetId)">
    <div v-if="loading && !data" class="msp-status" role="status" aria-busy="true">加载来源中…</div>
    <div v-else-if="error" class="msp-error" role="alert">
      <span>{{ error }}</span>
      <UiButton size="sm" variant="secondary" data-testid="source-retry" @click="load">重试</UiButton>
    </div>
    <div v-else-if="!items.length" data-testid="material-source-empty">
      <UiEmptyState title="暂无材料来源" compact />
    </div>

    <template v-else-if="activeItem">
      <div v-if="items.length > 1" class="msp-item-nav" role="group" aria-label="多来源切换">
        <UiButton
          v-for="(it, idx) in items"
          :key="it.application_id || `${it.candidate_id}-${idx}`"
          size="sm"
          :variant="idx === activeItemIdx ? 'primary' : 'ghost'"
          :data-source-idx="idx"
          @click="selectItem(idx)"
        >来源 {{ idx + 1 }}</UiButton>
      </div>

      <div class="msp-snapshot-head">
        <UiBadge variant="info">{{ kindLabel(activeItem.target_kind || activeItem.candidate_snapshot?.kind) }}</UiBadge>
        <strong class="msp-title">{{ snapshotRows.find((r) => r.label === '标题')?.value || activeItem.target_id }}</strong>
        <span v-if="docLabel" class="msp-doc">{{ docLabel }}</span>
      </div>

      <dl class="msp-snapshot" data-testid="source-snapshot">
        <div v-for="row in snapshotRows" :key="row.label" class="msp-snap-row">
          <dt>{{ row.label }}</dt>
          <dd>{{ row.value }}</dd>
        </div>
      </dl>

      <div ref="paneRef" class="msp-pane" data-testid="source-highlight-pane" tabindex="0" aria-label="材料完整原文">
        <template v-for="seg in segments" :key="seg.key">
          <mark v-if="seg.active" class="evidence-mark evidence-mark-active" data-testid="source-evidence-active">{{ seg.text }}</mark>
          <mark v-else-if="seg.highlighted" class="evidence-mark evidence-mark-secondary" data-testid="source-evidence-secondary">{{ seg.text }}</mark>
          <span v-else>{{ seg.text }}</span>
        </template>
      </div>

      <div v-if="activeEvidences.length" class="msp-ev-nav" aria-label="来源证据逐条定位">
        <UiButton v-if="activeEvidences.length > 1" size="sm" variant="ghost" aria-label="上一处证据" @click="locate(activeEvIdx - 1)">上一条</UiButton>
        <UiButton
          v-for="(ev, idx) in activeEvidences"
          :key="`${activeItem.candidate_id}-sev-${ev.evidence_id ?? idx}`"
          size="sm"
          :variant="idx === activeEvIdx ? 'primary' : 'ghost'"
          :data-ev-idx="idx"
          :title="ev.quote"
          data-testid="source-evidence-jump"
          @click="locate(idx)"
        >出处 {{ idx + 1 }}</UiButton>
        <UiButton v-if="activeEvidences.length > 1" size="sm" variant="ghost" aria-label="下一处证据" @click="locate(activeEvIdx + 1)">下一条</UiButton>
      </div>
    </template>
  </div>
</template>

<style scoped>
.material-source-panel { display: flex; flex-direction: column; gap: 8px; margin-top: 8px; min-width: 0; color: var(--text, #20262b); }
.msp-status { font-size: 13px; color: var(--secondary); padding: 8px 0; }
.msp-error { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; font-size: 13px; color: var(--danger); }
.msp-item-nav { display: flex; flex-wrap: wrap; gap: 6px; }
.msp-snapshot-head { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.msp-title { font-size: 13px; font-weight: 600; color: var(--text); overflow-wrap: anywhere; }
.msp-doc { font-size: 12px; color: var(--secondary); }
.msp-snapshot { margin: 0; display: grid; grid-template-columns: 1fr 1fr; gap: 4px 12px; font-size: 12px; }
.msp-snap-row { display: flex; gap: 6px; min-width: 0; }
.msp-snap-row dt { flex: none; color: var(--secondary); }
.msp-snap-row dd { margin: 0; color: var(--text); overflow-wrap: anywhere; }
.msp-pane { max-height: 280px; min-height: 120px; overflow-y: auto; white-space: pre-wrap; overflow-wrap: anywhere; padding: 10px 12px; border: 1px solid var(--line-strong); border-radius: var(--radius-sm, 8px); background: var(--surface, #fff); color: var(--text, #20262b); font-size: 13px; line-height: 1.7; }
.msp-pane:focus-visible { outline: 2px solid var(--focus-ring, var(--primary)); outline-offset: 1px; }
.evidence-mark { padding: 1px 0; border-radius: 2px; }
.evidence-mark-active { background: #ffe28a; color: #2b2100; box-shadow: 0 0 0 2px #d99b00; }
.evidence-mark-secondary { background: var(--warn-soft, rgba(255, 226, 138, 0.35)); color: var(--text); text-decoration: underline; text-decoration-color: var(--warn); text-decoration-thickness: 2px; text-underline-offset: 3px; }
.msp-ev-nav { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
@media (max-width: 640px) { .msp-snapshot { grid-template-columns: 1fr; } }
</style>
