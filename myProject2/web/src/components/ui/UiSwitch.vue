<script setup lang="ts">
import { useSevenState, type SevenState } from './shared';

const props = withDefaults(
  defineProps<{
    modelValue: boolean;
    label?: string;
    disabled?: boolean;
    loading?: boolean;
    error?: string | boolean;
    state?: SevenState;
    id?: string;
  }>(),
  { modelValue: false },
);

const emit = defineEmits<{ 'update:modelValue': [value: boolean]; change: [value: boolean] }>();
const { rootProps, interactionHandlers, isDisabled, isLoading } = useSevenState(props);

function toggle() {
  if (isDisabled.value || isLoading.value) return;
  emit('update:modelValue', !props.modelValue);
  emit('change', !props.modelValue);
}
</script>

<template>
  <button
    :id="id"
    type="button"
    class="ui-switch"
    :class="rootProps.class"
    :data-state="rootProps['data-state']"
    role="switch"
    :aria-checked="modelValue"
    :disabled="isDisabled"
    :aria-busy="isLoading || undefined"
    v-bind="interactionHandlers"
    @click="toggle"
  >
    <span class="ui-switch-track" aria-hidden="true"><span class="ui-switch-thumb" /></span>
    <span v-if="label" class="ui-switch-label">{{ label }}</span>
  </button>
</template>
