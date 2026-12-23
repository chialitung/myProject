<script setup lang="ts">
import { useSevenState, type SevenState } from './shared';

const props = withDefaults(
  defineProps<{
    title: string;
    actionLabel?: string;
    compact?: boolean;
    state?: SevenState;
    loading?: boolean;
    error?: string | boolean;
    disabled?: boolean;
  }>(),
  { compact: false },
);

const emit = defineEmits<{ action: [] }>();
const { rootProps, isDisabled, isLoading } = useSevenState(props);
</script>

<template>
  <div class="ui-empty" :class="[compact ? 'ui-empty--compact' : '', rootProps.class]" :data-state="rootProps['data-state']">
    <p class="ui-empty-title">{{ title }}</p>
    <slot name="actions">
      <slot />
      <button
        v-if="actionLabel"
        type="button"
        class="ui-btn ui-btn--primary"
        :disabled="isDisabled"
        :aria-busy="isLoading || undefined"
        @click="emit('action')"
      >
        {{ actionLabel }}
      </button>
    </slot>
  </div>
</template>
