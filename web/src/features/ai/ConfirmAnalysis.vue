<script setup lang="ts">
import { ref } from 'vue';
import { UiButton, UiPopover } from '../../components/ui';

const props = defineProps<{ disabled: boolean; loading: boolean; force?: boolean }>();
const emit = defineEmits<{ confirm: [] }>();
const popup = ref<InstanceType<typeof UiPopover>>();
function confirm() {
  if (props.disabled || props.loading) return;
  popup.value?.close();
  emit('confirm');
}
</script>

<template>
  <UiPopover ref="popup" placement="top" :title="force ? '确认强制提取？' : '分析这份资料？'">
    <template #reference>
      <UiButton variant="primary" :loading="loading" :disabled="disabled"
        :data-testid="force ? 'material-force-extract' : 'material-start'">
        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><path d="M10 4Q11 12 19 13Q11 14 10 22Q9 14 1 13Q9 12 10 4ZM19 1v8m-4-4h8"/></svg>
        {{ force ? '强制提取' : '开始分析' }}
      </UiButton>
    </template>
    <div class="confirm-actions">
      <UiButton size="sm" variant="secondary" data-testid="cancel-analysis" @click="popup?.toggle()">取消</UiButton>
      <UiButton size="sm" variant="primary" data-testid="confirm-analysis" :disabled="disabled || loading" @click="confirm">确认分析</UiButton>
    </div>
  </UiPopover>
</template>

<style scoped>
.confirm-actions { display: flex; justify-content: flex-end; gap: var(--space-4); margin-top: var(--space-5); }
</style>
