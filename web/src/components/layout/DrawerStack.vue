<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { commandPaletteOpen } from '../../composables/useHotkeys';
import RecordDrawerShell from '../record/RecordDrawerShell.vue';
import { getFocusable, lockBodyScroll, unlockBodyScroll } from '../ui/shared';
import { useDrawerStack } from './useDrawerStack';

const { refs, push, closeTop } = useDrawerStack();

let previousLength = refs.value.length;
let previousTop = refs.value[refs.value.length - 1] ?? '';
interface TriggerRecord {
  el: HTMLElement | null;
  cardKey: string | null;
}
const triggers: TriggerRecord[] = [];
let lastOutsideFocus: HTMLElement | null = null;
let stackLocked = false;

function onFocusinCapture(event: FocusEvent) {
  const target = event.target as HTMLElement | null;
  if (target && !target.closest('.drawer-stack-root')) lastOutsideFocus = target;
}

function lockBody() {
  if (stackLocked) return;
  lockBodyScroll();
  stackLocked = true;
}

function unlockBody() {
  if (!stackLocked) return;
  unlockBodyScroll();
  stackLocked = false;
}

function topPanel(): HTMLElement | null {
  const topIndex = refs.value.length - 1;
  if (topIndex < 0) return null;
  return document.querySelector<HTMLElement>(`.record-drawer[data-depth="${topIndex}"]`);
}

function isFocusableTrigger(el: HTMLElement | null): el is HTMLElement {
  return Boolean(el && el !== document.body && el !== document.documentElement && el.isConnected && el.getAttribute('inert') !== 'true' && !el.closest('[inert]'));
}

function findCardElement(key: string): HTMLElement | null {
  for (const el of Array.from(document.querySelectorAll<HTMLElement>('[data-card-key]'))) {
    if (el.dataset.cardKey === key && !el.closest('[inert]')) return el;
  }
  return null;
}

let pendingCardTimer: ReturnType<typeof setInterval> | null = null;

function clearPendingCardTimer() {
  if (pendingCardTimer) {
    clearInterval(pendingCardTimer);
    pendingCardTimer = null;
  }
}

function focusCardByKey(key: string): boolean {
  const cardEl = findCardElement(key);
  if (!cardEl) return false;
  (cardEl.querySelector<HTMLElement>('.card-open') ?? cardEl).focus();
  return true;
}

function applyFallbackFocus() {
  const fallback = document.querySelector<HTMLElement>('[data-palette-trigger]')
    ?? document.querySelector<HTMLElement>('[data-testid="kanban-new-btn"]')
    ?? document.querySelector<HTMLElement>('.app-main')
    ?? document.querySelector<HTMLElement>('main');
  fallback?.focus();
}

function restoreFocusAfterClose(newLength: number) {
  const record = triggers[newLength];
  clearPendingCardTimer();
  triggers.length = newLength;
  const candidate = record?.el ?? null;
  if (isFocusableTrigger(candidate)) {
    candidate.focus();
    return;
  }
  if (newLength > 0) {
    topPanel()?.focus();
    return;
  }
  const cardKey = record?.cardKey ?? null;
  if (cardKey) {
    if (focusCardByKey(cardKey)) return;
    let attempts = 0;
    pendingCardTimer = setInterval(() => {
      attempts += 1;
      if (refs.value.length > 0 || focusCardByKey(cardKey)) {
        clearPendingCardTimer();
        return;
      }
      if (attempts >= 8) {
        clearPendingCardTimer();
        applyFallbackFocus();
      }
    }, 20);
    return;
  }
  applyFallbackFocus();
}

watch(refs, (next) => {
  const prevLength = previousLength;
  const prevTop = previousTop;
  const nextLength = next.length;
  const nextTop = next[nextLength - 1] ?? '';
  if (nextLength > prevLength) {
    for (let i = prevLength; i < nextLength; i += 1) {
      const current = document.activeElement as HTMLElement | null;
      const active = current && current !== document.body && !current.closest('.drawer-stack-root')
        ? current
        : lastOutsideFocus;
      triggers[i] = {
        el: active,
        cardKey: active?.closest<HTMLElement>('[data-card-key]')?.dataset.cardKey ?? null,
      };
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
  document.addEventListener('focus', onFocusinCapture, true);
  window.addEventListener('keydown', onKeydown, true);
  if (refs.value.length) {
    lockBody();
    void nextTick(() => topPanel()?.focus());
  }
});

onBeforeUnmount(() => {
  clearPendingCardTimer();
  document.removeEventListener('focus', onFocusinCapture, true);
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
