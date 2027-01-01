<script setup lang="ts">
import { computed, onBeforeUnmount, ref, useId, watch } from 'vue';
import { autoUpdate, flip, offset, shift, useFloating } from '@floating-ui/vue';
import { useSevenState, type SevenState } from './shared';

export interface SelectOption {
  value: string | number;
  label: string;
  selectedLabel?: string;
  disabled?: boolean;
}

const props = withDefaults(
  defineProps<{
    modelValue?: string | number | null;
    options: SelectOption[];
    placeholder?: string;
    label?: string;
    disabled?: boolean;
    loading?: boolean;
    error?: string | boolean;
    state?: SevenState;
    id?: string;
    placement?: 'bottom-start' | 'bottom' | 'top-start';
  }>(),
  { modelValue: null, placeholder: '请选择', placement: 'bottom-start' },
);

const emit = defineEmits<{
  'update:modelValue': [value: string | number];
  change: [option: SelectOption];
  open: [];
}>();

const autoId = useId();
const triggerId = computed(() => props.id ?? `ui-select-${autoId}`);
const listboxId = computed(() => `${triggerId.value}-listbox`);
const errorId = computed(() => `${triggerId.value}-error`);
const open = ref(false);
const highlighted = ref(-1);
const rootRef = ref<HTMLElement | null>(null);
const triggerRef = ref<HTMLButtonElement | null>(null);
const menuRef = ref<HTMLElement | null>(null);

const { floatingStyles } = useFloating(triggerRef, menuRef, {
  placement: computed(() => props.placement),
  middleware: [offset(4), flip(), shift({ padding: 8 })],
  whileElementsMounted: autoUpdate,
});

const { rootProps, interactionHandlers, isDisabled, isLoading, isError, errorText } = useSevenState(props);
const selectedOption = computed(() => props.options.find((o) => o.value === props.modelValue) ?? null);
const displayLabel = computed(() => selectedOption.value?.selectedLabel ?? selectedOption.value?.label ?? props.placeholder);

function enabledIndexes(): number[] {
  return props.options.map((o, i) => (o.disabled ? -1 : i)).filter((i) => i >= 0);
}

function moveHighlight(step: number) {
  const enabled = enabledIndexes();
  if (!enabled.length) return;
  const pos = enabled.indexOf(highlighted.value);
  const next = pos < 0 ? (step > 0 ? 0 : enabled.length - 1) : (pos + step + enabled.length) % enabled.length;
  highlighted.value = enabled[next];
}

function openMenu(initial?: 'first' | 'last') {
  if (isDisabled.value) return;
  open.value = true;
  emit('open');
  const selectedIdx = props.options.findIndex((o) => o.value === props.modelValue && !o.disabled);
  highlighted.value = selectedIdx >= 0 ? selectedIdx : initial === 'last' ? enabledIndexes().at(-1) ?? -1 : enabledIndexes()[0] ?? -1;
}

function closeMenu(restoreFocus = false) {
  open.value = false;
  if (restoreFocus) triggerRef.value?.focus();
}

function choose(index: number) {
  const option = props.options[index];
  if (!option || option.disabled) return;
  emit('update:modelValue', option.value);
  emit('change', option);
  closeMenu(true);
}

function onTriggerKeydown(event: KeyboardEvent) {
  if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault();
    if (!open.value) openMenu(event.key === 'ArrowUp' ? 'last' : 'first');
    else moveHighlight(event.key === 'ArrowDown' ? 1 : -1);
  } else if (event.key === 'Enter' || event.key === ' ') {
    event.preventDefault();
    if (!open.value) openMenu();
    else if (highlighted.value >= 0) choose(highlighted.value);
  } else if (event.key === 'Escape' && open.value) {
    event.preventDefault();
    event.stopPropagation();
    closeMenu(true);
  } else if (event.key === 'Tab' && open.value) {
    closeMenu(false);
  }
}

function onDocPointerdown(event: PointerEvent) {
  const target = event.target as Node | null;
  if (!target) return;
  if (!rootRef.value?.contains(target) && !menuRef.value?.contains(target)) closeMenu(false);
}

const handledEscape = new WeakSet<KeyboardEvent>();

function onWindowKeydownCapture(event: KeyboardEvent) {
  if (event.key !== 'Escape' || !open.value || handledEscape.has(event)) return;
  handledEscape.add(event);
  event.preventDefault();
  event.stopPropagation();
  closeMenu(true);
}

watch(open, (value) => {
  if (value) {
    document.addEventListener('pointerdown', onDocPointerdown, true);
    window.addEventListener('keydown', onWindowKeydownCapture, true);
    document.addEventListener('keydown', onWindowKeydownCapture, true);
  } else {
    document.removeEventListener('pointerdown', onDocPointerdown, true);
    window.removeEventListener('keydown', onWindowKeydownCapture, true);
    document.removeEventListener('keydown', onWindowKeydownCapture, true);
  }
});

onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', onDocPointerdown, true);
  window.removeEventListener('keydown', onWindowKeydownCapture, true);
  document.removeEventListener('keydown', onWindowKeydownCapture, true);
});
</script>

<template>
  <div ref="rootRef" class="ui-field" :class="rootProps.class" :data-state="rootProps['data-state']" v-bind="interactionHandlers">
    <label v-if="label" :for="triggerId" class="ui-field-label">{{ label }}</label>
    <button
      :id="triggerId"
      ref="triggerRef"
      type="button"
      class="ui-select-trigger"
      role="combobox"
      aria-haspopup="listbox"
      :aria-expanded="open"
      :aria-controls="listboxId"
      :aria-activedescendant="open && highlighted >= 0 ? `${listboxId}-${highlighted}` : undefined"
      :aria-invalid="isError || undefined"
      :aria-busy="isLoading || undefined"
      :aria-describedby="errorText ? errorId : undefined"
      :disabled="isDisabled"
      @click="open ? closeMenu() : openMenu()"
      @keydown="onTriggerKeydown"
    >
      <span :class="{ 'ui-select-placeholder': !selectedOption }">{{ displayLabel }}</span>
      <span aria-hidden="true">▾</span>
    </button>
    <Teleport to="body">
      <ul
        v-if="open"
        :id="listboxId"
        ref="menuRef"
        class="ui-select-menu"
        role="listbox"
        :aria-labelledby="triggerId"
        :style="floatingStyles"
      >
        <li
          v-for="(option, index) in options"
          :id="`${listboxId}-${index}`"
          :key="option.value"
          class="ui-select-option"
          :class="{ 'is-highlighted': highlighted === index, 'is-active': highlighted === index, 'is-disabled': option.disabled }"
          role="option"
          :aria-selected="option.value === modelValue"
          :aria-disabled="option.disabled || undefined"
          @mouseenter="highlighted = index"
          @click="choose(index)"
        >
          {{ option.label }}
        </li>
      </ul>
    </Teleport>
    <p v-if="errorText" :id="errorId" class="ui-field-error" role="alert">{{ errorText }}</p>
  </div>
</template>
