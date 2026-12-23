<script setup lang="ts">
withDefaults(
  defineProps<{
    lines?: number;
    width?: string;
    height?: string;
    animate?: boolean;
  }>(),
  { lines: 3, width: '100%', height: '14px', animate: true },
);
</script>

<template>
  <div class="ui-skeleton" role="status" aria-busy="true">
    <span class="sr-only">加载中</span>
    <span
      v-for="index in lines"
      :key="index"
      class="ui-skeleton-bar"
      :class="animate ? 'skeleton-breathe' : ''"
      :style="{ width: index === lines && lines > 1 ? '68%' : width, height }"
      aria-hidden="true"
    />
  </div>
</template>
