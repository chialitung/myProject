<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, onUpdated, ref, useId, watch } from 'vue';
import { autoUpdate, flip, offset, shift, useFloating } from '@floating-ui/vue';
import { useSevenState, type SevenState } from './shared';
import UiButton from './UiButton.vue';

export interface DropdownItem {
  key: string;
  label: string;
  disabled?: boolean;
  danger?: boolean;
}

const props = withDefaults(
  defineProps<{
    items?: DropdownItem[];
    label?: string;
    open?: boolean;
    placement?: 'bottom-start' | 'bottom-end' | 'top-start' | 'bottom';
    disabled?: boolean;
    loading?: boolean;
    error?: string | boolean;
    state?: SevenState;
  }>(),
  { items: () => [], label: '更多操作', placement: 'bottom-start', open: undefined },
);

const emit = defineEmits<{ 'update:open': [value: boolean]; select: [item: DropdownItem] }>();
const internalOpen = ref(false);
const isOpen = computed(() => (props.open ?? internalOpen.value) && !props.disabled && !props.loading);
const activeIndex = ref(-1);
const reference = ref<HTMLElement | null>(null);
const triggerButton = ref<{ focus: () => void } | null>(null);
const menuRef = ref<HTMLElement | null>(null);
const menuId = `ui-menu-${useId()}`;

const { floatingStyles } = useFloating(reference, menuRef, {
  placement: computed(() => props.placement),
  middleware: [offset(4), flip(), shift({ padding: 8 })],
  whileElementsMounted: autoUpdate,
});

const { rootProps, interactionHandlers, isDisabled, isLoading } = useSevenState(props);

function enabledIndices(): number[] {
  return props.items.map((it, i) => (it.disabled ? -1 : i)).filter((i) => i >= 0);
}

function setOpen(value: boolean) {
  internalOpen.value = value;
  emit('update:open', value);
}

function openMenu() {
  if (isDisabled.value || isLoading.value) return;
  setOpen(true);
  const indices = enabledIndices();
  activeIndex.value = indices[0] ?? -1;
  nextTick(() => focusItem(activeIndex.value));
}

function resolveTriggerEl(): HTMLElement | null {
  const btn = triggerButton.value as unknown as { $el?: HTMLElement } | HTMLElement | null;
  const exposedEl = btn && '$el' in btn && btn.$el instanceof HTMLElement ? btn.$el : null;
  return exposedEl ?? reference.value?.querySelector<HTMLElement>('button:not([disabled]), [role="button"], [tabindex]:not([tabindex="-1"])') ?? null;
}

function syncTriggerAria() {
  const el = resolveTriggerEl();
  if (!el) return;
  el.setAttribute('aria-haspopup', 'menu');
  el.setAttribute('aria-expanded', isOpen.value ? 'true' : 'false');
  el.setAttribute('aria-controls', menuId);
}

function closeMenu(restoreFocus = true) {
  if (!isOpen.value) return;
  setOpen(false);
  if (restoreFocus) (resolveTriggerEl() ?? triggerButton.value)?.focus();
}

function focusItem(index: number) {
  if (index < 0) return;
  const buttons = menuRef.value?.querySelectorAll<HTMLButtonElement>('.ui-menu-item');
  buttons?.[index]?.focus();
}

function move(step: number) {
  const indices = enabledIndices();
  if (!indices.length) return;
  const pos = indices.indexOf(activeIndex.value);
  activeIndex.value = indices[pos < 0 ? 0 : (pos + step + indices.length) % indices.length];
  focusItem(activeIndex.value);
}

function choose(index: number) {
  const item = props.items[index];
  if (!item || item.disabled) return;
  emit('select', item);
  closeMenu(true);
}

function onTriggerKeydown(event: KeyboardEvent) {
  if (event.key === 'ArrowDown' || event.key === 'ArrowUp' || event.key === 'Enter' || event.key === ' ') {
    event.preventDefault();
    if (!isOpen.value) openMenu();
    else if (event.key === 'ArrowDown') move(1);
    else if (event.key === 'ArrowUp') move(-1);
    else choose(activeIndex.value);
  } else if (event.key === 'Escape') {
    event.preventDefault();
    event.stopPropagation();
    closeMenu(true);
  }
}

function onMenuKeydown(event: KeyboardEvent) {
  if (event.key === 'ArrowDown') { event.preventDefault(); move(1); }
  else if (event.key === 'ArrowUp') { event.preventDefault(); move(-1); }
  else if (event.key === 'Home') { event.preventDefault(); const i = enabledIndices()[0]; activeIndex.value = i ?? -1; focusItem(i ?? -1); }
  else if (event.key === 'End') { event.preventDefault(); const i = enabledIndices().at(-1); activeIndex.value = i ?? -1; focusItem(i ?? -1); }
  else if (event.key === 'Enter') { event.preventDefault(); choose(activeIndex.value); }
  else if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); closeMenu(true); }
  else if (event.key === 'Tab') closeMenu(false);
}

function onDocPointerdown(event: PointerEvent) {
  const target = event.target as Node | null;
  if (!target) return;
  if (!reference.value?.contains(target) && !menuRef.value?.contains(target)) closeMenu(false);
}

const handledEscape = new WeakSet<KeyboardEvent>();

function onWindowKeydownCapture(event: KeyboardEvent) {
  if (event.key !== 'Escape' || !isOpen.value || handledEscape.has(event)) return;
  handledEscape.add(event);
  event.preventDefault();
  event.stopPropagation();
  closeMenu(true);
}

watch(isOpen, (value) => {
  if (value) {
    document.addEventListener('pointerdown', onDocPointerdown, true);
    window.addEventListener('keydown', onWindowKeydownCapture, true);
    document.addEventListener('keydown', onWindowKeydownCapture, true);
  } else {
    document.removeEventListener('pointerdown', onDocPointerdown, true);
    window.removeEventListener('keydown', onWindowKeydownCapture, true);
    document.removeEventListener('keydown', onWindowKeydownCapture, true);
  }
  void nextTick(syncTriggerAria);
});

onMounted(syncTriggerAria);
onUpdated(syncTriggerAria);

onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', onDocPointerdown, true);
  window.removeEventListener('keydown', onWindowKeydownCapture, true);
  document.removeEventListener('keydown', onWindowKeydownCapture, true);
});
</script>

<template>
  <div
    ref="reference"
    class="ui-dropdown"
    :class="rootProps.class"
    :data-state="rootProps['data-state']"
    v-bind="interactionHandlers"
  >
    <slot name="trigger" :open="isOpen" :open-menu="openMenu">
      <UiButton ref="triggerButton" variant="secondary" :disabled="isDisabled" :loading="isLoading" aria-haspopup="menu" :aria-expanded="isOpen" :aria-controls="menuId" @click="isOpen ? closeMenu() : openMenu()" @keydown="onTriggerKeydown">
        {{ label }}
      </UiButton>
    </slot>
    <Teleport to="body">
      <div
        v-if="isOpen"
        :id="menuId"
        ref="menuRef"
        class="ui-menu-list"
        role="menu"
        :style="floatingStyles"
        @keydown="onMenuKeydown"
      >
        <button
          v-for="(item, index) in items"
          :key="item.key"
          type="button"
          role="menuitem"
          class="ui-menu-item"
          :class="[item.danger ? 'ui-menu-item--danger' : '', index === activeIndex ? 'is-active' : '']"
          :disabled="item.disabled"
          :tabindex="index === activeIndex ? 0 : -1"
          @mouseenter="activeIndex = index"
          @click="choose(index)"
        >
          {{ item.label }}
        </button>
      </div>
    </Teleport>
  </div>
</template>
