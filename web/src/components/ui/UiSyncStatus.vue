<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue';

export type SyncStatusKind = 'busy' | 'success' | 'error';

defineOptions({ inheritAttrs: false });

const props = withDefaults(
  defineProps<{
    text: string;
    status?: SyncStatusKind;
    busy?: boolean;
  }>(),
  { status: undefined, busy: false },
);

const emit = defineEmits<{ retry: []; close: [] }>();

const visible = ref(false);
const dismissed = ref(false);
let hideTimer: ReturnType<typeof setTimeout> | null = null;

const resolvedStatus = computed<SyncStatusKind>(
  () => props.status ?? (props.busy ? 'busy' : 'success'),
);

function clearHideTimer() {
  if (hideTimer !== null) {
    clearTimeout(hideTimer);
    hideTimer = null;
  }
}

watch(
  () => [props.text, resolvedStatus.value] as const,
  ([text, status]) => {
    clearHideTimer();
    dismissed.value = false;
    if (!text) {
      visible.value = false;
      return;
    }
    visible.value = true;
    if (status === 'success') {
      hideTimer = setTimeout(() => {
        hideTimer = null;
        visible.value = false;
      }, 4000);
    }
  },
  { immediate: true },
);

function onClose() {
  dismissed.value = true;
  emit('close');
}

onBeforeUnmount(clearHideTimer);
</script>

<template>
  <Teleport to="body">
    <Transition name="ui-sync-status" appear>
      <div
        v-if="visible && !dismissed && text"
        v-bind="$attrs"
        class="ui-sync-status"
        :class="`is-${resolvedStatus}`"
        :data-status="resolvedStatus"
        :role="resolvedStatus === 'error' ? 'alert' : 'status'"
        :aria-live="resolvedStatus === 'error' ? 'assertive' : 'polite'"
        aria-atomic="true"
      >
        <svg
          v-if="resolvedStatus === 'busy'"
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
          v-else-if="resolvedStatus === 'success'"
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
        <svg
          v-else
          class="ui-sync-status-icon ui-sync-status-error"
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
          <circle cx="12" cy="12" r="9" />
          <path d="M12 8v4M12 16h.01" />
        </svg>
        <span class="ui-sync-status-text">{{ text }}</span>
        <button
          v-if="resolvedStatus === 'error'"
          type="button"
          class="ui-sync-status-retry"
          @click="emit('retry')"
        >重试</button>
        <button
          v-if="resolvedStatus === 'error'"
          type="button"
          class="ui-sync-status-close"
          aria-label="关闭状态提示"
          @click="onClose"
        >
          <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M18 6L6 18M6 6l12 12" /></svg>
        </button>
      </div>
    </Transition>
  </Teleport>
</template>
