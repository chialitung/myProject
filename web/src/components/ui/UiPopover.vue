<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, onUpdated, ref, useAttrs, useId, watch } from 'vue';
import { autoUpdate, flip, offset, shift, useFloating } from '@floating-ui/vue';
import { getFocusable } from './shared';

defineOptions({ inheritAttrs: false });

const props = withDefaults(
  defineProps<{
    open?: boolean;
    title?: string;
    placement?: 'bottom' | 'bottom-start' | 'bottom-end' | 'top' | 'top-start' | 'right-start' | 'left-start';
    ariaLabel?: string;
  }>(),
  { placement: 'bottom-start', open: undefined },
);

const attrs = useAttrs();
const emit = defineEmits<{ 'update:open': [value: boolean]; close: [] }>();
const internalOpen = ref(false);
const isOpen = computed(() => props.open ?? internalOpen.value);
const reference = ref<HTMLElement | null>(null);
const floating = ref<HTMLElement | null>(null);
const popoverId = `ui-popover-${useId()}`;
const titleId = `${popoverId}-title`;

const explicitLabel = computed(
  () => props.ariaLabel || (typeof attrs['aria-label'] === 'string' ? attrs['aria-label'] : ''),
);

const { floatingStyles } = useFloating(reference, floating, {
  placement: computed(() => props.placement),
  middleware: [offset(8), flip(), shift({ padding: 8 })],
  whileElementsMounted: autoUpdate,
});

function triggerButton(): HTMLElement | null {
  return (
    reference.value?.querySelector<HTMLElement>(
      'button:not([disabled]), [role="button"]:not([aria-disabled="true"]), a[href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
    ) ?? null
  );
}

function syncTriggerAria() {
  const btn = triggerButton();
  if (!btn) return;
  if (btn.tagName === 'BUTTON' && !btn.getAttribute('type')) btn.setAttribute('type', 'button');
  btn.setAttribute('aria-expanded', isOpen.value ? 'true' : 'false');
  btn.setAttribute('aria-controls', popoverId);
}

function applyOpen(value: boolean) {
  const wasOpen = isOpen.value;
  if (wasOpen === value) {
    syncTriggerAria();
    return;
  }
  internalOpen.value = value;
  emit('update:open', value);
  if (wasOpen && !value) emit('close');
  syncTriggerAria();
}

function focusTrigger() {
  const btn = triggerButton();
  if (btn && btn.isConnected) {
    btn.focus();
    return;
  }
  const fallback =
    reference.value?.closest<HTMLElement>('main, .app-main') ??
    document.querySelector<HTMLElement>('main, .app-main');
  fallback?.focus?.();
}

function closeAndFocusTrigger() {
  applyOpen(false);
  focusTrigger();
}

function closeWithoutFocusRestore() {
  applyOpen(false);
}

function focusAdjacentToTrigger(offsetFromTrigger: number) {
  applyOpen(false);
  void nextTick(() => {
    const btn = triggerButton();
    const all = getFocusable(document.body);
    const idx = btn ? all.indexOf(btn) : -1;
    const target = idx >= 0 ? all[idx + offsetFromTrigger] ?? null : null;
    if (target) target.focus();
    else focusTrigger();
  });
}

function openFromKeyboard() {
  applyOpen(true);
  void nextTick(() => {
    if (!isOpen.value) return;
    syncTriggerAria();
    const panel = floating.value;
    if (!panel) return;
    (getFocusable(panel)[0] ?? panel).focus();
  });
}

function toggle(focusInside: unknown = false) {
  const intoPanel = focusInside === true;
  if (isOpen.value) closeAndFocusTrigger();
  else if (intoPanel) openFromKeyboard();
  else {
    applyOpen(true);
    void nextTick(syncTriggerAria);
  }
}

let ignoreClick = false;

function onReferenceClick(event: MouseEvent) {
  const target = event.target as HTMLElement | null;
  if (target?.closest('button:disabled, [aria-disabled="true"]')) return;
  if (ignoreClick) return;
  toggle(false);
}

