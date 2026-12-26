import { afterEach, describe, expect, it, vi } from 'vitest';
import { toastItems, useToast } from '../useToast';

describe('useToast default durations and retry callback metadata', () => {
  afterEach(() => {
    vi.useRealTimers();
    useToast().clear();
  });

  it('info/ok default 3000ms, warn 4000ms, danger 0ms and retryLabel only with callback', () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    const toast = useToast();
    toast.info('i');
    toast.success('ok');
    toast.warn('w');
    toast.error('无回调错误');
    expect(toastItems.map((t) => t.duration)).toEqual([3000, 3000, 4000, 0]);
    expect(toastItems[3].retryLabel).toBeUndefined();
    expect(toastItems[3].onRetry).toBeUndefined();

    let calls = 0;
    toast.error('可重试错误', undefined, () => { calls += 1; });
    const last = toastItems[toastItems.length - 1];
    expect(last.duration).toBe(0);
    expect(last.retryLabel).toBe('重试');
    toast.runRetry(last.id);
    expect(calls).toBe(1);
    expect(toastItems.some((t) => t.id === last.id)).toBe(false);

    vi.advanceTimersByTime(3999);
    expect(toastItems).toHaveLength(2);
    vi.advanceTimersByTime(1);
    expect(toastItems).toHaveLength(1);
    expect(toastItems[0].message).toBe('无回调错误');
    vi.advanceTimersByTime(60000);
    expect(toastItems).toHaveLength(1);
  });
});
