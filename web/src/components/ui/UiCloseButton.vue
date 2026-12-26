<script setup lang="ts">
withDefaults(
  defineProps<{
    label?: string;
  }>(),
  { label: '关闭' },
);
</script>

<template>
  <button type="button" class="ui-close-btn" :aria-label="label">
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
      <path d="M18 6L6 18M6 6l12 12" />
    </svg>
  </button>
</template>
