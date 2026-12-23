<script setup lang="ts">
import { computed, ref, useId } from 'vue';
import { useOverlayFocus, useSevenState, type SevenState } from './shared';

const props = withDefaults(
  defineProps<{
    open: boolean;
    title?: string;
    width?: string;
    closeOnOverlay?: boolean;
    state?: SevenState;
    error?: string | boolean;
    loading?: boolean;
  }>(),
  { width: '480px', closeOnOverlay: true },
);

const emit = defineEmits<{ 'update:open': [value: boolean]; close: [] }>();
const panelRef = ref<HTMLElement | null>(null);
const titleId = `ui-dialog-${useId()}-title`;
const { rootProps } = useSevenState(props);
const panelWidth = computed(() => (props.width.includes('px') || props.width.includes('%') || props.width.includes('rem') ? props.width : `${props.width}px`));

function requestClose() {
  emit('update:open', false);
  emit('close');
}

useOverlayFocus(() => props.open, panelRef, requestClose);
</script>

<template>
  <Teleport to="body">
    <div v-if="open" class="ui-overlay" @mousedown.self="closeOnOverlay && requestClose()">
      <div
        ref="panelRef"
        role="dialog"
        aria-modal="true"
        :aria-labelledby="title ? titleId : undefined"
        tabindex="-1"
        class="glass-surface ui-dialog-panel"
        :class="rootProps.class"
        :data-state="rootProps['data-state']"
        :style="{ width: panelWidth }"
      >
        <div v-if="title || $slots.header || $slots['close-button'] !== undefined" class="ui-dialog-header">
          <slot name="header">
            <h2 v-if="title" :id="titleId" class="ui-dialog-title">{{ title }}</h2>
          </slot>
          <button type="button" class="ui-close-btn" aria-label="关闭" @click="requestClose">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M18 6L6 18M6 6l12 12" /></svg>
          </button>
        </div>
        <div class="ui-dialog-body"><slot /></div>
        <div v-if="$slots.footer" class="ui-dialog-footer"><slot name="footer" /></div>
      </div>
    </div>
  </Teleport>
</template>