function onReferenceKeydown(event: KeyboardEvent) {
  if (event.key !== 'Enter' && event.key !== ' ') return;
  if (event.ctrlKey || event.metaKey || event.altKey || event.repeat) return;
  const btn = triggerButton();
  const target = event.target as Node | null;
  if (!btn || !target || (target !== btn && !btn.contains(target))) return;
  event.preventDefault();
  event.stopPropagation();
  ignoreClick = true;
  setTimeout(() => {
    ignoreClick = false;
  }, 0);
  if (isOpen.value) closeAndFocusTrigger();
  else openFromKeyboard();
}

function onDocumentPointerdown(event: PointerEvent) {
  const target = event.target as Node | null;
  if (!target) return;
  if (!reference.value?.contains(target) && !floating.value?.contains(target)) {
    closeWithoutFocusRestore();
  }
}

function onDocumentFocusin(event: FocusEvent) {
  if (!isOpen.value) return;
  const target = event.target as Node | null;
  if (!target) return;
  if (floating.value?.contains(target) || reference.value?.contains(target)) return;
  closeWithoutFocusRestore();
}

const handledKeys = new WeakSet<KeyboardEvent>();

function onKeydownCapture(event: KeyboardEvent) {
  if (!isOpen.value || handledKeys.has(event)) return;
  if (event.key === 'Escape') {
    handledKeys.add(event);
    event.preventDefault();
    event.stopPropagation();
    closeAndFocusTrigger();
    return;
  }
  if (event.key !== 'Tab') return;
  const active = document.activeElement as HTMLElement | null;
  const panel = floating.value;
  if (!active || !panel) return;

  if (panel.contains(active)) {
    handledKeys.add(event);
    event.preventDefault();
    event.stopPropagation();
    const focusables = getFocusable(panel);
    const idx = focusables.indexOf(active);
    if (!focusables.length || idx < 0) {
      focusAdjacentToTrigger(event.shiftKey ? -1 : 1);
    } else if (event.shiftKey) {
      if (idx === 0) focusTrigger();
      else focusables[idx - 1].focus();
    } else if (idx < focusables.length - 1) {
      focusables[idx + 1].focus();
    } else {
      focusAdjacentToTrigger(1);
    }
    return;
  }

  const btn = triggerButton();
  if (btn && (active === btn || btn.contains(active))) {
    handledKeys.add(event);
    event.preventDefault();
    event.stopPropagation();
    focusAdjacentToTrigger(event.shiftKey ? -1 : 1);
  }
}

function addListeners() {
  window.addEventListener('keydown', onKeydownCapture, true);
  document.addEventListener('keydown', onKeydownCapture, true);
  document.addEventListener('pointerdown', onDocumentPointerdown, true);
  document.addEventListener('focusin', onDocumentFocusin, true);
}

function removeListeners() {
  window.removeEventListener('keydown', onKeydownCapture, true);
  document.removeEventListener('keydown', onKeydownCapture, true);
  document.removeEventListener('pointerdown', onDocumentPointerdown, true);
  document.removeEventListener('focusin', onDocumentFocusin, true);
}

watch(
  isOpen,
  (value) => {
    removeListeners();
    if (value) {
      addListeners();
      void nextTick(syncTriggerAria);
    }
  },
  { immediate: true },
);

onMounted(syncTriggerAria);
onUpdated(syncTriggerAria);

onBeforeUnmount(removeListeners);

defineExpose({ toggle: () => toggle(false), close: () => closeWithoutFocusRestore() });
</script>

<template>
  <span
    ref="reference"
    class="ui-popover-reference"
    @click="onReferenceClick"
    @keydown="onReferenceKeydown"
  >
    <slot name="reference" :open="isOpen" :toggle="toggle" />
  </span>
  <Teleport to="body">
    <div
      v-if="isOpen"
      :id="popoverId"
      ref="floating"
      class="ui-floating-panel ui-popover-panel"
      role="dialog"
      tabindex="-1"
      :aria-label="explicitLabel || (!title ? '浮层' : undefined)"
      :aria-labelledby="title ? titleId : undefined"
      :style="floatingStyles"
    >
      <p v-if="title" :id="titleId" class="ui-popover-title">{{ title }}</p>
      <slot />
    </div>
  </Teleport>
</template>
