import { computed, nextTick, onBeforeUnmount, onUnmounted, ref, watch, watchEffect, type Ref } from 'vue';

export type CloseRequestReason = 'close-button' | 'escape' | 'overlay' | 'cancel';
import './ui.css';

export type SevenState = 'default' | 'hover' | 'focus-visible' | 'active' | 'disabled' | 'loading' | 'error';

export interface SevenStateProps {
  state?: SevenState;
  loading?: boolean;
  error?: string | boolean;
  disabled?: boolean;
}

export function useSevenState(props: SevenStateProps) {
  const hovered = ref(false);
  const focused = ref(false);
  const active = ref(false);

  const isLoading = computed(() => Boolean(props.loading || props.state === 'loading'));
  const isDisabled = computed(() => Boolean(props.disabled || props.loading || props.state === 'disabled'));
  const errorText = computed(() => (typeof props.error === 'string' ? props.error : ''));
  const isError = computed(() => Boolean(props.error) || props.state === 'error');

  const currentState = computed<SevenState>(() => {
    if (props.state) return props.state;
    if (props.disabled) return 'disabled';
    if (props.loading) return 'loading';
    if (isError.value) return 'error';
    if (active.value) return 'active';
    if (focused.value) return 'focus-visible';
    if (hovered.value) return 'hover';
    return 'default';
  });

  const rootProps = computed(() => ({
    'data-state': currentState.value,
    class: [
      `is-${currentState.value}`,
      {
        'is-disabled': isDisabled.value,
        'is-loading': isLoading.value,
        'is-error': isError.value,
      },
    ],
  }));

  const interactionHandlers = {
    onMouseenter: () => {
      hovered.value = true;
    },
    onMouseleave: () => {
      hovered.value = false;
      active.value = false;
    },
    onFocus: () => {
      focused.value = true;
    },
    onBlur: () => {
      focused.value = false;
      active.value = false;
    },
    onMousedown: () => {
      if (!isDisabled.value) active.value = true;
    },
    onMouseup: () => {
      active.value = false;
    },
  };

  return {
    currentState,
    rootProps,
    interactionHandlers,
    isDisabled,
    isLoading,
    isError,
    errorText,
  };
}

export function getFocusable(container: HTMLElement | null): HTMLElement[] {
  if (!container) return [];
  const selector = [
    'a[href]',
    'button:not([disabled])',
    'input:not([disabled])',
    'textarea:not([disabled])',
    'select:not([disabled])',
    '[tabindex]:not([tabindex="-1"])',
  ].join(',');
  return Array.from(container.querySelectorAll<HTMLElement>(selector)).filter((el) => {
    if (el.hasAttribute('hidden') || el.getAttribute('aria-hidden') === 'true') return false;
    if (el.getAttribute('type') === 'hidden' || el.closest('[hidden], [inert], [aria-hidden="true"]')) return false;
    if (typeof window !== 'undefined' && typeof window.getComputedStyle === 'function') {
      for (let node: HTMLElement | null = el; node; node = node.parentElement) {
        const style = window.getComputedStyle(node);
        if (style.display === 'none' || style.visibility === 'hidden') return false;
      }
    }
    return true;
  });
}

let scrollLockCount = 0;
let savedOverflow = '';
let savedAppInert: string | null = null;
const overlayStack: symbol[] = [];

export function lockBodyScroll() {
  if (typeof document === 'undefined') return;
  if (scrollLockCount === 0) {
    savedOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    const appRoot = document.getElementById('app');
    savedAppInert = appRoot ? appRoot.getAttribute('inert') : null;
    if (appRoot && !appRoot.hasAttribute('inert')) appRoot.setAttribute('inert', '');
  }
  scrollLockCount += 1;
}

export function unlockBodyScroll() {
  if (scrollLockCount === 0) return;
  scrollLockCount -= 1;
  if (scrollLockCount === 0 && typeof document !== 'undefined') {
    document.body.style.overflow = savedOverflow;
    const appRoot = document.getElementById('app');
    if (appRoot) {
      if (savedAppInert === null) appRoot.removeAttribute('inert');
      else appRoot.setAttribute('inert', savedAppInert);
    }
    savedAppInert = null;
  }
}

function isHiddenByAttrOrStyle(el: HTMLElement): boolean {
  if (el.hasAttribute('hidden') || el.closest('[hidden]')) return true;
  if (typeof window !== 'undefined' && typeof window.getComputedStyle === 'function') {
    for (let node: HTMLElement | null = el; node; node = node.parentElement) {
      const style = window.getComputedStyle(node);
      if (style.display === 'none' || style.visibility === 'hidden') return true;
    }
  }
  return false;
}

