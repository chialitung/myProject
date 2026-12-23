<script setup lang="ts">
import { useSevenState, type SevenState } from './shared';

const props = withDefaults(
  defineProps<{
    label?: string;
    closable?: boolean;
    selected?: boolean;
    disabled?: boolean;
    loading?: boolean;
    error?: string | boolean;
    state?: SevenState;
  }>(),
  { closable: false, selected: false },
);

const emit = defineEmits<{ close: []; click: [event: MouseEvent] }>();
const { rootProps, interactionHandlers, isDisabled, isLoading } = useSevenState(props);

function onClick(event: MouseEvent) {
  if (isDisabled.value || isLoading.value) return;
  emit('click', event);
}
</script>

<template>
  <span
    class="ui-tag"
    :class="[selected ? 'is-selected' : '', rootProps.class]"
    :data-state="rootProps['data-state']"
    v-bind="interactionHandlers"
  >
    <span @click="onClick"><slot>{{ label }}</slot></span>
    <button
      v-if="closable"
      type="button"
      class="ui-tag-close"
      aria-label="移除标签"
      :disabled="isDisabled"
      @click.stop="onClick($event); emit('close')"
    >
      <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" aria-hidden="true">
        <path d="M18 6L6 18M6 6l12 12" />
      </svg>
    </button>
  </span>
</template>
