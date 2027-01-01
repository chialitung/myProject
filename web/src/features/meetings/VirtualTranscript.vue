<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue';
import { useVirtualizer } from '@tanstack/vue-virtual';
import { UiButton, UiInput } from '../../components/ui';
import type { Turn } from './recorder';

const props = defineProps<{
  turns: Turn[];
  edits?: Record<string, string> | null;
  live?: boolean;
  compact?: boolean;
  active?: boolean;
}>();
const viewport = ref<HTMLElement>();
const query = ref('');
const searching = ref(false);
const cursor = ref(0);
const phrase = computed(() => query.value.trim().toLocaleLowerCase());
const matches = computed(() => {
  if (!phrase.value) return [];
  const indices: number[] = [];
  props.turns.forEach((turn, i) => {
    const text = props.edits?.[turn.start] ?? turn.text;
    if (text.toLocaleLowerCase().includes(phrase.value)) indices.push(i);
  });
  return indices;
});
const match = computed(() => matches.value[cursor.value]);
const list = useVirtualizer<HTMLElement, HTMLElement, number>(computed(() => {
  const rows = props.turns;
  return {
    count: rows.length,
    getScrollElement: () => viewport.value ?? null,
    getItemKey: (i: number) => rows[i].start,
    estimateSize: () => props.compact ? 112 : 100,
    overscan: 5,
    anchorTo: props.live ? 'end' as const : 'start' as const,
    followOnAppend: !!props.live,
    scrollEndThreshold: props.live ? 100 : 1,
  };
}));
// Reused elements can change index when a speaker review filters the list.
const vMeasure = {
  mounted(el: HTMLElement) { list.value.measureElement(el); },
  updated(el: HTMLElement, binding: {value:number; oldValue?:number|null}) {
    if (binding.value !== binding.oldValue) list.value.measureElement(el);
  },
  unmounted() { list.value.measureElement(null); },
};
// At the scrollbar limit, the last rows can still grow after their first
// measurement. Preserve the user's bottom position through those updates.
let atBottom = false;
function rememberBottom() {
  const el = viewport.value;
  if (el && el.clientHeight) {
    atBottom = el.scrollTop > 0 && el.scrollHeight - el.clientHeight - el.scrollTop <= 2;
  }
}
watch(() => list.value.getTotalSize(), () => {
  const el = viewport.value;
  if (atBottom && el?.clientHeight) el.scrollTop = el.scrollHeight;
}, { flush: 'post' });
function go(index: number, align: 'auto'|'center'|'start' = 'auto') {
  if (index < 0 || index >= props.turns.length) return;
  atBottom = false;
  list.value.scrollToIndex(index, { align });
}
function seek(sample: number) {
  // Ordered, non-overlapping speech segments. Skip silence between turns.
  let lo = 0, hi = props.turns.length;
  while (lo < hi) {
    const mid = (lo + hi) >>> 1;
    if (props.turns[mid].end <= sample) lo = mid + 1;
    else hi = mid;
  }
  if (props.active !== false && props.turns[lo]?.start <= sample) go(lo);
}
function move(step: number) {
  const n = matches.value.length;
  if (!n) return;
  cursor.value = (cursor.value + step + n) % n;
  go(match.value, 'center');
}
watch([phrase, () => props.edits], () => {
  cursor.value = 0;
  if (matches.value.length) go(match.value, 'center');
}, { flush: 'post' });
watch(matches, rows => { if (cursor.value >= rows.length) cursor.value = 0; });
function toggleSearch() {
  searching.value = !searching.value;
  if (!searching.value) query.value = '';
  else void nextTick(() => viewport.value?.parentElement?.querySelector('input')?.focus());
}
defineExpose({ viewport, seek, searching, toggleSearch, reset: () => go(0, 'start') });
</script>

<template>
  <div class="virtual-transcript">
    <div v-if="(compact && turns.length) || searching" class="transcript-search">
      <UiButton v-if="compact" variant="ghost" size="sm" :aria-expanded="searching" @click="toggleSearch">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true">
          <circle cx="10" cy="10" r="6.5"/><path d="M15 15l6 6"/>
        </svg>{{ searching ? '关闭查找' : '查找' }}
      </UiButton>
      <template v-if="searching">
        <UiInput v-model="query" type="search" label="查找发言" @enter="move(1)" />
        <small role="status">{{ matches.length ? (cursor+1)+' / '+matches.length : phrase ? '无匹配' : '' }}</small>
        <UiButton size="sm" variant="ghost" :disabled="!matches.length" @click="move(-1)">上一段</UiButton>
        <UiButton size="sm" variant="ghost" :disabled="!matches.length" @click="move(1)">下一段</UiButton>
      </template>
    </div>
    <div ref="viewport" @scroll.passive="rememberBottom" class="scroll" :class="{ compact }" tabindex="0" aria-label="发言列表" role="region">
      <div class="canvas" :style="{height: list.getTotalSize()+'px'}">
        <div v-for="row in list.getVirtualItems()" :key="row.key" v-measure="row.index" :data-index="row.index"
          class="turn" :class="{found:match===row.index}" :style="{transform:'translateY('+row.start+'px)'}">
          <slot v-if="turns[row.index]" :turn="turns[row.index]" />
        </div>
      </div>
      <slot name="tail"/>
    </div>
  </div>
</template>

<style scoped>
.canvas {position:relative;min-width:0}
.turn {position:absolute;inset:0 0 auto;display:flow-root}
.found {background:var(--accent-soft)}
.scroll {overflow-anchor:none}
.compact {max-height:55dvh;overflow:auto}
.transcript-search {display:flex;align-items:center;gap:var(--space-2);flex-wrap:wrap}
.transcript-search .ui-field {flex:1 1 160px;min-width:0}
.transcript-search :deep(label) {position:absolute;clip-path:inset(50%);width:1px;height:1px;overflow:hidden}
</style>
