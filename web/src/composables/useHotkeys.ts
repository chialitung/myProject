import { onBeforeUnmount, ref } from 'vue';

export type HotkeyCombo = 'mod+k' | 'mod+s';
type HotkeyHandler = (event: KeyboardEvent) => void;

const registries: Record<HotkeyCombo, Set<HotkeyHandler>> = {
  'mod+k': new Set(),
  'mod+s': new Set(),
};

let attachedTarget: Window | null = null;

export function isEditableElement(target: EventTarget | null): boolean {
  if (!target || typeof (target as HTMLElement).closest !== 'function') return false;
  const el = target as HTMLElement;
  const tag = el.tagName?.toUpperCase();
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return true;
  if (el.isContentEditable) return true;
  return Boolean(el.closest('input, textarea, select, [contenteditable="true"], [contenteditable=""]'));
}

export function isModKey(event: Pick<KeyboardEvent, 'ctrlKey' | 'metaKey'>): boolean {
  return Boolean(event.ctrlKey || event.metaKey);
}

export function shouldIgnoreSingleKey(event: KeyboardEvent): boolean {
  if (isModKey(event) || event.altKey) return false;
  return event.key.length === 1 && isEditableElement(event.target);
}

function handleKeydown(event: KeyboardEvent) {
  if (shouldIgnoreSingleKey(event)) return;
  const key = event.key.toLowerCase();
  const combo: HotkeyCombo | null = isModKey(event) && !event.altKey && !event.shiftKey && key === 'k'
    ? 'mod+k'
    : isModKey(event) && !event.altKey && !event.shiftKey && key === 's'
      ? 'mod+s'
      : null;
  if (!combo) return;
  event.preventDefault();
  for (const handler of Array.from(registries[combo])) handler(event);
}

function ensureListener() {
  if (attachedTarget || typeof window === 'undefined') return;
  window.addEventListener('keydown', handleKeydown);
  attachedTarget = window;
}

function releaseListenerIfIdle() {
  if (!attachedTarget) return;
  if (registries['mod+k'].size === 0 && registries['mod+s'].size === 0) {
    attachedTarget.removeEventListener('keydown', handleKeydown);
    attachedTarget = null;
  }
}

export function registerHotkey(combo: HotkeyCombo, handler: HotkeyHandler): () => void {
  ensureListener();
  registries[combo].add(handler);
  return () => {
    registries[combo].delete(handler);
    releaseListenerIfIdle();
  };
}

export function useHotkeys(handlers: { onOpenPalette?: HotkeyHandler; onSave?: HotkeyHandler } = {}) {
  const disposers: Array<() => void> = [];
  if (handlers.onOpenPalette) disposers.push(registerHotkey('mod+k', handlers.onOpenPalette));
  if (handlers.onSave) disposers.push(registerHotkey('mod+s', handlers.onSave));
  const dispose = () => {
    while (disposers.length) disposers.pop()?.();
  };
  onBeforeUnmount(dispose);
  return { dispose };
}

export const commandPaletteOpen = ref(false);
