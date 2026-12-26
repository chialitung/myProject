import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flip, manualReducedMotion, prefersReducedMotion } from '../useMotion';

describe('useMotion FLIP', () => {
  beforeEach(() => {
    prefersReducedMotion.value = false;
    manualReducedMotion.value = false;
  });

  it('skips animation when reduced motion is enabled', () => {
    prefersReducedMotion.value = true;
    const el = document.createElement('div');
    el.animate = vi.fn();
    const result = flip(el, { left: 0, top: 0 });
    expect(result).toBeUndefined();
    expect(el.animate).not.toHaveBeenCalled();
  });

  it('skips animation when manual reduced motion is enabled even if system is false', () => {
    manualReducedMotion.value = true;
    const el = document.createElement('div');
    el.getBoundingClientRect = () => ({ left: 50, top: 30, width: 100, height: 40, right: 150, bottom: 70, x: 50, y: 30, toJSON() {} });
    el.animate = vi.fn();
    expect(flip(el, { left: 20, top: 10 })).toBeUndefined();
    expect(el.animate).not.toHaveBeenCalled();
  });

  it('runs WAAPI transform animation when element moved and motion allowed', () => {
    const el = document.createElement('div');
    el.getBoundingClientRect = () => ({ left: 50, top: 30, width: 100, height: 40, right: 150, bottom: 70, x: 50, y: 30, toJSON() {} });
    const animateMock = vi.fn<(...args: Parameters<Element['animate']>) => Animation>(() => ({}) as Animation);
    el.animate = animateMock;
    flip(el, { left: 20, top: 10 });
    expect(animateMock).toHaveBeenCalledTimes(1);
    expect(animateMock.mock.calls[0]?.[0]).toEqual([
      { transform: 'translate(-30px, -20px)' },
      { transform: 'translate(0, 0)' },
    ]);
    expect(animateMock.mock.calls[0]?.[1]).toMatchObject({ duration: 180 });
  });

  it('skips animation when position did not change', () => {
    const el = document.createElement('div');
    el.getBoundingClientRect = () => ({ left: 10, top: 10, width: 100, height: 40, right: 110, bottom: 50, x: 10, y: 10, toJSON() {} });
    el.animate = vi.fn();
    flip(el, { left: 10, top: 10 });
    expect(el.animate).not.toHaveBeenCalled();
  });
});
