<script setup lang="ts">
import { computed, useId } from 'vue';
import { useSevenState, type SevenState } from './shared';

const props = withDefaults(
  defineProps<{
    modelValue?: string;
    type?: string;
    placeholder?: string;
    label?: string;
    name?: string;
    id?: string;
    autocomplete?: string;
    disabled?: boolean;
    readonly?: boolean;
    loading?: boolean;
    error?: string | boolean;
    state?: SevenState;
  }>(),
  { modelValue: '', type: 'text' },
);

const emit = defineEmits<{
  'update:modelValue': [value: string];
  input: [event: Event];
  blur: [event: FocusEvent];
  focus: [event: FocusEvent];
  enter: [];
}>();

const autoId = useId();
const inputId = computed(() => props.id ?? `ui-input-${autoId}`);
const errorId = computed(() => `${inputId.value}-error`);
const { rootProps, interactionHandlers, isDisabled, isLoading, isError, errorText } = useSevenState(props);
</script>

<template>
  <div
    class="ui-field"
    :class="rootProps.class"
    :data-state="rootProps['data-state']"
    v-bind="interactionHandlers"
  >
    <label v-if="label" :for="inputId" class="ui-field-label">{{ label }}</label>
    <div class="ui-field-loading">
      <input
        :id="inputId"
        class="ui-input"
        :type="type"
        :name="name"
        :value="modelValue"
        :placeholder="placeholder"
        :disabled="isDisabled"
        :readonly="readonly"
        :autocomplete="autocomplete"
        :aria-invalid="isError || undefined"
        :aria-busy="isLoading || undefined"
        :aria-describedby="errorText ? errorId : undefined"
        :data-state="rootProps['data-state']"
        @input="emit('update:modelValue', ($event.target as HTMLInputElement).value); emit('input', $event)"
        @blur="emit('blur', $event)"
        @focus="emit('focus', $event)"
        @keyup.enter="emit('enter')"
      />
      <span v-if="isLoading" class="ui-btn-spinner" aria-hidden="true" />
    </div>
    <p v-if="errorText" :id="errorId" class="ui-field-error" role="alert">{{ errorText }}</p>
  </div>
</template>
