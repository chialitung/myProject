import { reactive, readonly } from 'vue';

export type ToastKind = 'info' | 'ok' | 'warn' | 'danger';

export interface ToastItem {
  id: string;
  kind: ToastKind;
  message: string;
  duration: number;
}

export const toastItems = reactive<ToastItem[]>([]);
const timers = new Map<string, ReturnType<typeof setTimeout>>();

function makeId(): string {
  return globalThis.crypto?.randomUUID?.() ?? `toast-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
}

function dismiss(id: string) {
  const index = toastItems.findIndex((item) => item.id === id);
  if (index >= 0) toastItems.splice(index, 1);
  const timer = timers.get(id);
  if (timer !== undefined) {
    clearTimeout(timer);
    timers.delete(id);
  }
}

function push(message: string, kind: ToastKind = 'info', duration = 3000): string {
  const id = makeId();
  toastItems.push({ id, kind, message, duration });
  if (duration > 0) {
    timers.set(id, setTimeout(() => dismiss(id), duration));
  }
  return id;
}

export function useToast() {
  return {
    toasts: toastItems,
    push,
    success: (message: string, duration?: number) => push(message, 'ok', duration),
    error: (message: string, duration?: number) => push(message, 'danger', duration ?? 5000),
    info: (message: string, duration?: number) => push(message, 'info', duration),
    warn: (message: string, duration?: number) => push(message, 'warn', duration ?? 4000),
    dismiss,
    clear: () => {
      for (const id of Array.from(timers.keys())) dismiss(id);
      toastItems.splice(0, toastItems.length);
    },
  };
}
