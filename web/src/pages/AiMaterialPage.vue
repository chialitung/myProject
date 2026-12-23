<script setup lang="ts">
import MaterialStudio from '../features/ai/MaterialStudio.vue';
</script>

<template>
  <div class="ai-material-page" data-view="ai-material">
    <header class="page-header">
      <h1 class="page-title">AI 整理</h1>
    </header>
    <MaterialStudio />
  </div>
</template>

<style scoped>
.ai-material-page { padding: var(--space-5) var(--space-6) var(--space-6); max-width: 1600px; margin: 0 auto; display: flex; flex-direction: column; gap: var(--space-4); }
.page-header { display: flex; align-items: center; justify-content: space-between; }
.page-title { margin: 0; font-size: var(--fs-xl); font-weight: 600; color: var(--ink); }
</style>
