<script setup lang="ts">
import { computed, onBeforeUnmount, ref, useId, watch } from 'vue';
import { autoUpdate, flip, offset, shift, useFloating } from '@floating-ui/vue';

const props = withDefaults(
  defineProps<{
    open?: boolean;
    title?: string;
    placement?: 'bottom' | 'bottom-start' | 'bottom-end' | 'top' | 'top-start' | 'right-start' | 'left-start';
    ariaLabel?: string;
  }>(),
  { placement: 'bottom-start', open: undefined },
);

const emit = defineEmits<{ 'update:open': [value: boolean]; close: [] }>();
const internalOpen = ref(false);
const isOpen = computed(() => props.open ?? internalOpen.value);
const reference = ref<HTMLElement | null>(null);
const floating = ref<HTMLElement | null>(null);
const popoverId = `ui-popover-${useId()}`;

const { floatingStyles } = useFloating(reference, floating, {
  placement: computed(() => props.placement),
  middleware: [offset(8), flip(), shift({ padding: 8 })],
  whileElementsMounted: autoUpdate,
});

function setOpen(value: boolean) {
  const wasOpen = isOpen.value;
  internalOpen.value = value;
  emit('update:open', value);
  if (wasOpen && !value) {
    emit('close');
    const focusable = reference.value?.querySelector<HTMLElement>('button, [tabindex]') ?? reference.value;
    focusable?.focus?.();
  }
}

function toggle() {
  setOpen(!isOpen.value);
}

function onDocumentPointerdown(event: PointerEvent) {
  const target = event.target as Node | null;
  if (!target) return;
  if (!reference.value?.contains(target) && !floating.value?.contains(target)) setOpen(false);
}

function onKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape' && isOpen.value) {
    event.preventDefault();
    event.stopPropagation();
    setOpen(false);
  }
}

watch(isOpen, (value) => {
  if (value) {
    document.addEventListener('pointerdown', onDocumentPointerdown, true);
    document.addEventListener('keydown', onKeydown, true);
  } else {
    document.removeEventListener('pointerdown', onDocumentPointerdown, true);
    document.removeEventListener('keydown', onKeydown, true);
  }
});

onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', onDocumentPointerdown, true);
  document.removeEventListener('keydown', onKeydown, true);
});

defineExpose({ toggle, close: () => setOpen(false) });
</script>

<template>
  <span ref="reference" class="ui-popover-reference" @click="toggle">
    <slot name="reference" :open="isOpen" :toggle="toggle" />
  </span>
  <Teleport to="body">
    <div
      v-if="isOpen"
      :id="popoverId"
      ref="floating"
      class="ui-floating-panel ui-popover-panel"
      role="dialog"
      :aria-label="ariaLabel || title || undefined"
      :aria-labelledby="title ? `${popoverId}-title` : undefined"
      :style="floatingStyles"
    >
      <p v-if="title" :id="`${popoverId}-title`" class="ui-popover-title">{{ title }}</p>
      <slot />
    </div>
  </Teleport>
</template>
