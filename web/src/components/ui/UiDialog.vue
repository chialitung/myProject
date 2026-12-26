<script setup lang="ts">
import { computed, nextTick, ref, useId } from 'vue';
import { useOverlayFocus, useSevenState, type CloseRequestReason, type SevenState } from './shared';
import UiCloseButton from './UiCloseButton.vue';

export type UiDialogSize = 'sm' | 'md' | 'lg' | 'xl';

const props = withDefaults(
  defineProps<{
    open: boolean;
    title?: string;
    size?: UiDialogSize;
    variant?: 'default' | 'alert';
    closeOnOverlay?: boolean;
    confirmCapability?: 'delete-confirm' | 'conflict-merge';
    state?: SevenState;
    error?: string | boolean;
    loading?: boolean;
  }>(),
  { size: 'md', variant: 'default', closeOnOverlay: true, loading: false },
);

const emit = defineEmits<{ 'update:open': [value: boolean]; close: []; cancel: [] }>();
const panelRef = ref<HTMLElement | null>(null);
const titleId = `ui-dialog-${useId()}-title`;
const { rootProps } = useSevenState(props);
const isAlert = computed(() => props.variant === 'alert');
const sizeClass = computed(() => (isAlert.value ? 'ui-dialog-panel--sm' : `ui-dialog-panel--${props.size}`));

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
  kind: 'dialog',
  get variant() { return props.variant; },
  get closeOnOverlay() { return props.closeOnOverlay; },
  get confirmCapability() { return props.confirmCapability; },
  onClose: () => emit('close'),
});
</script>

<template>
  <Teleport to="body">
    <Transition name="ui-dialog" @after-leave="onAfterLeave">
      <div
        v-if="open && admitted"
        class="ui-overlay"
        @mousedown.self="!isAlert && closeOnOverlay && requestClose('overlay')"
      >
        <div
          ref="panelRef"
          :role="isAlert ? 'alertdialog' : 'dialog'"
          aria-modal="true"
          :aria-labelledby="title || $slots.header ? titleId : undefined"
          tabindex="-1"
          class="glass-surface ui-dialog-panel"
          :class="[sizeClass, { 'ui-dialog-panel--alert': isAlert }, rootProps.class]"
          :data-state="rootProps['data-state']"
        >
          <div v-if="!isAlert || title || $slots.header" class="ui-dialog-header" :class="{ 'ui-dialog-header--alert': isAlert }">
            <slot name="header" :title-id="titleId">
              <h2 v-if="title" :id="titleId" class="ui-dialog-title">{{ title }}</h2>
            </slot>
            <UiCloseButton v-if="!isAlert" label="关闭" @click="requestClose('close-button')" />
          </div>
          <div class="ui-dialog-body"><slot /></div>
          <footer v-if="$slots.footer" class="ui-dialog-footer"><slot name="footer" /></footer>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>
