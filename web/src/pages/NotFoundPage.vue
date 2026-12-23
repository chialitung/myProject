<script setup lang="ts">
import { useRouter } from 'vue-router';
import { UiButton, UiEmptyState } from '../components/ui';

const router = useRouter();
</script>

<template>
  <UiEmptyState title="页面不存在" action-label="返回工作台" @action="router.push('/')" />
</template>
