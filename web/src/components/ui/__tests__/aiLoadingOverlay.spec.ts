import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import { nextTick } from 'vue';
import UiAiLoadingOverlay from '../UiAiLoadingOverlay.vue';
import {
  aiBusyCurrentInfo,
  aiBusyElapsedSeconds,
  aiBusyVisible,
  clearAllAiBusyTasks,
  endAiBusy,
  resetAiBusyOverlayForTests,
  setAiBusyDelayMs,
  startAiBusy,
  updateAiBusy,
  withAiBusy,
} from '../../../composables/aiBusyOverlay';
import { manualReducedMotion } from '../../../composables/useMotion';

describe('aiBusyOverlay store', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    resetAiBusyOverlayForTests();
  });

  afterEach(() => {
    resetAiBusyOverlayForTests();
    vi.useRealTimers();
  });

  it('suppresses brief tasks before the 350ms show delay and counts elapsed time for longer ones', () => {
    const shortToken = startAiBusy({ title: '短暂任务' });
    vi.advanceTimersByTime(120);
    endAiBusy(shortToken);
    vi.advanceTimersByTime(1000);
    expect(aiBusyVisible.value).toBe(false);

    const longToken = startAiBusy({ title: '模型分析中', description: '正在处理' });
    expect(aiBusyVisible.value).toBe(false);
    vi.advanceTimersByTime(350);
    expect(aiBusyVisible.value).toBe(true);
    updateAiBusy(longToken, { detail: '第 1 / 3 步' });
    expect(aiBusyCurrentInfo.value.detail).toBe('第 1 / 3 步');
    vi.advanceTimersByTime(3200);
    expect(aiBusyElapsedSeconds.value).toBe(3);
    endAiBusy(longToken);
    expect(aiBusyVisible.value).toBe(false);
    expect(aiBusyElapsedSeconds.value).toBe(0);
  });

  it('keeps overlay open until all concurrent tasks finish', () => {
    setAiBusyDelayMs(0);
    const t1 = startAiBusy({ title: '任务一' });
    const t2 = startAiBusy({ title: '任务二' });
    expect(aiBusyVisible.value).toBe(true);
    endAiBusy(t1);
    expect(aiBusyVisible.value).toBe(true);
    endAiBusy(t1);
    expect(aiBusyVisible.value).toBe(true);
    endAiBusy(t2);
    expect(aiBusyVisible.value).toBe(false);
  });

  it('clears task even when withAiBusy rejects and supports global reset', async () => {
    setAiBusyDelayMs(0);
    let release!: () => void;
    const pending = withAiBusy({ title: '等待中' }, () => new Promise<void>((resolve) => { release = resolve; }));
    expect(aiBusyVisible.value).toBe(true);
    release();
    await pending;
    expect(aiBusyVisible.value).toBe(false);

    await expect(withAiBusy({ title: '失败任务' }, async () => { throw new Error('模型超时'); }))
      .rejects.toThrow('模型超时');
    expect(aiBusyVisible.value).toBe(false);

    startAiBusy({ title: '残留任务' });
    clearAllAiBusyTasks();
    expect(aiBusyVisible.value).toBe(false);
  });
});