export function hasOpenModal(doc: Document = document): boolean {
  return Array.from(doc.querySelectorAll<HTMLElement>('dialog[open], [aria-modal="true"]'))
    .some((el) => !isHiddenByAttrOrStyle(el));
}

export function hasOpenDrawerOrModal(doc: Document = document): boolean {
  if (hasOpenModal(doc)) return true;
  return Array.from(doc.querySelectorAll<HTMLElement>(
    '.ui-drawer-panel, .record-drawer, .req-v1-drawer, .board-create-drawer, #ws-current, #ws-source',
  )).some((el) => !isHiddenByAttrOrStyle(el));
}

const NON_MODAL_POPUP_SELECTOR = '.ui-floating-panel, .ui-popover-panel, .ui-select-menu, .ui-menu-list, [role="menu"]';
const DRAWER_BASE_SELECTOR = '.ui-drawer-panel, .record-drawer, .board-create-drawer, .req-v1-drawer, #workspace';
const UNDERLYING_QUERY = `dialog[open], [aria-modal="true"], ${DRAWER_BASE_SELECTOR}`;
const handledEvents = new WeakSet<Event>();

interface ManagedModalEntry {
  token: symbol;
  kind: 'dialog' | 'drawer';
  variant: string;
  closeOnOverlay: boolean;
  confirmCapability?: string;
  open: boolean;
  admitted: boolean;
  panelRef: Ref<HTMLElement | null>;
}

const managedModalEntries: ManagedModalEntry[] = [];
const managedModalVersion = ref(0);
function isEntryLive(entry: ManagedModalEntry): boolean {
  return entry.open && entry.admitted && !(entry.panelRef.value && !entry.panelRef.value.isConnected);
}

export const managedModalCount = computed(() => {
  managedModalVersion.value;
  return managedModalEntries.filter(isEntryLive).length;
});

interface UnderlyingLayer {
  kind: 'dialog' | 'drawer' | 'record-drawer' | 'native-dialog';
  variant: string;
  el: HTMLElement | null;
}

function collectUnderlyingModals(panelRef: Ref<HTMLElement | null>, selfToken: symbol): UnderlyingLayer[] {
  const layers: UnderlyingLayer[] = [];
  const seenElements = new Set<HTMLElement>();
  for (const entry of managedModalEntries) {
    if (entry.token === selfToken || !isEntryLive(entry)) continue;
    const panel = entry.panelRef.value;
    if (panel) seenElements.add(panel);
    layers.push({ kind: entry.kind, variant: entry.variant, el: panel });
  }
  for (const el of Array.from(document.querySelectorAll<HTMLElement>(UNDERLYING_QUERY))) {
    if (seenElements.has(el)) continue;
    if (panelRef.value && (el === panelRef.value || panelRef.value.contains(el))) continue;
    if (el.closest('.palette-overlay') || el.classList.contains('palette-panel')) continue;
    if (el.closest('.ui-dialog-leave-active') || el.classList.contains('drawer-panel-leave-active')) continue;
    if (el.hasAttribute('inert') || el.closest('[inert]')) continue;
    if (isHiddenByAttrOrStyle(el)) continue;
    if (layers.some((layer) => layer.el && layer.el !== el && layer.el.contains(el))) continue;
    seenElements.add(el);
    let kind: UnderlyingLayer['kind'] = 'dialog';
    if (el.tagName === 'DIALOG') kind = 'native-dialog';
    else if (el.classList.contains('record-drawer')) kind = 'record-drawer';
    else if (el.matches(DRAWER_BASE_SELECTOR)) kind = 'drawer';
    layers.push({ kind, variant: 'default', el });
  }
  return layers;
}

export function canStackManagedModal(
  candidate: { kind: 'dialog' | 'drawer'; variant?: string; confirmCapability?: string },
  underlying: UnderlyingLayer[],
): boolean {
  if (underlying.length === 0) return true;
  if (underlying.length >= 2) return false;
  const base = underlying[0];
  if (base.kind === 'native-dialog') return false;
  if (candidate.kind === 'dialog' && candidate.variant === 'alert') return true;
  if (
    candidate.kind === 'dialog' &&
    (candidate.confirmCapability === 'delete-confirm' || candidate.confirmCapability === 'conflict-merge') &&
    base.kind === 'record-drawer'
  ) {
    return true;
  }
  return false;
}

interface OverlayInstanceControl {
  panelRef: Ref<HTMLElement | null>;
  isActive: () => boolean;
  isAdmitted: () => boolean;
  handleKeydown: (event: KeyboardEvent) => void;
}

const overlayInstances = new Map<symbol, OverlayInstanceControl>();
let globalKeydownAttached = false;

function topActiveToken(onlyAdmitted: boolean): symbol | null {
  for (let i = overlayStack.length - 1; i >= 0; i -= 1) {
    const token = overlayStack[i];
    const control = overlayInstances.get(token);
    if (!control || !control.isActive()) continue;
    if (onlyAdmitted && !control.isAdmitted()) continue;
    return token;
  }
  return null;
}

