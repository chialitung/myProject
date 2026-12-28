<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue';
import type { MaterialEvidence } from '../../api/ai';
import { UiButton } from '../../components/ui';
import { buildHighlightSegments, resolveEvidenceRange } from './materialLogic';

const props = defineProps<{ sourceText: string; activeEvidences: MaterialEvidence[]; index: number }>();
const activeEvidenceIdx = ref(0);
const highlightPaneRef = ref<HTMLElement | null>(null);

const highlightRanges = computed(() => {
  if (!props.activeEvidences.length) return [];
  return props.activeEvidences
    .map((ev, idx) => {
      const r = resolveEvidenceRange(props.sourceText, ev.quote, ev.start, ev.end);
      return r ? { ...r, active: idx === activeEvidenceIdx.value } : null;
    })
    .filter((r): r is NonNullable<typeof r> => Boolean(r));
});

const highlightSegments = computed(() => buildHighlightSegments(
  props.sourceText,
  highlightRanges.value.map((r) => ({ start: r.start, end: r.end, active: r.active })),
));

async function jump(index: number) {
  activeEvidenceIdx.value = index;
  await nextTick();
  highlightPaneRef.value?.querySelector('mark.evidence-mark-active')?.scrollIntoView?.({ block: 'center' });
}
watch(() => props.index, jump, { immediate: true });
</script>

<template>
  <p v-if="activeEvidences.length && !highlightRanges.some(r => r.active)" role="status">未找到对应段落，请核对原文。</p>
  <div ref="highlightPaneRef" class="highlight-pane" tabindex="0" role="region" aria-label="原文材料" data-testid="material-highlight-pane">
    <template v-for="seg in highlightSegments" :key="seg.key">
      <mark v-if="seg.active" class="evidence-mark evidence-mark-active" data-testid="evidence-mark">{{ seg.text }}</mark>
      <mark v-else-if="seg.highlighted" class="evidence-mark evidence-mark-secondary" data-testid="evidence-mark-secondary">{{ seg.text }}</mark>
      <span v-else>{{ seg.text }}</span>
    </template>
  </div>
  <div v-if="activeEvidences.length > 1" class="evidence-nav" aria-label="候选出处逐条跳转">
    <UiButton
      v-for="(ev, idx) in activeEvidences"
      :key="`${idx}-ev-${ev.evidence_id ?? idx}`"
      size="sm"
      :variant="idx === activeEvidenceIdx ? 'primary' : 'ghost'"
      :data-ev-idx="idx"
      :aria-label="`出处 ${idx + 1}，跳转到对应原文${ev.status ? `（${ev.status}）` : ''}`"
      data-testid="evidence-jump-btn"
      @click="jump(idx)"
    >出处 {{ idx + 1 }}</UiButton>
  </div>
</template>

<style scoped>
.highlight-pane { max-height: 65dvh; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; line-height: 1.8; color: var(--text); }
.highlight-pane:focus-visible { outline: 2px solid var(--focus-ring); }
.evidence-mark { padding: 1px 0; border-radius: 2px; }
.evidence-mark-active { background: var(--warn-soft); color: var(--text); box-shadow: inset 0 -2px 0 var(--warn); outline: 1px solid var(--warn); }
.evidence-mark-secondary { background: var(--warn-soft); color: var(--text); text-decoration: underline; text-decoration-color: var(--warn); text-decoration-thickness: 2px; text-underline-offset: 3px; }
.evidence-nav { display: flex; flex-wrap: wrap; gap: var(--space-2); padding: var(--space-3) var(--space-4); }

</style>
