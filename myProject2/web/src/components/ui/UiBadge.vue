<script setup lang="ts">
import { computed } from 'vue';
import { useSevenState, type SevenState } from './shared';

const props = withDefaults(
  defineProps<{
    variant?: 'ok' | 'warn' | 'danger' | 'info' | 'neutral' | 'primary';
    label?: string;
    state?: SevenState;
    disabled?: boolean;
    loading?: boolean;
    error?: string | boolean;
  }>(),
  { variant: 'neutral' },
);

const { rootProps } = useSevenState(props);
const iconPath = computed(() => {
  switch (props.variant) {
    case 'ok': return 'M20 6L9 17l-5-5';
    case 'warn': return 'M12 9v4m0 4h.01M10.3 3.9L1.8 18a2 2 0 001.7 3h17a2 2 0 001.7-3L13.7 3.9a2 2 0 00-3.4 0z';
    case 'danger': return 'M12 8v4m0 4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z';
    case 'info': return 'M12 16v-4m0-4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z';
    case 'primary': return 'M12 3v18M3 12h18';
    default: return 'M8 12h8';
  }
});
</script>

<template>
  <span
    class="ui-badge"
    :class="[`ui-badge--${variant}`, rootProps.class]"
    :data-state="rootProps['data-state']"
  >
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
      <path :d="iconPath" />
    </svg>
    <span><slot>{{ label }}</slot></span>
  </span>
</template>