function getActiveInlineOverlay(): HTMLElement | null {
  if (typeof document === 'undefined') return null;
  for (const el of Array.from(document.querySelectorAll<HTMLElement>('[data-inline-ai-overlay]'))) {
    if (!isHiddenByAttrOrStyle(el) && !el.hasAttribute('inert')) return el;
  }
  return null;
}

function trapTabWithin(container: HTMLElement, event: KeyboardEvent): void {
  const focusables = getFocusable(container);
  if (focusables.length === 0) {
    event.preventDefault();
    container.focus();
    return;
  }
  const first = focusables[0];
  const last = focusables[focusables.length - 1];
  const current = document.activeElement as HTMLElement | null;
  if (event.shiftKey && (current === first || !container.contains(current))) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && (current === last || !container.contains(current))) {
    event.preventDefault();
    first.focus();
  }
}

function isNonModalPopupOpenOutside(panel: HTMLElement | null, target: EventTarget | null): boolean {
  const targetEl = target instanceof HTMLElement ? target : null;
  if (targetEl) {
    const owner = targetEl.closest(NON_MODAL_POPUP_SELECTOR);
    if (owner && !panel?.contains(owner) && !isHiddenByAttrOrStyle(owner as HTMLElement) && !owner.closest('[inert]')) {
      return true;
    }
  }
  if (!panel) return false;
  for (const el of Array.from(document.querySelectorAll<HTMLElement>(NON_MODAL_POPUP_SELECTOR))) {
    if (panel.contains(el)) continue;
    if (el.hasAttribute('inert') || el.closest('[inert]')) continue;
    if (!isHiddenByAttrOrStyle(el)) return true;
  }
  return false;
}

function hasVisibleNativeDialogOutside(panel: HTMLElement | null): boolean {
  for (const el of Array.from(document.querySelectorAll<HTMLElement>('dialog[open]'))) {
    if (panel && (el === panel || panel.contains(el))) continue;
    if (!isHiddenByAttrOrStyle(el)) return true;
  }
  return false;
}

function onGlobalKeydownCapture(event: KeyboardEvent) {
  if (event.key !== 'Escape' && event.key !== 'Tab') return;
  if (handledEvents.has(event)) return;
  const inlineOverlay = getActiveInlineOverlay();
  if (hasVisibleNativeDialogOutside(inlineOverlay)) return;
  if (inlineOverlay) {
    if (event.key === 'Escape' && event.repeat) {
      event.preventDefault();
      event.stopImmediatePropagation();
      return;
    }
    handledEvents.add(event);
    event.stopImmediatePropagation();
    if (event.key === 'Escape') {
      event.preventDefault();
      inlineOverlay.dispatchEvent(new CustomEvent('tm2-inline-escape'));
    } else {
      trapTabWithin(inlineOverlay, event);
    }
    return;
  }
  if (event.key === 'Escape' && event.repeat && overlayStack.length > 0) {
    event.preventDefault();
    event.stopImmediatePropagation();
    return;
  }
  const token = topActiveToken(event.key === 'Tab');
  if (!token) return;
  const control = overlayInstances.get(token);
  if (!control) return;
  const panel = control.panelRef.value;
  if (isNonModalPopupOpenOutside(panel, event.target)) return;
  handledEvents.add(event);
  event.stopImmediatePropagation();
  control.handleKeydown(event);
}

function ensureGlobalKeydown() {
  if (globalKeydownAttached || typeof window === 'undefined') return;
  window.addEventListener('keydown', onGlobalKeydownCapture, true);
  globalKeydownAttached = true;
}

ensureGlobalKeydown();

function syncManagedInert() {
  const topAdmittedToken = topActiveToken(true);
  for (const entry of managedModalEntries) {
    const panel = entry.panelRef.value;
    if (!panel) continue;
    if (entry.open && entry.admitted && entry.token !== topAdmittedToken) {
      panel.setAttribute('inert', '');
    } else {
      panel.removeAttribute('inert');
    }
  }
}

export interface UseOverlayFocusOptions {
  kind: 'dialog' | 'drawer';
  variant?: string;
  closeOnOverlay?: boolean;
  confirmCapability?: string;
  onClose?: () => void;
}

