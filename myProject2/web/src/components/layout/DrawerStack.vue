<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { commandPaletteOpen } from '../../composables/useHotkeys';
import RecordDrawerShell from '../record/RecordDrawerShell.vue';
import { getFocusable } from '../ui/shared';
import { useDrawerStack } from './useDrawerStack';

const { refs, push, closeTop } = useDrawerStack();

let previousLength = refs.value.length;
let previousTop = refs.value[refs.value.length - 1] ?? '';
const triggers: Array<HTMLElement | null> = [];
let savedBodyOverflow = '';
let bodyLocked = false;

function lockBody() {
  if (bodyLocked || typeof document === 'undefined') return;
  savedBodyOverflow = document.body.style.overflow;
  document.body.style.overflow = 'hidden';
  bodyLocked = true;
}

function unlockBody() {
  if (!bodyLocked || typeof document === 'undefined') return;
  document.body.style.overflow = savedBodyOverflow;
  bodyLocked = false;
}

function topPanel(): HTMLElement | null {
  const topIndex = refs.value.length - 1;
  if (topIndex < 0) return null;
  return document.querySelector<HTMLElement>(`.record-drawer[data-depth="${topIndex}"]`);
}

function restoreFocusAfterClose(newLength: number) {
  const candidate = triggers[newLength];
  triggers.length = newLength;
  if (candidate && candidate !== document.body && candidate !== document.documentElement && candidate.isConnected && candidate.getAttribute('inert') !== 'true' && !candidate.closest('[inert]')) {
    candidate.focus();
    return;
  }
  if (newLength > 0) {
    topPanel()?.focus();
    return;
  }
  const paletteButton = document.querySelector<HTMLElement>('[data-palette-trigger]');
  (paletteButton ?? document.querySelector<HTMLElement>('.app-main'))?.focus();
}

watch(refs, (next) => {
  const prevLength = previousLength;
  const prevTop = previousTop;
  const nextLength = next.length;
  const nextTop = next[nextLength - 1] ?? '';
  if (nextLength > prevLength) {
    for (let i = prevLength; i < nextLength; i += 1) {
      triggers[i] = (document.activeElement as HTMLElement | null) ?? null;
    }
  }
  previousLength = nextLength;
  previousTop = nextTop;

  if (nextLength > 0) lockBody();
  else unlockBody();

  if (nextLength === prevLength && nextTop === prevTop) return;
  void nextTick(() => {
    if (nextLength < prevLength) restoreFocusAfterClose(nextLength);
    else topPanel()?.focus();
  });
}, { deep: true });

function onKeydown(event: KeyboardEvent) {
  if (commandPaletteOpen.value || !refs.value.length) return;
  if (event.key === 'Escape') {
    event.preventDefault();
    event.stopPropagation();
    void closeTop();
    return;
  }
  if (event.key !== 'Tab') return;
  const panel = topPanel();
  if (!panel) return;
  const focusables = getFocusable(panel);
  if (!focusables.length) {
    event.preventDefault();
    panel.focus();
    return;
  }
  const first = focusables[0];
  const last = focusables[focusables.length - 1];
  const current = document.activeElement as HTMLElement | null;
  if (event.shiftKey && (current === first || !panel.contains(current))) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && (current === last || !panel.contains(current))) {
    event.preventDefault();
    first.focus();
  }
}

onMounted(() => {
  window.addEventListener('keydown', onKeydown, true);
  if (refs.value.length) {
    lockBody();
    void nextTick(() => topPanel()?.focus());
  }
});

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeydown, true);
  unlockBody();
});

defineExpose({ push, closeTop, refs });
</script>

<template>
  <Teleport to="body">
    <div v-if="refs.length" class="drawer-stack-root" data-testid="drawer-stack">
      <div class="drawer-stack-backdrop" aria-hidden="true" @click="closeTop" />
      <RecordDrawerShell
        v-for="(itemRef, index) in refs"
        :key="`${itemRef}-${index}`"
        :endpoint="itemRef"
        :depth="index"
        :stacked-under="index < refs.length - 1"
        @close="closeTop"
        @open-ref="push"
      />
    </div>
  </Teleport>
</template>

<style scoped>
.drawer-stack-backdrop {
  position: fixed;
  inset: 0;
  z-index: 1100;
  background-color: var(--overlay-backdrop);
  transition: opacity 160ms var(--ease-standard);
}
</style>
