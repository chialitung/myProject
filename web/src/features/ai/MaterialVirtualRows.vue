<script setup lang="ts">
import { computed } from 'vue';
import { useVirtualizer } from '@tanstack/vue-virtual';
import type { MaterialCandidate } from '../../api/ai';

const props = defineProps<{
  container: HTMLElement | null;
  rows: Array<{ key: string; items: MaterialCandidate[] }>;
}>();

// Keep scroll-driven renders local. Capture the current rows so a same-length
// filter change also invalidates the virtualizer's key lookup.
const virtualizer = useVirtualizer(computed(() => {
  const rows = props.rows;
  return {
    count: rows.length,
    getScrollElement: () => props.container,
    estimateSize: () => 162,
    getItemKey: (index: number) => rows[index].key,
    overscan: 4,
    initialRect: { width: 720, height: 680 },
  };
}));

// ResizeObserver handles subsequent height changes, including text wrapping.
const vMeasureRow = {
  mounted(el: HTMLElement) { virtualizer.value.measureElement(el); },
  unmounted() { virtualizer.value.measureElement(null); },
};
</script>

<template>
  <div class="virtual-canvas" :style="{ height: virtualizer.getTotalSize() + 'px' }">
    <div v-for="row in virtualizer.getVirtualItems()" :key="String(row.key)" v-measure-row
      class="virtual-row" :data-index="row.index" :style="{ transform: `translateY(${row.start}px)` }">
      <div v-if="rows[row.index]" class="candidate-pair">
        <slot :items="rows[row.index].items" />
      </div>
    </div>
  </div>
</template>

<style scoped>
.candidate-pair { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--space-5); padding: var(--space-1) var(--space-2) var(--space-3); }
@media (max-width: 960px) {
  .candidate-pair { grid-template-columns: minmax(0, 1fr); gap: var(--space-4); padding-inline: 0; }
}
.virtual-canvas { position: relative; width: 100%; min-width: 0; }
.virtual-row { position: absolute; top: 0; left: 0; width: 100%; box-sizing: border-box; padding-bottom: var(--space-2); }
</style>
