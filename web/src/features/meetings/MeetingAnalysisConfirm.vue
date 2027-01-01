<script setup lang="ts">
import { ref } from 'vue';
import { UiButton, UiPopover } from '../../components/ui';

defineProps<{ external: boolean; disabled: boolean; repeat?: boolean; active?: boolean }>();
const emit = defineEmits<{ confirm: [] }>();
const popup = ref<InstanceType<typeof UiPopover>>();
function confirm() {
  popup.value?.close();
  emit('confirm');
}
</script>

<template>
  <UiPopover ref="popup" placement="bottom" :title="repeat ? '重新生成会议纪要与分析？' : '生成会议纪要与分析？'">
    <template #reference>
      <UiButton variant="secondary" :aria-pressed="repeat ? undefined : !!active" :disabled="disabled">
        <slot />{{ repeat ? '重新分析' : '会议纪要与分析' }}
      </UiButton>
    </template>
    <div class="confirm-actions">
      <UiButton size="sm" variant="secondary" @click="popup?.toggle()">取消</UiButton>
      <UiButton size="sm" :disabled="disabled" @click="confirm">{{ external ? '同意外发并生成' : '确认生成' }}</UiButton>
    </div>
  </UiPopover>
</template>

<style scoped>
.confirm-actions { display:flex; justify-content:flex-end; gap:var(--space-3); margin-top:var(--space-4); }
</style>
