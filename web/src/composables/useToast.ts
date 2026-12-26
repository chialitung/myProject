import { reactive } from 'vue';

export type ToastKind = 'info' | 'ok' | 'warn' | 'danger';

export interface ToastItem {
  id: string;
  kind: ToastKind;
  message: string;
  duration: number;
  retryLabel?: string;
  onRetry?: () => void;
}

export const toastItems = reactive<ToastItem[]>([]);
const timers = new Map<string, ReturnType<typeof setTimeout>>();

const DEFAULT_DURATIONS: Record<ToastKind, number> = {
  info: 3000,
  ok: 3000,
  warn: 4000,
  danger: 0,
};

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

function push(
  message: string,
  kind: ToastKind = 'info',
  duration?: number,
  onRetry?: () => void,
  retryLabel = '重试',
): string {
  const id = makeId();
  const ms = duration ?? DEFAULT_DURATIONS[kind];
  toastItems.push({ id, kind, message, duration: ms, onRetry, retryLabel: kind === 'danger' ? retryLabel : undefined });
  if (ms > 0) {
    timers.set(id, setTimeout(() => dismiss(id), ms));
  }
  return id;
}

function runRetry(id: string) {
  const item = toastItems.find((t) => t.id === id);
  if (!item) return;
  if (item.onRetry) {
    item.onRetry();
    dismiss(id);
  }
}

export function useToast() {
  return {
    toasts: toastItems,
    push,
    runRetry,
    success: (message: string, duration?: number) => push(message, 'ok', duration),
    error: (message: string, duration?: number, onRetry?: () => void) => push(message, 'danger', duration ?? 0, onRetry),
    info: (message: string, duration?: number) => push(message, 'info', duration),
    warn: (message: string, duration?: number) => push(message, 'warn', duration ?? 4000),
    dismiss,
    clear: () => {
      for (const id of Array.from(timers.keys())) dismiss(id);
      toastItems.splice(0, toastItems.length);
    },
  };
}
