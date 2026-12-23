<script setup lang="ts">
import { computed, useId } from 'vue';
import { useSevenState, type SevenState } from './shared';

const props = withDefaults(
  defineProps<{
    modelValue?: string;
    rows?: number;
    placeholder?: string;
    label?: string;
    name?: string;
    id?: string;
    disabled?: boolean;
    readonly?: boolean;
    loading?: boolean;
    error?: string | boolean;
    state?: SevenState;
  }>(),
  { modelValue: '', rows: 3 },
);

const emit = defineEmits<{
  'update:modelValue': [value: string];
  blur: [event: FocusEvent];
  focus: [event: FocusEvent];
}>();

const autoId = useId();
const inputId = computed(() => props.id ?? `ui-textarea-${autoId}`);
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
    <textarea
      :id="inputId"
      class="ui-textarea"
      :rows="rows"
      :name="name"
      :value="modelValue"
      :placeholder="placeholder"
      :disabled="isDisabled"
      :readonly="readonly"
      :aria-invalid="isError || undefined"
      :aria-busy="isLoading || undefined"
      :aria-describedby="errorText ? errorId : undefined"
      :data-state="rootProps['data-state']"
      @input="emit('update:modelValue', ($event.target as HTMLTextAreaElement).value)"
      @blur="emit('blur', $event)"
      @focus="emit('focus', $event)"
    />
    <p v-if="errorText" :id="errorId" class="ui-field-error" role="alert">{{ errorText }}</p>
  </div>
</template>
