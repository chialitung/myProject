<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue';

defineOptions({ inheritAttrs: false });

const props = withDefaults(
  defineProps<{
    text: string;
    busy?: boolean;
  }>(),
  { busy: false },
);

const visible = ref(false);
let hideTimer: ReturnType<typeof setTimeout> | null = null;

function clearHideTimer() {
  if (hideTimer !== null) {
    clearTimeout(hideTimer);
    hideTimer = null;
  }
}

watch(
  () => props.text,
  (text) => {
    clearHideTimer();
    if (!text) {
      visible.value = false;
      return;
    }
    visible.value = true;
    hideTimer = setTimeout(() => {
      hideTimer = null;
      visible.value = false;
    }, 5000);
  },
  { immediate: true },
);

onBeforeUnmount(clearHideTimer);
</script>

<template>
  <Teleport to="body">
    <Transition name="ui-sync-status" appear>
      <div
        v-if="visible"
        v-bind="$attrs"
        class="ui-sync-status"
        role="status"
        aria-live="polite"
        aria-atomic="true"
      >
        <svg
          v-if="busy"
          class="ui-sync-status-icon ui-sync-status-spinner"
          width="16"
          height="16"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          stroke-width="2"
          stroke-linecap="round"
          aria-hidden="true"
        >
          <path d="M12 3a9 9 0 1 0 9 9" />
        </svg>
        <svg
          v-else
          class="ui-sync-status-icon ui-sync-status-check"
          width="16"
          height="16"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          stroke-width="2"
          stroke-linecap="round"
          stroke-linejoin="round"
          aria-hidden="true"
        >
          <path d="M20 6 9 17l-5-5" />
        </svg>
        <span class="ui-sync-status-text">{{ text }}</span>
      </div>
    </Transition>
  </Teleport>
</template>
