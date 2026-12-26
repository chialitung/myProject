<script setup lang="ts">
withDefaults(
  defineProps<{
    to?: string;
  }>(),
  { to: '/' },
);
</script>

<template>
  <RouterLink :to="to" class="ui-back-link">
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
      <path d="M15 18l-6-6 6-6" />
    </svg>
    <span>返回项目看板</span>
  </RouterLink>
</template>
