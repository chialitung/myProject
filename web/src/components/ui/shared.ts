import { computed, nextTick, onBeforeUnmount, ref, watch, type Ref } from 'vue';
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

export function useOverlayFocus(
  open: () => boolean,
  panelRef: Ref<HTMLElement | null>,
  onRequestClose: () => void,
) {
  let previousActive: HTMLElement | null = null;
  let active = false;
  let stackToken: symbol | null = null;

  function onKeydown(event: KeyboardEvent) {
    if (!active || !panelRef.value) return;
    if (overlayStack[overlayStack.length - 1] !== stackToken) return;
    if (event.key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      onRequestClose();
      return;
    }
    if (event.key !== 'Tab') return;
    const focusables = getFocusable(panelRef.value);
    if (focusables.length === 0) {
      event.preventDefault();
      panelRef.value.focus();
      return;
    }
    const first = focusables[0];
    const last = focusables[focusables.length - 1];
    const current = document.activeElement as HTMLElement | null;
    if (event.shiftKey && (current === first || !panelRef.value.contains(current))) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && (current === last || !panelRef.value.contains(current))) {
      event.preventDefault();
      first.focus();
    }
  }

  function deactivate() {
    if (!active) return;
    active = false;
    if (stackToken) {
      const index = overlayStack.indexOf(stackToken);
      if (index >= 0) overlayStack.splice(index, 1);
      stackToken = null;
    }
    document.removeEventListener('keydown', onKeydown, true);
    unlockBodyScroll();
    const target = previousActive;
    previousActive = null;
    if (target && typeof target.focus === 'function' && target.isConnected !== false) {
      target.focus();
    }
  }

  watch(
    open,
    (value) => {
      if (value && !active) {
        active = true;
        stackToken = Symbol('overlay');
        overlayStack.push(stackToken);
        previousActive = (document.activeElement as HTMLElement | null) ?? null;
        lockBodyScroll();
        document.addEventListener('keydown', onKeydown, true);
        nextTick(() => {
          const panel = panelRef.value;
          if (!panel) return;
          const focusables = getFocusable(panel);
          (focusables[0] ?? panel).focus();
        });
      } else if (!value) {
        deactivate();
      }
    },
    { immediate: true, flush: 'post' },
  );

  onBeforeUnmount(deactivate);
}