export function useOverlayFocus(
  open: () => boolean,
  panelRef: Ref<HTMLElement | null>,
  onRequestClose: (reason: CloseRequestReason) => void,
  options: UseOverlayFocusOptions = { kind: 'dialog' },
) {
  const admitted = ref(false);
  const token = Symbol('overlay');
  let previousActive: HTMLElement | null = null;
  let active = false;
  let locked = false;
  let cycleAdmitted = false;
  let closePending = false;
  let closeSent = true;
  let renderedPanel: HTMLElement | null = null;
  let entry: ManagedModalEntry | null = null;

  watchEffect(() => {
    if (open() && admitted.value && panelRef.value) renderedPanel = panelRef.value;
  }, { flush: 'post' });

  function tryEmitClose() {
    if (!closePending || closeSent || open()) return;
    if ((renderedPanel && renderedPanel.isConnected) || (panelRef.value && panelRef.value.isConnected)) return;
    closePending = false;
    closeSent = true;
    renderedPanel = null;
    options.onClose?.();
  }

  function onAfterLeave() {
    tryEmitClose();
    void nextTick(tryEmitClose);
  }

  function handleKeydown(event: KeyboardEvent) {
    if (!active) return;
    if (event.key === 'Escape') {
      if (overlayStack[overlayStack.length - 1] !== token) return;
      event.preventDefault();
      onRequestClose('escape');
      return;
    }
    if (event.key !== 'Tab') return;
    if (!admitted.value || topActiveToken(true) !== token) return;
    const panel = panelRef.value;
    if (panel) trapTabWithin(panel, event);
  }

  function onKeydown(event: KeyboardEvent) {
    if (!active || handledEvents.has(event)) return;
    if (getActiveInlineOverlay()) return;
    if (event.key === 'Tab') {
      if (!admitted.value || topActiveToken(true) !== token) return;
    } else if (overlayStack[overlayStack.length - 1] !== token) {
      return;
    }
    if (hasVisibleNativeDialogOutside(panelRef.value) || isNonModalPopupOpenOutside(panelRef.value, event.target)) return;
    handledEvents.add(event);
    handleKeydown(event);
  }

  function syncEntryMeta() {
    if (!entry) return;
    entry.open = open();
    entry.admitted = admitted.value;
    entry.variant = options.variant ?? 'default';
    entry.closeOnOverlay = options.closeOnOverlay ?? true;
    entry.confirmCapability = options.confirmCapability;
    managedModalVersion.value += 1;
  }

  function activate() {
    active = true;
    closePending = false;
    closeSent = false;
    previousActive = (document.activeElement as HTMLElement | null) ?? null;
    admitted.value = canStackManagedModal(
      {
        kind: options.kind,
        variant: options.variant ?? 'default',
        confirmCapability: options.confirmCapability,
      },
      collectUnderlyingModals(panelRef, token),
    );
    cycleAdmitted = admitted.value;
    entry = {
      token,
      kind: options.kind,
      variant: options.variant ?? 'default',
      closeOnOverlay: options.closeOnOverlay ?? true,
      confirmCapability: options.confirmCapability,
      open: true,
      admitted: admitted.value,
      panelRef,
    };
    managedModalEntries.push(entry);
    overlayStack.push(token);
    overlayInstances.set(token, {
      panelRef,
      isActive: () => active,
      isAdmitted: () => admitted.value,
      handleKeydown,
    });
    ensureGlobalKeydown();
    if (admitted.value) lockBodyScroll();
    locked = admitted.value;
    syncEntryMeta();
    syncManagedInert();
    document.addEventListener('keydown', onKeydown, true);
    nextTick(() => {
      const panel = panelRef.value;
      if (!active || !admitted.value || !panel) return;
      const focusables = getFocusable(panel);
      (focusables[0] ?? panel).focus();
    });
  }

  function deactivate() {
    if (!active) return;
    active = false;
    admitted.value = false;
    if (stackTokenIndex() >= 0) overlayStack.splice(stackTokenIndex(), 1);
    overlayInstances.delete(token);
    if (entry) {
      const idx = managedModalEntries.indexOf(entry);
      if (idx >= 0) managedModalEntries.splice(idx, 1);
      entry = null;
    }
    managedModalVersion.value += 1;
    document.removeEventListener('keydown', onKeydown, true);
    if (locked) {
      unlockBodyScroll();
      locked = false;
    }
    syncManagedInert();
    const target = previousActive;
    previousActive = null;
    if (target && typeof target.focus === 'function' && target.isConnected !== false && !target.closest('[inert]')) {
      target.focus();
    }
  }

  function stackTokenIndex() {
    return overlayStack.indexOf(token);
  }

  watch(
    open,
    (value) => {
      if (value && !active) {
        activate();
      } else if (!value && active) {
        const shouldClose = cycleAdmitted;
        deactivate();
        closePending = shouldClose;
        nextTick(tryEmitClose);
      } else if (value && active) {
        syncEntryMeta();
      }
    },
    { immediate: true, flush: 'post' },
  );

  onBeforeUnmount(() => {
    deactivate();
  });

  onUnmounted(() => {
    tryEmitClose();
  });

  return { admitted, onAfterLeave };
}