describe('UiAiLoadingOverlay', () => {
  afterEach(() => {
    document.body.innerHTML = '';
    document.body.removeAttribute('inert');
    document.body.style.overflow = '';
    manualReducedMotion.value = false;
  });

  it('renders plan H neural network animation and manages inert, scroll lock, Escape/Tab isolation and focus restore', async () => {
    const host = document.createElement('div');
    host.id = 'app';
    const trigger = document.createElement('button');
    trigger.textContent = '触发按钮';
    host.appendChild(trigger);
    document.body.appendChild(host);
    trigger.focus();

    const backgroundDrawer = document.createElement('div');
    backgroundDrawer.className = 'ui-drawer-panel';
    const innerBtn = document.createElement('button');
    backgroundDrawer.appendChild(innerBtn);
    document.body.appendChild(backgroundDrawer);
    const alreadyInert = document.createElement('aside');
    alreadyInert.setAttribute('inert', '');
    document.body.appendChild(alreadyInert);

    const docListener = vi.fn();
    document.addEventListener('keydown', docListener);
    const wrapper = mount(UiAiLoadingOverlay, {
      props: { title: '正在生成会议分析', description: '模型正在理解发言内容', detail: '第 1 / 4 步', elapsedSeconds: 12 },
    });
    await flushPromises();
    await nextTick();

    const root = document.querySelector<HTMLElement>('[data-testid="ai-loading-overlay"]')!;
    expect(root).not.toBeNull();
    expect(root.getAttribute('role')).toBe('dialog');
    expect(root.getAttribute('aria-modal')).toBe('true');
    expect(root.getAttribute('aria-busy')).toBe('true');
    expect(root.textContent).toContain('正在生成会议分析');
    expect(root.textContent).toContain('模型正在理解发言内容');
    expect(root.textContent).toContain('第 1 / 4 步');
    expect(root.textContent).toContain('已等待 12 秒');
    expect(root.querySelectorAll('svg animateMotion').length).toBeGreaterThan(0);
    expect(root.querySelectorAll('svg line[stroke-dasharray], svg g[stroke-dasharray="100"] line').length).toBeGreaterThan(10);
    expect(backgroundDrawer.isConnected).toBe(true);
    expect(backgroundDrawer.hasAttribute('inert')).toBe(true);
    expect(host.hasAttribute('inert')).toBe(true);
    expect(alreadyInert.hasAttribute('inert')).toBe(true);
    expect(document.body.style.overflow).toBe('hidden');
    expect(document.activeElement).toBe(root);

    const esc = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true });
    window.dispatchEvent(esc);
    const tab = new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true });
    window.dispatchEvent(tab);
    expect(esc.defaultPrevented).toBe(true);
    expect(tab.defaultPrevented).toBe(true);
    expect(docListener).not.toHaveBeenCalled();
    expect(document.querySelector('[data-testid="ai-loading-overlay"]')).not.toBeNull();
    expect(document.activeElement).toBe(root);

    wrapper.unmount();
    document.removeEventListener('keydown', docListener);
    expect(document.querySelector('[data-testid="ai-loading-overlay"]')).toBeNull();
    expect(backgroundDrawer.hasAttribute('inert')).toBe(false);
    expect(host.hasAttribute('inert')).toBe(false);
    expect(alreadyInert.hasAttribute('inert')).toBe(true);
    expect(document.body.style.overflow).toBe('');
    expect(document.activeElement).toBe(trigger);
  });


  it('does not steal focus when another modal is still open after unmount', async () => {
    const otherModal = document.createElement('div');
    otherModal.setAttribute('role', 'dialog');
    otherModal.setAttribute('aria-modal', 'true');
    const modalBtn = document.createElement('button');
    otherModal.appendChild(modalBtn);
    document.body.appendChild(otherModal);
    const wrapper = mount(UiAiLoadingOverlay, { props: { title: '临时任务' } });
    await flushPromises();
    await nextTick();
    modalBtn.focus();
    wrapper.unmount();
    expect(document.querySelector('[data-testid="ai-loading-overlay"]')).toBeNull();
    expect(otherModal.hasAttribute('inert')).toBe(false);
    expect(document.activeElement).toBe(modalBtn);
  });

  it('pauses and resumes SMIL animations according to reduced motion setting', async () => {
    const pauseSpy = vi.fn();
    const unpauseSpy = vi.fn();
    Object.defineProperty(SVGSVGElement.prototype, 'pauseAnimations', { configurable: true, value: pauseSpy });
    Object.defineProperty(SVGSVGElement.prototype, 'unpauseAnimations', { configurable: true, value: unpauseSpy });
    manualReducedMotion.value = true;

    const wrapper = mount(UiAiLoadingOverlay, { props: { title: '减弱动态测试' } });
    await flushPromises();
    expect(pauseSpy).toHaveBeenCalled();

    manualReducedMotion.value = false;
    await nextTick();
    expect(unpauseSpy).toHaveBeenCalled();
    wrapper.unmount();
  });
});
