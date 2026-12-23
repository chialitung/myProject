<script setup lang="ts">
import { computed, ref } from 'vue';
import { useSevenState, type SevenState } from './shared';

const props = withDefaults(
  defineProps<{
    variant?: 'primary' | 'secondary' | 'ghost' | 'danger';
    size?: 'sm' | 'md';
    type?: 'button' | 'submit' | 'reset';
    disabled?: boolean;
    loading?: boolean;
    error?: string | boolean;
    state?: SevenState;
    ariaLabel?: string;
  }>(),
  { variant: 'primary', size: 'md', type: 'button' },
);

const emit = defineEmits<{ click: [event: MouseEvent] }>();
const buttonRef = ref<HTMLButtonElement | null>(null);
defineExpose({ focus: () => buttonRef.value?.focus(), el: buttonRef });
const { rootProps, interactionHandlers, isDisabled, isLoading } = useSevenState(props);
const classes = computed(() => [
  'ui-btn',
  `ui-btn--${props.variant}`,
  props.size === 'sm' ? 'ui-btn--sm' : '',
  rootProps.value.class,
]);

function onClick(event: MouseEvent) {
  if (isDisabled.value || isLoading.value) {
    event.preventDefault();
    event.stopPropagation();
    return;
  }
  emit('click', event);
}
</script>

<template>
  <button
    ref="buttonRef"
    :type="type"
    :class="classes"
    :data-state="rootProps['data-state']"
    :disabled="isDisabled"
    :aria-busy="isLoading || undefined"
    :aria-label="ariaLabel"
    v-bind="interactionHandlers"
    @click="onClick"
  >
    <span v-if="isLoading" class="ui-btn-spinner" aria-hidden="true" />
    <slot v-else />
  </button>
</template>
