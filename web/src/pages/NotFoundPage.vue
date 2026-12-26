<script setup lang="ts">
import { UiBackLink, UiEmptyState } from '../components/ui';
</script>

<template>
  <UiEmptyState title="页面不存在">
    <template #actions>
      <UiBackLink to="/" />
    </template>
  </UiEmptyState>
</template>
