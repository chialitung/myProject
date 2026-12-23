<script setup lang="ts">
import { computed, ref } from 'vue';

export interface TabItem {
  key: string;
  label: string;
  disabled?: boolean;
}

const props = withDefaults(
  defineProps<{
    modelValue: string;
    tabs: TabItem[];
    ariaLabel?: string;
    disabled?: boolean;
    loading?: boolean;
    error?: boolean;
    state?: string;
  }>(),
  { ariaLabel: '视图切换' },
);

const emit = defineEmits<{ 'update:modelValue': [key: string]; change: [item: TabItem] }>();
const tabRefs = ref<Array<HTMLButtonElement | null>>([]);
const currentIndex = computed(() => Math.max(0, props.tabs.findIndex((t) => t.key === props.modelValue)));
const indicatorStyle = computed(() => ({
  width: `calc((100% - 4px) / ${Math.max(1, props.tabs.length)})`,
  transform: `translateX(${currentIndex.value * 100}%)`,
}));
const rootState = computed(() => props.state ?? (props.disabled ? 'disabled' : props.loading ? 'loading' : props.error ? 'error' : 'default'));

function select(index: number) {
  const tab = props.tabs[index];
  if (!tab || tab.disabled || props.disabled || props.loading) return;
  emit('update:modelValue', tab.key);
  emit('change', tab);
}

function moveFocus(index: number, focus = true) {
  if (!props.tabs.length) return;
  const count = props.tabs.length;
  let next = index;
  for (let i = 0; i < count; i += 1) {
    const candidate = (next + count) % count;
    if (!props.tabs[candidate]?.disabled) {
      select(candidate);
      if (focus) tabRefs.value[candidate]?.focus();
      return;
    }
    next += index >= currentIndex.value ? 1 : -1;
  }
}

function onKeydown(event: KeyboardEvent, index: number) {
  if (event.key === 'ArrowRight') { event.preventDefault(); moveFocus(index + 1); }
  else if (event.key === 'ArrowLeft') { event.preventDefault(); moveFocus(index - 1); }
  else if (event.key === 'Home') { event.preventDefault(); moveFocus(0); }
  else if (event.key === 'End') { event.preventDefault(); moveFocus(props.tabs.length - 1); }
}
</script>

<template>
  <div
    role="tablist"
    :aria-label="ariaLabel"
    class="ui-tabs"
    :class="[`is-${rootState}`, { 'is-disabled': disabled, 'is-loading': loading, 'is-error': error }]"
    :data-state="rootState"
  >
    <span class="ui-tabs-indicator" aria-hidden="true" :style="indicatorStyle" />
    <button
      v-for="(tab, index) in tabs"
      :key="tab.key"
      :ref="(el) => { tabRefs[index] = el as HTMLButtonElement | null }"
      type="button"
      role="tab"
      class="ui-tab"
      :class="{ 'is-active': tab.key === modelValue, 'is-disabled': tab.disabled }"
      :aria-selected="tab.key === modelValue"
      :aria-disabled="tab.disabled || disabled || undefined"
      :tabindex="tab.key === modelValue ? 0 : -1"
      :disabled="disabled || tab.disabled"
      @click="select(index)"
      @keydown="onKeydown($event, index)"
    >
      {{ tab.label }}
    </button>
  </div>
</template>
