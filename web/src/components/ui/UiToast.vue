<script setup lang="ts">
import { useToast } from '../../composables/useToast';
import type { ToastItem } from '../../composables/useToast';

const { toasts, dismiss, runRetry } = useToast();

function onRetry(toast: ToastItem) {
  if (toast.onRetry) {
    runRetry(toast.id);
  } else if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent('tm2:toast-retry', { detail: { id: toast.id } }));
  }
}
</script>

<template>
  <Teleport to="body">
    <div class="ui-toast-container" aria-live="polite" aria-atomic="false">
      <div
        v-for="toast in toasts"
        :key="toast.id"
        class="ui-toast"
        :class="[`ui-toast--${toast.kind}`, { 'is-error': toast.kind === 'danger' }]"
        :data-kind="toast.kind"
        :role="toast.kind === 'danger' ? 'alert' : 'status'"
      >
        <span class="ui-toast-message">{{ toast.message }}</span>
        <div class="ui-toast-actions">
          <button
            v-if="toast.kind === 'danger'"
            type="button"
            class="ui-toast-retry"
            @click="onRetry(toast)"
          >{{ toast.retryLabel || '重试' }}</button>
          <button type="button" class="ui-close-btn" aria-label="关闭通知" @click="dismiss(toast.id)">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M18 6L6 18M6 6l12 12" /></svg>
          </button>
        </div>
      </div>
    </div>
  </Teleport>
</template>
