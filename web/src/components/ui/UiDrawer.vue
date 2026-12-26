<script setup lang="ts">
import { nextTick, ref, useId } from 'vue';
import { useOverlayFocus, useSevenState, type CloseRequestReason, type SevenState } from './shared';
import UiSkeleton from './UiSkeleton.vue';
import UiCloseButton from './UiCloseButton.vue';

export type UiDrawerSize = 'sm' | 'md' | 'lg';

const props = withDefaults(
  defineProps<{
    open: boolean;
    title?: string;
    size?: UiDrawerSize;
    closeOnOverlay?: boolean;
    loading?: boolean;
    error?: string | boolean;
    state?: SevenState;
    stackedUnder?: boolean;
  }>(),
  { size: 'md', closeOnOverlay: true, loading: false, stackedUnder: false },
);

const emit = defineEmits<{ 'update:open': [value: boolean]; close: []; cancel: [] }>();
const panelRef = ref<HTMLElement | null>(null);
const titleId = `ui-drawer-${useId()}-title`;
const { rootProps, errorText } = useSevenState(props);

let requestPending = false;
function requestClose(_reason: CloseRequestReason = 'close-button') {
  if (!props.open || requestPending) return;
  requestPending = true;
  emit('cancel');
  emit('update:open', false);
  void nextTick(() => {
    requestPending = false;
  });
}

const { admitted, onAfterLeave } = useOverlayFocus(() => props.open, panelRef, requestClose, {
  kind: 'drawer',
  get closeOnOverlay() { return props.closeOnOverlay; },
  onClose: () => emit('close'),
});
</script>

<template>
  <Teleport to="body">
    <Transition name="drawer-overlay">
      <div v-if="open && admitted" class="ui-drawer-root" @mousedown="closeOnOverlay && requestClose('overlay')" />
    </Transition>
    <Transition name="drawer-panel" @after-leave="onAfterLeave">
      <div
        v-if="open && admitted"
        ref="panelRef"
        role="dialog"
        aria-modal="true"
        :aria-labelledby="title || $slots.header ? titleId : undefined"
        :aria-busy="loading || undefined"
        tabindex="-1"
        class="glass-surface ui-drawer-panel"
        :class="[`ui-drawer-panel--${size}`, rootProps.class, stackedUnder ? 'drawer-panel--stacked-under' : '']"
        :data-state="rootProps['data-state']"
      >
        <div class="ui-drawer-header">
          <UiCloseButton label="关闭抽屉" class="ui-drawer-close" @click="requestClose('close-button')" />
          <slot name="header" :title-id="titleId">
            <h2 v-if="title" :id="titleId" class="ui-drawer-title">{{ title }}</h2>
          </slot>
          <div v-if="$slots['header-actions']" class="ui-drawer-header-actions"><slot name="header-actions" /></div>
        </div>
        <div class="ui-drawer-body">
          <UiSkeleton v-if="loading" :lines="6" />
          <p v-else-if="errorText" class="ui-field-error" role="alert">{{ errorText }}</p>
          <slot v-else />
        </div>
        <footer v-if="$slots.footer" class="ui-drawer-footer"><slot name="footer" /></footer>
      </div>
    </Transition>
  </Teleport>
</template>
