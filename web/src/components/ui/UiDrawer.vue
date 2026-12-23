<script setup lang="ts">
import { computed, ref, useId } from 'vue';
import { useOverlayFocus, useSevenState, type SevenState } from './shared';
import UiSkeleton from './UiSkeleton.vue';

const props = withDefaults(
  defineProps<{
    open: boolean;
    title?: string;
    width?: string;
    closeOnOverlay?: boolean;
    loading?: boolean;
    error?: string | boolean;
    state?: SevenState;
    stackedUnder?: boolean;
  }>(),
  { width: '560px', closeOnOverlay: true, loading: false, stackedUnder: false },
);

const emit = defineEmits<{ 'update:open': [value: boolean]; close: [] }>();
const panelRef = ref<HTMLElement | null>(null);
const titleId = `ui-drawer-${useId()}-title`;
const { rootProps, isError, errorText } = useSevenState(props);
const panelWidth = computed(() => (/^(?:\d|\.)/.test(props.width) && !/[^\d.]$/.test(props.width) ? `${props.width}px` : props.width));

function requestClose() {
  emit('update:open', false);
  emit('close');
}

useOverlayFocus(() => props.open, panelRef, requestClose);
</script>

<template>
  <Teleport to="body">
    <template v-if="open">
      <div class="ui-drawer-root drawer-overlay-enter-active" @mousedown="closeOnOverlay && requestClose()" />
      <aside
        ref="panelRef"
        role="dialog"
        aria-modal="true"
        :aria-labelledby="title ? titleId : undefined"
        :aria-busy="loading || undefined"
        tabindex="-1"
        class="glass-surface ui-drawer-panel drawer-panel-enter-active"
        :class="[rootProps.class, stackedUnder ? 'drawer-panel--stacked-under' : '']"
        :data-state="rootProps['data-state']"
        :style="{ width: panelWidth }"
      >
        <div class="ui-drawer-header">
          <slot name="header">
            <h2 v-if="title" :id="titleId" class="ui-drawer-title">{{ title }}</h2>
          </slot>
          <button type="button" class="ui-close-btn" aria-label="关闭抽屉" :class="{ 'is-error': isError }" @click="requestClose">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M18 6L6 18M6 6l12 12" /></svg>
          </button>
        </div>
        <div class="ui-drawer-body">
          <UiSkeleton v-if="loading" :lines="6" />
          <p v-else-if="errorText" class="ui-field-error" role="alert">{{ errorText }}</p>
          <slot v-else />
        </div>
        <div v-if="$slots.footer" class="ui-dialog-footer"><slot name="footer" /></div>
      </aside>
    </template>
  </Teleport>
</template>
