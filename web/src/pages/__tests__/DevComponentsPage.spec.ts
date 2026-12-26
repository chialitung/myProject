import { flushPromises, mount, type VueWrapper } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { nextTick } from 'vue';
import { createMemoryHistory, createRouter, type Router } from 'vue-router';
import DevComponentsPage from '../DevComponentsPage.vue';

async function createTestRouter(): Promise<Router> {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: { template: '<div />' } },
      { path: '/dev/components', component: DevComponentsPage },
    ],
  });
  await router.push('/dev/components');
  await router.isReady();
  return router;
}

describe('DevComponentsPage Header 与浮层交互示例', () => {
  let wrappers: VueWrapper[];
  let router: Router;
  let fetchSpy: ReturnType<typeof vi.fn>;

  beforeEach(async () => {
    document.body.innerHTML = '';
    wrappers = [];
    router = await createTestRouter();
    fetchSpy = vi.fn();
    vi.stubGlobal('fetch', fetchSpy);
  });

  afterEach(() => {
    for (const w of wrappers) w.unmount();
    document.body.innerHTML = '';
    document.body.style.overflow = '';
    vi.unstubAllGlobals();
  });

  async function mountPage(): Promise<VueWrapper> {
    const pinia = createPinia();
    setActivePinia(pinia);
    const wrapper = mount(DevComponentsPage, {
      attachTo: document.body,
      global: { plugins: [pinia, router] },
    });
    wrappers.push(wrapper);
    await flushPromises();
    return wrapper;
  }

  async function waitPanelGone(selector: string) {
    await vi.waitFor(() => {
      expect(document.body.querySelector(selector)).toBeNull();
    });
    await nextTick();
  }

  it('提供四种 UiPageHeader 示例：基础、上下文+操作、第二工具行、图标+环境切换，环境切换仅改本地状态', async () => {
    const wrapper = await mountPage();
    expect(wrapper.find('[data-testid="dev-header-basic"] .ui-page-header').exists()).toBe(true);

    const contextFrame = wrapper.get('[data-testid="dev-header-context-actions"]');
    const contextMain = contextFrame.find('.ui-page-header-main');
    const contextKids = Array.from(contextMain.element.children) as HTMLElement[];
    expect(contextKids[0].tagName).toBe('H4');
    expect(contextKids[1].textContent).toBe('128 条');
    expect(contextKids[contextKids.length - 1].classList.contains('ui-back-link')).toBe(true);

    const toolbarFrame = wrapper.get('[data-testid="dev-header-with-toolbar"]');
    const toolbar = toolbarFrame.find('.ui-page-header-toolbar');
    expect(toolbar.exists()).toBe(true);
    expect(toolbar.find('input[type="search"]').exists()).toBe(true);
    await toolbar.get('[data-testid="header-toolbar-refresh"]').trigger('click');
    expect(toolbarFrame.text()).toContain('已刷新 1 次');

    const iconFrame = wrapper.get('[data-testid="dev-header-icon-env"]');
    expect(iconFrame.find('.ui-page-header-shell').exists()).toBe(true);
    const iconMain = iconFrame.find('.ui-page-header-main');
    const iconMark = iconMain.element.firstElementChild as HTMLElement;
    expect(iconMark.classList.contains('ui-page-header-icon')).toBe(true);
    expect(iconMark.getAttribute('aria-hidden')).toBe('true');
    const prodBtn = iconFrame.get('[data-testid="dev-env-prod"]');
    const testBtn = iconFrame.get('[data-testid="dev-env-test"]');
    expect(testBtn.attributes('aria-pressed')).toBe('true');
    await prodBtn.trigger('click');
    expect(prodBtn.attributes('aria-pressed')).toBe('true');
    expect(testBtn.attributes('aria-pressed')).toBe('false');
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('三档 Drawer 实际打开、尺寸类与关闭位置、底栏危险/取消/主操作排列及左上关闭', async () => {
    const wrapper = await mountPage();
    const cases = [
      ['sm', 'ui-drawer-panel--sm'],
      ['md', 'ui-drawer-panel--md'],
      ['lg', 'ui-drawer-panel--lg'],
    ] as const;

    for (const [tier, cls] of cases) {
      await wrapper.get(`[data-testid="open-drawer-${tier}"]`).trigger('click');
      await flushPromises();
      const panel = document.body.querySelector<HTMLElement>('.ui-drawer-panel')!;
      expect(panel).toBeTruthy();
      expect(panel.classList.contains(cls)).toBe(true);
      expect(panel.getAttribute('style') || '').not.toContain('width');

      const header = panel.querySelector<HTMLElement>('.ui-drawer-header')!;
      const closeBtn = header.querySelector<HTMLButtonElement>('.ui-close-btn')!;
      expect(header.firstElementChild).toBe(closeBtn);
      const title = header.querySelector('h2.ui-drawer-title')!;
      const headerActions = header.querySelector<HTMLElement>('.ui-drawer-header-actions')!;
      expect(closeBtn.compareDocumentPosition(title) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
      expect(title.compareDocumentPosition(headerActions) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

      const body = panel.querySelector<HTMLElement>('.ui-drawer-body')!;
      const footer = panel.querySelector<HTMLElement>('.ui-drawer-footer')!;
      expect(panel.lastElementChild).toBe(footer);
      expect(body.contains(footer)).toBe(false);
      const footerBtns = Array.from(footer.querySelectorAll('button')) as HTMLButtonElement[];
      expect(footerBtns.map((b) => b.getAttribute('data-testid'))).toEqual(['drawer-danger-btn', 'drawer-cancel-btn', 'drawer-primary-btn']);
      expect(footerBtns[0].classList.contains('ui-footer-start')).toBe(true);

      closeBtn.click();
      await waitPanelGone('.ui-drawer-panel');
    }
    expect(document.body.style.overflow).toBe('');
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('四档 Dialog 实际打开、尺寸类与右上关闭', async () => {
    const wrapper = await mountPage();
    for (const tier of ['sm', 'md', 'lg', 'xl'] as const) {
      await wrapper.get(`[data-testid="open-dialog-${tier}"]`).trigger('click');
      await flushPromises();
      const panel = document.body.querySelector<HTMLElement>('.ui-dialog-panel')!;
      expect(panel).toBeTruthy();
      expect(panel.classList.contains(`ui-dialog-panel--${tier}`)).toBe(true);
      expect(panel.getAttribute('role')).toBe('dialog');
      const header = panel.querySelector<HTMLElement>('.ui-dialog-header')!;
      const closeBtn = header.querySelector<HTMLButtonElement>('.ui-close-btn')!;
      expect(header.lastElementChild).toBe(closeBtn);
      closeBtn.click();
      await waitPanelGone('.ui-dialog-panel');
    }
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('Alert 无叉号、遮罩点击不关闭、Escape 等同取消且不执行结果动作', async () => {
    const wrapper = await mountPage();
    const section = wrapper.get('[data-testid="dev-overlay-examples"]');
    await wrapper.get('[data-testid="open-demo-alert"]').trigger('click');
    await flushPromises();

    const alertEl = document.body.querySelector<HTMLElement>('[role="alertdialog"]')!;
    expect(alertEl).toBeTruthy();
    expect(alertEl.classList.contains('ui-dialog-panel--sm')).toBe(true);
    expect(alertEl.querySelector('.ui-close-btn')).toBeNull();

    const overlay = document.body.querySelector<HTMLElement>('.ui-overlay')!;
    overlay.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
    await nextTick();
    expect(document.body.querySelector('[role="alertdialog"]')).not.toBeNull();

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
    await waitPanelGone('[role="alertdialog"]');
    expect(section.attributes('data-demo-action')).toBe('none');

    await wrapper.get('[data-testid="open-demo-alert"]').trigger('click');
    await flushPromises();
    (document.body.querySelector('[data-testid="demo-alert-confirm"]') as HTMLButtonElement).click();
    await waitPanelGone('[role="alertdialog"]');
    expect(section.attributes('data-demo-action')).toBe('alert-confirmed');
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('未保存关闭确认：关闭叉号、Escape、遮罩与底栏取消统一触发 dirty guard，取消保留草稿、放弃清空、保存直接关闭', async () => {
    const wrapper = await mountPage();
    const section = wrapper.get('[data-testid="dev-overlay-examples"]');

    await wrapper.get('[data-testid="open-dirty-drawer"]').trigger('click');
    await flushPromises();
    const cleanClose = document.body.querySelector<HTMLButtonElement>('.ui-drawer-panel .ui-close-btn')!;
    cleanClose.click();
    await waitPanelGone('.ui-drawer-panel');
    expect(document.body.querySelector('[role="alertdialog"]')).toBeNull();

    await wrapper.get('[data-testid="open-dirty-drawer"]').trigger('click');
    await flushPromises();
    const input = document.body.querySelector<HTMLInputElement>('input#dirty-draft-input')!;
    input.value = '修改后的草稿';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    await nextTick();

    const dirtyPanelSelector = '.ui-drawer-panel';
    (document.body.querySelector(`${dirtyPanelSelector} .ui-close-btn`) as HTMLButtonElement).click();
    await vi.waitFor(() => expect(document.body.querySelector('[role="alertdialog"]')).not.toBeNull());
    expect(document.body.querySelector(dirtyPanelSelector)).not.toBeNull();

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
    await waitPanelGone('[role="alertdialog"]');
    expect(document.body.querySelector(dirtyPanelSelector)).not.toBeNull();
    expect((document.body.querySelector('input#dirty-draft-input') as HTMLInputElement).value).toBe('修改后的草稿');
    expect(document.querySelector(dirtyPanelSelector)?.contains(document.activeElement)).toBe(true);

    (document.body.querySelector('.ui-drawer-root') as HTMLElement).dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
    await vi.waitFor(() => expect(document.body.querySelector('[role="alertdialog"]')).not.toBeNull());
    (document.body.querySelector('[data-testid="dirty-guard-cancel"]') as HTMLButtonElement).click();
    await waitPanelGone('[role="alertdialog"]');
    expect((document.body.querySelector('input#dirty-draft-input') as HTMLInputElement).value).toBe('修改后的草稿');

    (document.body.querySelector('[data-testid="dirty-cancel-btn"]') as HTMLButtonElement).click();
    await vi.waitFor(() => expect(document.body.querySelector('[role="alertdialog"]')).not.toBeNull());
    (document.body.querySelector('[data-testid="dirty-guard-discard"]') as HTMLButtonElement).click();
    await waitPanelGone('[role="alertdialog"]');
    await waitPanelGone(dirtyPanelSelector);
    expect(section.attributes('data-demo-action')).toBe('dirty-discarded');

    await wrapper.get('[data-testid="open-dirty-drawer"]').trigger('click');
    await flushPromises();
    const input2 = document.body.querySelector<HTMLInputElement>('input#dirty-draft-input')!;
    input2.value = '第二次修改';
    input2.dispatchEvent(new Event('input', { bubbles: true }));
    await nextTick();
    (document.body.querySelector('[data-testid="dirty-save-btn"]') as HTMLButtonElement).click();
    await waitPanelGone(dirtyPanelSelector);
    expect(document.body.querySelector('[role="alertdialog"]')).toBeNull();
    expect(section.attributes('data-saved-draft')).toBe('第二次修改');
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('长正文抽屉把末尾输入项放在滚动正文中、固定底栏外置且关闭后释放滚动锁', async () => {
    const wrapper = await mountPage();
    await wrapper.get('[data-testid="open-long-drawer"]').trigger('click');
    await flushPromises();

    const panel = document.body.querySelector<HTMLElement>('.ui-drawer-panel')!;
    const body = panel.querySelector<HTMLElement>('.ui-drawer-body')!;
    const footer = panel.querySelector<HTMLElement>('.ui-drawer-footer')!;
    const lastInput = body.querySelector<HTMLInputElement>('input#long-body-last-input')!;
    expect(lastInput).toBeTruthy();
    expect(footer.contains(lastInput)).toBe(false);
    expect(body.contains(footer)).toBe(false);
    expect(panel.lastElementChild).toBe(footer);
    expect(document.body.style.overflow).toBe('hidden');

    lastInput.focus();
    expect(document.activeElement).toBe(lastInput);
    (footer.querySelector('[data-testid="long-drawer-confirm"]') as HTMLButtonElement).click();
    await waitPanelGone('.ui-drawer-panel');
    expect(document.body.style.overflow).toBe('');
  });
});
