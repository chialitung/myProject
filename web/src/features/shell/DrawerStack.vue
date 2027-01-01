<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { commandPaletteOpen } from '../../composables/useHotkeys';
import RecordDrawerShell from '../records/RecordDrawerShell.vue';
import { getFocusable, lockBodyScroll, unlockBodyScroll } from '../../components/ui/shared';
import { buildDrawerQuery } from '../../components/layout/drawerStackUtils';
import { useDrawerStack } from '../../components/layout/useDrawerStack';

const route = useRoute();
const router = useRouter();
const { refs, push, closeTop: closeStackTop } = useDrawerStack();
const emit = defineEmits<{
  close: [payload: { closedEndpoints: string[]; remaining: number }];
}>();
type ShellHandle = { requestClose: () => void; panelRef?: HTMLElement | null };
const shellHandles: Array<ShellHandle | null> = [];

function setShellRef(el: unknown, index: number) {
  shellHandles[index] = (el as ShellHandle | null) ?? null;
}

function closeTop() {
  return closeStackTop();
}

function closeAt(index: number) {
  if (index < 0 || index >= refs.value.length) return;
  const nextRefs = refs.value.slice(0, index);
  shellHandles.length = nextRefs.length;
  return router.replace({ path: route.path, query: buildDrawerQuery(route.query, nextRefs) });
}

function requestTopClose() {
  const topIndex = refs.value.length - 1;
  const handle = topIndex >= 0 ? shellHandles[topIndex] : null;
  if (handle?.requestClose) handle.requestClose();
  else return closeTop();
}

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
  if (!fallback) return;
  if (!fallback.matches('a, button, input, select, textarea') && fallback.tabIndex < 0 && !fallback.hasAttribute('tabindex')) {
    fallback.setAttribute('tabindex', '-1');
  }
  fallback.focus();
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

watch(refs, (next, prev) => {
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

  shellHandles.length = nextLength;
  if (nextLength > 0) lockBody();
  else unlockBody();

  if (nextLength === prevLength && nextTop === prevTop) return;
  const removedEndpoints: string[] = [];
  if (nextLength < prevLength) {
    const remainingPool = [...next];
    for (const item of (prev ?? [])) {
      const idx = remainingPool.indexOf(item);
      if (idx >= 0) remainingPool.splice(idx, 1);
      else removedEndpoints.push(item);
    }
  }
  void nextTick(() => {
    if (nextLength < prevLength) {
      restoreFocusAfterClose(nextLength);
      if (removedEndpoints.length) emit('close', { closedEndpoints: removedEndpoints, remaining: nextLength });
    } else {
      topPanel()?.focus();
    }
  });
}, { deep: true });

function isVisibleOverlay(el: HTMLElement): boolean {
  if (el.hasAttribute('hidden') || el.closest('[hidden]')) return false;
  for (let node: HTMLElement | null = el; node; node = node.parentElement) {
    const style = window.getComputedStyle(node);
    if (style.display === 'none' || style.visibility === 'hidden') return false;
  }
  return true;
}

function hasOverlayAbove(panel: HTMLElement): boolean {
  const selectors = [
    'dialog[open]',
    '.ui-overlay',
    '.ui-dialog-panel',
    '.ui-drawer-root',
    '.module-select-menu',
    '.ui-select-menu',
    '[role="alertdialog"]',
  ];
  for (const sel of selectors) {
    for (const el of Array.from(document.querySelectorAll<HTMLElement>(sel))) {
      if (panel.contains(el)) continue;
      if (isVisibleOverlay(el)) return true;
    }
  }
  return false;
}

function onKeydown(event: KeyboardEvent) {
  if (commandPaletteOpen.value || !refs.value.length) return;
  const activePanel = topPanel();
  if (!activePanel || hasOverlayAbove(activePanel)) return;
  if (event.key === 'Tab' && event.defaultPrevented) return;
  if (event.key === 'Escape') {
    event.preventDefault();
    event.stopPropagation();
    event.stopImmediatePropagation();
    void requestTopClose();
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
  document.addEventListener('keydown', onKeydown);
  if (refs.value.length) {
    lockBody();
    void nextTick(() => topPanel()?.focus());
  }
});

onBeforeUnmount(() => {
  clearPendingCardTimer();
  document.removeEventListener('focus', onFocusinCapture, true);
  document.removeEventListener('keydown', onKeydown);
  unlockBody();
});

defineExpose({ push, closeTop, refs });
</script>

<template>
  <Teleport to="body">
    <div v-if="refs.length" class="drawer-stack-root" data-testid="drawer-stack">
      <div class="drawer-stack-backdrop" aria-hidden="true" @click="requestTopClose" />
      <RecordDrawerShell
        v-for="(itemRef, index) in refs"
        :key="`${itemRef}-${index}`"
        :ref="(el) => setShellRef(el, index)"
        :endpoint="itemRef"
        :depth="index"
        :stacked-under="index < refs.length - 1"
        @request-close="closeAt(index)"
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
