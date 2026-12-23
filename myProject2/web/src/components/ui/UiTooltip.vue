<script setup lang="ts">
import { computed, onBeforeUnmount, ref, useId, watch } from 'vue';
import { autoUpdate, flip, offset, shift, useFloating } from '@floating-ui/vue';

const props = withDefaults(
  defineProps<{
    content?: string;
    placement?: 'top' | 'bottom' | 'left' | 'right';
    open?: boolean;
    disabled?: boolean;
    delay?: number;
  }>(),
  { content: '', placement: 'top', delay: 120, open: undefined },
);

const emit = defineEmits<{ 'update:open': [value: boolean] }>();
const internalOpen = ref(false);
const isOpen = computed(() => (props.open !== undefined ? props.open : internalOpen.value) && !props.disabled);
const reference = ref<HTMLElement | null>(null);
const floating = ref<HTMLElement | null>(null);
const tooltipId = `ui-tooltip-${useId()}`;
let showTimer: ReturnType<typeof setTimeout> | null = null;

const { floatingStyles } = useFloating(reference, floating, {
  placement: computed(() => props.placement),
  middleware: [offset(8), flip(), shift({ padding: 8 })],
  whileElementsMounted: autoUpdate,
});

function setOpen(value: boolean) {
  internalOpen.value = value;
  emit('update:open', value);
}

function showSoon() {
  if (props.disabled) return;
  if (showTimer !== null) clearTimeout(showTimer);
  showTimer = setTimeout(() => setOpen(true), props.delay);
}

function hideNow() {
  if (showTimer !== null) {
    clearTimeout(showTimer);
    showTimer = null;
  }
  setOpen(false);
}

function onKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape' && isOpen.value) setOpen(false);
}

watch(isOpen, (value) => {
  if (value) document.addEventListener('keydown', onKeydown);
  else document.removeEventListener('keydown', onKeydown);
});

onBeforeUnmount(() => {
  if (showTimer !== null) clearTimeout(showTimer);
  document.removeEventListener('keydown', onKeydown);
});
</script>

<template>
  <span
    ref="reference"
    class="ui-tooltip-trigger"
    :aria-describedby="isOpen ? tooltipId : undefined"
    @mouseenter="showSoon"
    @mouseleave="hideNow"
    @focusin="showSoon"
    @focusout="hideNow"
  >
    <slot />
  </span>
  <Teleport to="body">
    <div
      v-if="isOpen"
      :id="tooltipId"
      ref="floating"
      role="tooltip"
      class="ui-floating-panel ui-tooltip"
      :style="floatingStyles"
    >
      <slot name="content">{{ content }}</slot>
    </div>
  </Teleport>
</template>
