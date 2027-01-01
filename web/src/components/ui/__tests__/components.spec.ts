import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, flushPromises } from '@vue/test-utils';
import { nextTick } from 'vue';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { createMemoryHistory, createRouter } from 'vue-router';
import {
  UiBackLink, UiBadge, UiButton, UiCloseButton, UiDialog, UiDrawer, UiDropdownMenu, UiEmptyState, UiInput, UiPageHeader, UiPopover, UiSyncStatus,
  UiSelect, UiSkeleton, UiSwitch, UiTabs, UiTag, UiTextarea, UiToast, UiTooltip, useToast,
  type SevenState,
} from '../index';
import { getFocusable, hasOpenModal, lockBodyScroll, unlockBodyScroll } from '../shared';

const sevenStates: SevenState[] = ['default', 'hover', 'focus-visible', 'active', 'disabled', 'loading', 'error'];

afterEach(() => {
  document.body.style.overflow = '';
  document.body.innerHTML = '';
});

describe('UiBackLink and UiCloseButton shared controls', () => {
  it('UiBackLink renders RouterLink to / with chevron SVG and contract styles', async () => {
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/', component: { template: '<div />' } }],
    });
    await router.push('/board');
    await router.isReady();
    const wrapper = mount(UiBackLink, { global: { plugins: [router] } });
    const link = wrapper.find('a');
    expect(link.exists()).toBe(true);
    expect(link.attributes('href')).toBe('/');
    expect(link.classes()).toContain('ui-back-link');
    expect(wrapper.text()).toBe('返回');
    const svg = wrapper.find('svg');
    expect(svg.attributes('width')).toBe('16');
    expect(svg.attributes('height')).toBe('16');
    expect(svg.attributes('stroke-width')).toBe('2');
    expect(svg.attributes('aria-hidden')).toBe('true');
    wrapper.unmount();

    const css = readFileSync(resolve(process.cwd(), 'src/components/ui/ui.css'), 'utf-8');
    expect(css).toMatch(/\.ui-back-link\s*\{[^}]*box-sizing:\s*border-box;[^}]*height:\s*32px;[^}]*border:\s*1px solid var\(--line\);[^}]*background:\s*var\(--surface\);[^}]*box-shadow:\s*var\(--shadow-card\);[^}]*color:\s*var\(--primary\);/);
    expect(css).toMatch(/\.ui-back-link\s*\{[^}]*transition:[^}]*background-color var\(--motion-fast\) var\(--ease-standard\)[^}]*border-color var\(--motion-fast\) var\(--ease-standard\)[^}]*box-shadow var\(--motion-fast\) var\(--ease-standard\)[^}]*transform var\(--motion-fast\) var\(--ease-standard\)/);
    expect(css).toContain('.ui-back-link:hover { background-color: var(--accent-soft);');
    expect(css).toContain('border-color: color-mix(in srgb, var(--primary) 35%, var(--line))');
    expect(css).toContain('.ui-back-link:hover svg { transform: translateX(-2px); }');
    expect(css).toContain('.ui-back-link:active { background-color: var(--accent-soft); box-shadow: none; transform: translateY(1px); }');
    expect(css).toContain('.ui-back-link:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: 2px; }');
    expect(css).toMatch(/@media \(prefers-reduced-motion:\s*reduce\)\s*\{[^}]*\.ui-back-link[\s\S]*?transform:\s*none;/);
    expect(css).toContain('html.reduce-motion .ui-back-link');
    expect(css).toMatch(/@media \(forced-colors:\s*active\)\s*\{\s*\.ui-back-link\s*\{[^}]*border-color:\s*ButtonText;[^}]*box-shadow:\s*none;/);
  });

  it('UiCloseButton is a native 28x28 button with configurable label and 16px SVG', async () => {
    const wrapper = mount(UiCloseButton);
    const btn = wrapper.find('button');
    expect(btn.attributes('type')).toBe('button');
    expect(btn.attributes('aria-label')).toBe('关闭');
    expect(btn.classes()).toContain('ui-close-btn');
    expect(btn.text()).toBe('');
    const svg = wrapper.find('svg');
    expect(svg.attributes('width')).toBe('16');
    expect(svg.attributes('height')).toBe('16');
    expect(svg.attributes('stroke-width')).toBe('2');
    await wrapper.setProps({ label: '关闭保存视图弹窗' });
    expect(btn.attributes('aria-label')).toBe('关闭保存视图弹窗');
    await btn.trigger('click');
    expect(wrapper.emitted('click')).toHaveLength(1);
    wrapper.unmount();

    const css = readFileSync(resolve(process.cwd(), 'src/components/ui/ui.css'), 'utf-8');
    expect(css).toMatch(/\.ui-close-btn\s*\{[^}]*width:\s*28px;\s*height:\s*28px;/);
    expect(css).toContain('.ui-close-btn:hover { background-color: var(--accent-soft);');
  });

  it('UiDialog and UiDrawer use UiCloseButton', async () => {
    const dialog = mount(UiDialog, { props: { open: true, title: '标题' }, attachTo: document.body });
    try {
      await flushPromises();
      const dialogClose = document.body.querySelector<HTMLButtonElement>('.ui-dialog-panel .ui-close-btn')!;
      expect(dialogClose.tagName).toBe('BUTTON');
      expect(dialogClose.querySelector('svg')?.getAttribute('width')).toBe('16');
      const dialogHeader = document.body.querySelector('.ui-dialog-header')!;
      expect(dialogHeader.lastElementChild).toBe(dialogClose);
      expect(dialogHeader.querySelector('h2')!.compareDocumentPosition(dialogClose) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
      dialogClose.click();
      expect(dialog.emitted('update:open')?.at(-1)).toEqual([false]);
      expect(dialog.emitted('close') ?? []).toHaveLength(0);
      await dialog.setProps({ open: false });
      await flushPromises();
      expect(dialog.emitted('close')).toHaveLength(1);
    } finally {
      dialog.unmount();
    }

    const drawer = mount(UiDrawer, { props: { open: true, title: '抽屉' }, attachTo: document.body });
    try {
      await flushPromises();
      const drawerClose = document.body.querySelector<HTMLButtonElement>('.ui-drawer-panel .ui-close-btn')!;
      expect(drawerClose.getAttribute('aria-label')).toBe('关闭抽屉');
      const drawerHeader = document.body.querySelector('.ui-drawer-header')!;
      expect(drawerHeader.firstElementChild).toBe(drawerClose);
      expect(drawerClose.compareDocumentPosition(drawerHeader.querySelector('h2')!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
      expect(drawerClose.querySelector('svg')?.getAttribute('height')).toBe('16');
      drawerClose.click();
      expect(drawer.emitted('update:open')?.at(-1)).toEqual([false]);
      expect(drawer.emitted('close') ?? []).toHaveLength(0);
      await drawer.setProps({ open: false });
      await flushPromises();
      expect(drawer.emitted('close')).toHaveLength(1);
    } finally {
      drawer.unmount();
    }
  });
});

describe('base UI components seven states and interactions', () => {
  it('UiButton renders seven states, blocks click when disabled or loading', async () => {
    for (const state of sevenStates) {
      const wrapper = mount(UiButton, { props: { state }, slots: { default: '操作' } });
      expect(wrapper.attributes('data-state')).toBe(state);
      expect(wrapper.classes()).toContain(`is-${state}`);
      wrapper.unmount();
    }
    const disabled = mount(UiButton, { props: { disabled: true }, slots: { default: '保存' } });
    await disabled.trigger('click');
    expect(disabled.emitted('click')).toBeUndefined();
    expect(disabled.find('button').attributes()).toHaveProperty('disabled');

    const loading = mount(UiButton, { props: { loading: true }, slots: { default: '保存' } });
    expect(loading.attributes('aria-busy')).toBe('true');
    await loading.trigger('click');
    expect(loading.emitted('click')).toBeUndefined();
  });

  it('UiInput emits v-model and exposes error state with aria attributes', async () => {
    const wrapper = mount(UiInput, { props: { modelValue: 'a', label: '标题', error: '标题必填' } });
    const input = wrapper.find('input');
    expect(input.attributes('aria-invalid')).toBe('true');
    expect(input.attributes('aria-describedby')).toBeTruthy();
    expect(wrapper.find('[role="alert"]').text()).toBe('标题必填');
    await input.setValue('abc');
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual(['abc']);
    for (const state of sevenStates) {
      await wrapper.setProps({ state, error: false });
      expect(wrapper.attributes('data-state')).toBe(state);
    }
  });

  it('UiTextarea emits v-model and renders seven states', async () => {
    const wrapper = mount(UiTextarea, { props: { modelValue: '正文' } });
    await wrapper.find('textarea').setValue('更新正文');
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual(['更新正文']);
    for (const state of sevenStates) {
      await wrapper.setProps({ state });
      expect(wrapper.attributes('data-state')).toBe(state);
    }
  });

  it('UiSwitch uses role=switch and toggles unless disabled', async () => {
    const wrapper = mount(UiSwitch, { props: { modelValue: false, label: '启用' } });
    expect(wrapper.attributes('role')).toBe('switch');
    expect(wrapper.attributes('aria-checked')).toBe('false');
    await wrapper.trigger('click');
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual([true]);
    await wrapper.setProps({ disabled: true });
    await wrapper.trigger('click');
    expect(wrapper.emitted('update:modelValue')).toHaveLength(1);
    for (const state of sevenStates) {
      await wrapper.setProps({ state, disabled: false });
      expect(wrapper.attributes('data-state')).toBe(state);
    }
  });

  it('UiBadge renders semantic icon SVG plus text for non-color encoding', () => {
    const wrapper = mount(UiBadge, { props: { variant: 'danger' }, slots: { default: '逾期' } });
    expect(wrapper.find('svg').exists()).toBe(true);
    expect(wrapper.text()).toContain('逾期');
    expect(wrapper.classes()).toContain('ui-badge--danger');
  });

  it('UiTag emits close only when enabled', async () => {
    const wrapper = mount(UiTag, { props: { label: '标签', closable: true } });
    await wrapper.find('.ui-tag-close').trigger('click');
    expect(wrapper.emitted('close')).toHaveLength(1);
    await wrapper.setProps({ disabled: true });
    await wrapper.find('.ui-tag-close').trigger('click');
    expect(wrapper.emitted('close')).toHaveLength(1);
  });

  it('UiSelect Teleports menu to body and supports ArrowDown/Enter selection and Esc close', async () => {
    const wrapper = mount(UiSelect, {
      attachTo: document.body,
      props: {
        modelValue: 'a',
        options: [
          { value: 'a', label: '选项甲' },
          { value: 'b', label: '选项乙' },
          { value: 'c', label: '禁用项', disabled: true },
        ],
      },
    });
    const trigger = wrapper.find('[role="combobox"]');
    const listboxId = trigger.attributes('aria-controls')!;
    expect(trigger.attributes('aria-activedescendant')).toBeUndefined();
    await trigger.trigger('keydown', { key: 'ArrowDown' });
    const menu = document.body.querySelector('[role="listbox"]');
    expect(menu).toBeTruthy();
    expect(menu?.parentElement).toBe(document.body);
    expect(trigger.attributes('aria-activedescendant')).toBe(`${listboxId}-0`);
    await trigger.trigger('keydown', { key: 'ArrowDown' });
    expect(trigger.attributes('aria-activedescendant')).toBe(`${listboxId}-1`);
    await trigger.trigger('keydown', { key: 'Enter' });
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual(['b']);
    expect(document.body.querySelector('[role="listbox"]')).toBeNull();
    expect(trigger.attributes('aria-activedescendant')).toBeUndefined();

    await trigger.trigger('keydown', { key: 'ArrowDown' });
    expect(document.body.querySelector('[role="listbox"]')).toBeTruthy();
    await trigger.trigger('keydown', { key: 'Escape' });
    expect(document.body.querySelector('[role="listbox"]')).toBeNull();
    expect(trigger.attributes('aria-activedescendant')).toBeUndefined();
    expect(document.activeElement).toBe(trigger.element);
    wrapper.unmount();
  });

  it('UiTooltip shows role=tooltip in body on focus and closes on Esc', async () => {
    vi.useFakeTimers();
    const wrapper = mount(UiTooltip, {
      props: { content: '更多说明', delay: 0 },
      slots: { default: '<button type="button">焦点按钮</button>' },
      attachTo: document.body,
    });
    await wrapper.find('.ui-tooltip-trigger').trigger('focusin');
    vi.advanceTimersByTime(1);
    await nextTick();
    expect(document.body.querySelector('[role="tooltip"]')?.textContent).toContain('更多说明');
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    await nextTick();
    expect(document.body.querySelector('[role="tooltip"]')).toBeNull();
    wrapper.unmount();
    vi.useRealTimers();
  });

  it('UiPopover opens in Teleport body and closes with Esc', async () => {
    const wrapper = mount(UiPopover, {
      props: { title: '详情' },
      slots: { reference: '<button type="button">打开</button>', default: '弹层正文' },
      attachTo: document.body,
    });
    await wrapper.find('.ui-popover-reference').trigger('click');
    expect(document.body.querySelector('.ui-popover-panel')?.textContent).toContain('弹层正文');
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    await nextTick();
    expect(document.body.querySelector('.ui-popover-panel')).toBeNull();
    wrapper.unmount();
  });

  it('UiDropdownMenu supports keyboard navigation, Enter select and Esc focus restore', async () => {
    const wrapper = mount(UiDropdownMenu, {
      attachTo: document.body,
      props: {
        label: '批量操作',
        items: [{ key: 'edit', label: '编辑' }, { key: 'skip', label: '禁用', disabled: true }, { key: 'del', label: '删除' }],
      },
    });
    const trigger = wrapper.find('button');
    expect(trigger.attributes('aria-expanded')).toBe('false');
    expect(trigger.attributes('aria-controls')).toBeTruthy();
    await trigger.trigger('click');
    const menu = document.body.querySelector('[role="menu"]');
    expect(menu).toBeTruthy();
    expect(menu?.parentElement).toBe(document.body);
    expect(trigger.attributes('aria-expanded')).toBe('true');
    expect(trigger.attributes('aria-controls')).toBe(menu?.id);
    menu?.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }));
    await nextTick();
    const items = Array.from(document.body.querySelectorAll<HTMLButtonElement>('[role="menuitem"]'));
    expect(items.map((b) => b.textContent?.trim())).toEqual(['编辑', '禁用', '删除']);
    // active item moved from 0 to 2 skipping disabled index 1
    expect(items[2].classList.contains('is-active')).toBe(true);
    menu?.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    await nextTick();
    expect(wrapper.emitted('select')?.[0]?.[0]).toMatchObject({ key: 'del' });
    expect(document.body.querySelector('[role="menu"]')).toBeNull();
    expect(trigger.attributes('aria-expanded')).toBe('false');
    wrapper.unmount();
  });

  it('UiDialog traps Tab focus, locks body scroll and restores focus on Esc close', async () => {
    const trigger = document.createElement('button');
    trigger.textContent = '外部触发';
    document.body.appendChild(trigger);
    trigger.focus();

    const wrapper = mount(UiDialog, {
      props: { open: true, title: '确认修改' },
      slots: { default: '<button type="button" id="inner-a">A</button><button type="button" id="inner-b">B</button>' },
      attachTo: document.body,
    });
    await flushPromises();
    const dialog = document.body.querySelector('[role="dialog"]') as HTMLElement;
    expect(dialog).toBeTruthy();
    expect(dialog.getAttribute('aria-modal')).toBe('true');
    expect(document.body.style.overflow).toBe('hidden');

    const closeBtn = dialog.querySelector('.ui-close-btn') as HTMLButtonElement;
    const innerB = dialog.querySelector('#inner-b') as HTMLButtonElement;
    innerB.focus();
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true }));
    expect(document.activeElement).toBe(closeBtn);
    closeBtn.focus();
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', shiftKey: true, bubbles: true, cancelable: true }));
    expect(document.activeElement).toBe(innerB);

    await wrapper.setProps({ open: false });
    await nextTick();
    expect(document.body.querySelector('[role="dialog"]')).toBeNull();
    expect(document.body.style.overflow).toBe('');
    expect(document.activeElement).toBe(trigger);

    await wrapper.setProps({ open: true });
    await flushPromises();
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(wrapper.emitted('update:open')?.at(-1)).toEqual([false]);
    wrapper.unmount();
  });

  it('UiDialog emits close only after open turns false, never on unapplied Esc request', async () => {
    const wrapper = mount(UiDialog, {
      props: { open: true, title: '确认' },
      slots: { default: '正文' },
      attachTo: document.body,
    });
    try {
      await flushPromises();
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
      expect(wrapper.emitted('close') ?? []).toHaveLength(0);
      expect(wrapper.emitted('update:open')?.at(-1)).toEqual([false]);
      expect(document.body.querySelector('.ui-dialog-panel')).toBeTruthy();
      await wrapper.setProps({ open: false });
      await flushPromises();
      expect(wrapper.emitted('close')).toHaveLength(1);
    } finally {
      wrapper.unmount();
    }
  });

  it('UiDrawer renders glass surface, loading skeleton, size tier and closes on Esc', async () => {
    const wrapper = mount(UiDrawer, {
      props: { open: true, title: '记录详情', size: 'lg', loading: true },
      attachTo: document.body,
    });
    try {
      await flushPromises();
      const panel = document.body.querySelector('.ui-drawer-panel') as HTMLElement;
      expect(panel.tagName).toBe('DIV');
      expect(panel.classList.contains('glass-surface')).toBe(true);
      expect(panel.classList.contains('ui-drawer-panel--lg')).toBe(true);
      expect(panel.getAttribute('style') || '').not.toContain('width');
      expect(panel.querySelectorAll('.ui-skeleton-bar')).toHaveLength(6);
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
      expect(wrapper.emitted('update:open')?.at(-1)).toEqual([false]);
    } finally {
      wrapper.unmount();
    }
  });

  it('UiTabs supports ArrowLeft/ArrowRight roving keyboard and fractional tab edges', async () => {
    const wrapper = mount(UiTabs, {
      props: {
        modelValue: 'board',
        tabs: [{ key: 'board', label: '看板' }, { key: 'table', label: '表格' }, { key: 'gantt', label: '甘特', disabled: true }],
      },
    });
    const track = wrapper.get('.ui-tab-track').element as HTMLElement;
    const tabs = wrapper.findAll('[role="tab"]');
    vi.spyOn(track, 'getBoundingClientRect').mockReturnValue(new DOMRect(8.5, 0, 300.75, 32));
    vi.spyOn(tabs[0].element, 'getBoundingClientRect').mockReturnValue(new DOMRect(18.5, 0, 80.25, 32));
    vi.spyOn(tabs[1].element, 'getBoundingClientRect').mockReturnValue(new DOMRect(98.75, 0, 120.125, 32));
    const css = (key: string) => track.style.getPropertyValue('--' + key);
    await wrapper.findAll('[role="tab"]')[0].trigger('keydown', { key: 'ArrowRight' });
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual(['table']);
    await wrapper.setProps({ modelValue: 'table' });
    expect(['left-width', 'right-width', 'left-time', 'right-time'].map(css))
      .toEqual(['90.25px', '90.375px', '420ms', '240ms']);
    await wrapper.findAll('[role="tab"]')[1].trigger('keydown', { key: 'ArrowRight' });
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual(['board']);
    await wrapper.setProps({ modelValue: 'board' });
    expect(['left-width', 'right-width', 'left-time', 'right-time'].map(css))
      .toEqual(['10px', '210.5px', '240ms', '420ms']);
  });

  it('UiSkeleton renders configured bar count with aria-busy', () => {
    const wrapper = mount(UiSkeleton, { props: { lines: 4 } });
    expect(wrapper.attributes('aria-busy')).toBe('true');
    expect(wrapper.findAll('.ui-skeleton-bar')).toHaveLength(4);
  });

  it('UiToast container renders queue items and dismiss button removes them', async () => {
    const toast = useToast();
    toast.clear();
    toast.success('保存成功', 0);
    toast.error('保存失败', 0);
    const wrapper = mount(UiToast, { attachTo: document.body });
    await nextTick();
    expect(document.body.querySelectorAll('.ui-toast')).toHaveLength(2);
    const closeBtns = document.body.querySelectorAll<HTMLButtonElement>('.ui-toast .ui-close-btn');
    closeBtns[0].click();
    await nextTick();
    expect(document.body.querySelectorAll('.ui-toast')).toHaveLength(1);
    wrapper.unmount();
    toast.clear();
  });

  it('UiEmptyState renders title and optional primary action without helper paragraphs', async () => {
    const wrapper = mount(UiEmptyState, { props: { title: '没有匹配记录', actionLabel: '清空筛选' } });
    expect(wrapper.text()).toBe('没有匹配记录清空筛选');
    expect(wrapper.findAll('p')).toHaveLength(1);
    await wrapper.find('button').trigger('click');
    expect(wrapper.emitted('action')).toHaveLength(1);
  });

  it('rendered built-in copy never contains forbidden helper phrases', () => {
    const wrappers = [
      mount(UiButton, { slots: { default: '按钮' } }),
      mount(UiInput, { props: { label: '标题' } }),
      mount(UiSelect, { props: { options: [] } }),
      mount(UiEmptyState, { props: { title: '暂无数据' } }),
    ];
    for (const w of wrappers) {
      expect(w.text()).not.toMatch(/在这里可以|提示[:：]|说明[:：]/);
      w.unmount();
    }
  });

  it('getFocusable skips hidden, aria-hidden, inert ancestors and non-visible elements', () => {
    const container = document.createElement('div');
    container.innerHTML = [
      '<button id="ok">正常</button>',
      '<div aria-hidden="true"><button id="ah">隐藏</button></div>',
      '<div hidden><button id="h">隐藏</button></div>',
      '<div inert=""><button id="inert-btn">惰性</button></div>',
      '<button id="self-hidden" hidden>隐藏</button>',
      '<button id="self-ah" aria-hidden="true">隐藏</button>',
      '<button id="disp" style="display: none">隐藏</button>',
      '<div style="display:none"><button id="child-disp">隐藏</button></div>',
      '<button id="vis" style="visibility: hidden">隐藏</button>',
      '<input id="type-hidden" type="hidden" />',
      '<button id="disabled" disabled>禁用</button>',
    ].join('');
    document.body.appendChild(container);
    expect(getFocusable(container).map((el) => el.id)).toEqual(['ok']);
  });

  it('lockBodyScroll shares refcount and restores overflow and #app inert original value', () => {
    const appRoot = document.createElement('div');
    appRoot.id = 'app';
    document.body.appendChild(appRoot);
    try {
      document.body.style.overflow = 'auto';
      lockBodyScroll();
      expect(document.body.style.overflow).toBe('hidden');
      expect(appRoot.hasAttribute('inert')).toBe(true);
      lockBodyScroll();
      unlockBodyScroll();
      expect(document.body.style.overflow).toBe('hidden');
      expect(appRoot.hasAttribute('inert')).toBe(true);
      unlockBodyScroll();
      expect(document.body.style.overflow).toBe('auto');
      expect(appRoot.hasAttribute('inert')).toBe(false);
      unlockBodyScroll();
      expect(document.body.style.overflow).toBe('auto');

      appRoot.setAttribute('inert', '');
      lockBodyScroll();
      unlockBodyScroll();
      expect(appRoot.getAttribute('inert')).toBe('');
      appRoot.removeAttribute('inert');
      document.body.style.overflow = '';
    } finally {
      appRoot.remove();
      document.body.style.overflow = '';
    }
  });

  it('UiDialog applies shared lock with #app inert and releases it before focus restore', async () => {
    const appRoot = document.createElement('div');
    appRoot.id = 'app';
    const trigger = document.createElement('button');
    appRoot.appendChild(trigger);
    document.body.appendChild(appRoot);
    trigger.focus();

    const wrapper = mount(UiDialog, {
      props: { open: true, title: '模态锁' },
      slots: { default: '<button type="button">内部</button>' },
      attachTo: document.body,
    });
    await flushPromises();
    expect(appRoot.hasAttribute('inert')).toBe(true);
    expect(document.body.style.overflow).toBe('hidden');

    await wrapper.setProps({ open: false });
    await nextTick();
    expect(appRoot.hasAttribute('inert')).toBe(false);
    expect(document.body.style.overflow).toBe('');
    expect(document.activeElement).toBe(trigger);
    wrapper.unmount();
    appRoot.remove();
  });

  it('hasOpenModal detects dialog[open] and aria-modal="true" only while present', () => {
    expect(hasOpenModal()).toBe(false);
    const dialog = document.createElement('dialog');
    document.body.appendChild(dialog);
    expect(hasOpenModal()).toBe(false);
    dialog.setAttribute('open', '');
    expect(hasOpenModal()).toBe(true);
    dialog.remove();
    const modal = document.createElement('div');
    modal.setAttribute('aria-modal', 'true');
    document.body.appendChild(modal);
    expect(hasOpenModal()).toBe(true);
    modal.remove();
    expect(hasOpenModal()).toBe(false);

    // BoardCreateDrawer keeps its closed editor in DOM with hidden + role=dialog + aria-modal=true.
    const closedEditor = document.createElement('div');
    closedEditor.setAttribute('role', 'dialog');
    closedEditor.setAttribute('aria-modal', 'true');
    closedEditor.setAttribute('hidden', '');
    document.body.appendChild(closedEditor);
    expect(hasOpenModal()).toBe(false);

    closedEditor.removeAttribute('hidden');
    closedEditor.style.display = 'none';
    expect(hasOpenModal()).toBe(false);
    closedEditor.style.display = '';
    closedEditor.style.visibility = 'hidden';
    expect(hasOpenModal()).toBe(false);
    closedEditor.style.visibility = '';
    expect(hasOpenModal()).toBe(true);

    const wrapperDiv = document.createElement('div');
    wrapperDiv.style.display = 'none';
    closedEditor.removeAttribute('style');
    wrapperDiv.appendChild(closedEditor);
    document.body.appendChild(wrapperDiv);
    expect(hasOpenModal()).toBe(false);
    closedEditor.remove();
    wrapperDiv.remove();
  });
});

describe('UiSyncStatus three-state pill', () => {
  const syncEl = () => document.body.querySelector<HTMLElement>('.ui-sync-status');

  afterEach(() => {
    vi.useRealTimers();
  });

  it('keeps busy visible past 5s and 30s without success check, then ends on empty text', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    const wrapper = mount(UiSyncStatus, {
      props: { text: '', status: 'busy' },
      attrs: { id: 'sync' },
    });
    expect(syncEl()).toBeNull();

    await wrapper.setProps({ text: '正在加载…', status: 'busy' });
    expect(syncEl()).not.toBeNull();
    expect(syncEl()!.id).toBe('sync');
    expect(syncEl()!.getAttribute('role')).toBe('status');
    expect(syncEl()!.getAttribute('aria-live')).toBe('polite');
    expect(syncEl()!.getAttribute('aria-atomic')).toBe('true');
    expect(syncEl()!.querySelector('.ui-sync-status-spinner')).not.toBeNull();
    expect(syncEl()!.querySelector('.ui-sync-status-check')).toBeNull();

    vi.advanceTimersByTime(10000);
    await wrapper.setProps({ text: '保存中…', status: 'busy' });
    vi.advanceTimersByTime(20000);
    await nextTick();
    expect(syncEl()).not.toBeNull();
    expect(syncEl()!.querySelector('.ui-sync-status-spinner')).not.toBeNull();

    await wrapper.setProps({ text: '', status: 'idle' as never });
    await nextTick();
    expect(syncEl()).toBeNull();
    wrapper.unmount();
  });

  it('success shows check and auto-hides within 3-5s; legacy busy=false without status maps to success', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    const wrapper = mount(UiSyncStatus, { props: { text: '已保存', status: 'success' } });
    expect(syncEl()!.querySelector('.ui-sync-status-check')).not.toBeNull();
    expect(syncEl()!.querySelector('.ui-sync-status-error')).toBeNull();
    vi.advanceTimersByTime(4100);
    await nextTick();
    await vi.advanceTimersByTimeAsync(500);
    expect(syncEl()).toBeNull();

    await wrapper.setProps({ status: undefined, busy: false, text: '预览已同步' });
    expect(syncEl()).not.toBeNull();
    expect(syncEl()!.querySelector('.ui-sync-status-check')).not.toBeNull();
    wrapper.unmount();
  });

  it('error renders role=alert, error icon instead of check, never auto-hides, and exposes retry and close', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    const wrapper = mount(UiSyncStatus, {
      props: { text: '保存失败：模拟保存失败', status: 'error' },
      attachTo: document.body,
    });
    const el = syncEl()!;
    expect(el.getAttribute('role')).toBe('alert');
    expect(el.querySelector('.ui-sync-status-error')).not.toBeNull();
    expect(el.querySelector('.ui-sync-status-check')).toBeNull();
    vi.advanceTimersByTime(60000);
    await nextTick();
    expect(syncEl()).not.toBeNull();
    expect(el.classList.contains('is-error')).toBe(true);

    const retryBtn = el.querySelector<HTMLButtonElement>('.ui-sync-status-retry')!;
    expect(retryBtn).not.toBeNull();
    retryBtn.click();
    expect(wrapper.emitted('retry')).toHaveLength(1);

    const closeBtn = el.querySelector<HTMLButtonElement>('.ui-sync-status-close')!;
    expect(closeBtn).not.toBeNull();
    closeBtn.click();
    await nextTick();
    await vi.advanceTimersByTimeAsync(500);
    expect(syncEl()).toBeNull();
    wrapper.unmount();
  });

  it('useToast danger defaults to persistent duration 0 with retry entry and manual close', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    const toast = useToast();
    toast.clear();
    let retried = 0;
    toast.error('模拟失败', undefined, () => { retried += 1; });
    const wrapper = mount(UiToast, { attachTo: document.body });
    await nextTick();
    const alert = document.body.querySelector<HTMLElement>('.ui-toast[data-kind="danger"]')!;
    expect(alert.getAttribute('role')).toBe('alert');
    expect(alert.classList.contains('is-error')).toBe(true);
    vi.advanceTimersByTime(6000);
    await nextTick();
    expect(document.body.querySelector('.ui-toast[data-kind="danger"]')).not.toBeNull();

    const retry = alert.querySelector<HTMLButtonElement>('.ui-toast-retry');
    expect(retry).not.toBeNull();
    retry!.click();
    expect(retried).toBe(1);

    const closeBtn = alert.querySelector<HTMLButtonElement>('.ui-close-btn')!;
    closeBtn.click();
    await nextTick();
    expect(document.body.querySelectorAll('.ui-toast')).toHaveLength(0);
    wrapper.unmount();
    toast.clear();
  });

  it('danger toast without onRetry never renders a retry button (no fake retry)', async () => {
    const toast = useToast();
    toast.clear();
    toast.error('请先填写标题');
    const wrapper = mount(UiToast, { attachTo: document.body });
    await nextTick();
    const alert = document.body.querySelector<HTMLElement>('.ui-toast[data-kind="danger"]')!;
    expect(alert.getAttribute('role')).toBe('alert');
    expect(alert.classList.contains('is-error')).toBe(true);
    expect(alert.querySelector('.ui-close-btn')).not.toBeNull();
    expect(alert.querySelector('.ui-toast-retry')).toBeNull();
    wrapper.unmount();
    toast.clear();
  });
});

describe('UiPageHeader shared page header', () => {
  async function mountHeader(props: Record<string, unknown> = {}, slots: Record<string, string> = {}) {
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/', component: { template: '<div />' } }],
    });
    await router.push('/');
    await router.isReady();
    return mount(UiPageHeader, {
      props,
      slots,
      attrs: { 'data-testid': 'page-header' },
      global: { plugins: [router] },
    });
  }

  it('renders a single default H1, context and UiBackLink as last direct child of the main row', async () => {
    const wrapper = await mountHeader(
      { title: '测试标题', mainClass: 'legacy-heading' },
      { context: '<span id="ctx">上下文</span>', actions: '<button class="btn" type="button">操作</button>' },
    );
    try {
      const root = wrapper.find('.ui-page-header');
      expect(root.attributes('data-testid')).toBe('page-header');
      const main = wrapper.find('.ui-page-header-main');
      expect(main.classes()).toContain('legacy-heading');
      expect(root.element.firstElementChild).toBe(main.element);
      expect(main.findAll('h1')).toHaveLength(1);
      expect(main.find('h1').text()).toBe('测试标题');
      const kids = Array.from(main.element.children);
      expect(kids.map((el) => (el as HTMLElement).id || el.tagName)).toEqual(['H1', 'ctx', 'BUTTON', 'A']);
      const back = main.find('.ui-back-link');
      expect(kids[kids.length - 1]).toBe(back.element);
      expect(back.attributes('href')).toBe('/');
      expect(back.text()).toBe('返回');
      expect(wrapper.find('.ui-page-header-toolbar').exists()).toBe(false);
    } finally {
      wrapper.unmount();
    }
  });

  it('supports custom back target, hiding back and optional second toolbar row', async () => {
    const custom = await mountHeader(
      { backTo: '/custom', title: '标题' },
      { toolbar: '<div class="tools">工具</div>' },
    );
    try {
      expect(custom.find('.ui-back-link').attributes('href')).toBe('/custom');
      const toolbar = custom.find('.ui-page-header-toolbar');
      expect(toolbar.exists()).toBe(true);
      expect(toolbar.find('.tools').text()).toBe('工具');
      expect(custom.element.lastElementChild).toBe(toolbar.element);
    } finally {
      custom.unmount();
    }

    const noBack = await mountHeader({ title: '标题', showBack: false }, { back: '<a class="custom-back">返回</a>' });
    try {
      expect(noBack.find('.ui-back-link').exists()).toBe(false);
    } finally {
      noBack.unmount();
    }

    const hiddenBack = await mountHeader({ title: '标题', showBack: false });
    expect(hiddenBack.find('a.ui-back-link').exists()).toBe(false);
    hiddenBack.unmount();
  });

  it('defines unified padding, typography, inline control and toolbar tokens in ui.css', () => {
    const css = readFileSync(resolve(process.cwd(), 'src/components/ui/ui.css'), 'utf-8');
    expect(css).toMatch(/\.ui-page-header\s*\{[^}]*padding:\s*var\(--space-8\)\s+var\(--space-8\)\s+var\(--space-6\);/);
    expect(css).toMatch(/@media\s*\(max-width:\s*800px\)\s*\{\s*\.ui-page-header\s*\{[^}]*padding:\s*14px\s+var\(--space-6\)\s+var\(--space-5\);/);
    expect(css).toMatch(/\.ui-page-header-main\s*\{[^}]*min-height:\s*32px;/);
    expect(css).toMatch(/\.ui-page-header-main\s*\{[^}]*column-gap:\s*var\(--space-4\);[^}]*row-gap:\s*var\(--space-2\);/);
    expect(css).toMatch(/\.ui-page-header-title,[\s\S]*?\.ui-page-header-main h1\s*\{[^}]*font-size:\s*var\(--fs-xl\);[^}]*font-weight:\s*600;[^}]*line-height:\s*28px;/);
    expect(css).toMatch(/\.ui-page-header-main\s*\{[^}]*font-size:\s*var\(--fs-sm\);[^}]*line-height:\s*20px;/);
    expect(css).toMatch(/\.ui-page-header-main :is\(\.ui-btn, \.btn, \.ui-back-link\)\s*\{[^}]*height:\s*32px;[^}]*min-height:\s*32px;[^}]*padding-inline:\s*var\(--space-4\);/);
    expect(css).toMatch(/\.ui-page-header-toolbar\s*\{[^}]*min-height:\s*32px;[^}]*margin-top:\s*var\(--space-6\);/);
  });

  it('defines shared glass header shell and 30px icon tokens with narrow sync pill kept at top', () => {
    const css = readFileSync(resolve(process.cwd(), 'src/components/ui/ui.css'), 'utf-8');
    expect(css).toMatch(/\.ui-page-header-shell\s*\{[^}]*position:\s*sticky;[^}]*top:\s*0;[^}]*background:\s*var\(--(?:glass-bg|theme-glass-subtle)\);[^}]*border-bottom:\s*1px solid var\(--(?:glass-border|theme-glass-border)\);[^}]*box-shadow:\s*var\(--(?:shadow-card|theme-shadow-sm)\);/);
    expect(css).toMatch(/\.ui-page-header-icon\s*\{[^}]*width:\s*30px;[^}]*height:\s*30px;[^}]*border-radius:\s*9px;/);
    expect(css).toMatch(/\.ui-page-header-icon svg\s*\{[^}]*width:\s*18px;[^}]*height:\s*18px;/);
    expect(css).not.toMatch(/\.ui-sync-status,\s*\n?\s*:root:has\(\.global-test-banner\)/);
    expect(css).toMatch(/\.ui-sync-status\s*\{[^}]*top:\s*10px;/);
  });

  it('keeps migrated page styles free of legacy header sizing overrides', () => {
    const read = (p: string) => readFileSync(resolve(process.cwd(), p), 'utf-8');
    const settingsCss = read('src/styles/v1/settings.css');
    expect(settingsCss).not.toMatch(/\.settings-header-inner\s*\{[^}]*min-height/);
    expect(settingsCss).not.toMatch(/\.settings-header h1\s*\{[^}]*font-size:\s*18px/);
    expect(settingsCss).toMatch(/\.settings-header\{[^}]*position:sticky/);
    expect(settingsCss).toMatch(/#environment-switch\{[^}]*height:32px/);
    expect(settingsCss).not.toContain('#settings-project');

    const reqCss = read('src/styles/v1/requirements.css');
    expect(reqCss).toMatch(/\.req-v1-page main\{[^}]*padding:16px clamp\(14px,3vw,54px\) 24px;/);
    expect(reqCss).toMatch(/\.req-v1-page \.heading\{[^}]*margin:0;/);
    expect(reqCss).not.toContain('#count');
    expect(reqCss).toMatch(/\.req-tabs-bar\s*\{/);

    const repCss = read('src/styles/v1/reports.css');
    expect(repCss).toMatch(/\.rep-shell\s*\{[^}]*width:\s*min\(1040px, calc\(100% - 32px\)\);[^}]*padding:\s*0 0 24px;/);
    expect(repCss).toMatch(/\.rep-titlebar\s*\{\s*margin:\s*0;/);
  });
});

describe('UiDrawer and UiDialog size tiers, fixed footer, motion and Alert contract', () => {
  it('UiDrawer supports sm/md/lg tiers, close-title-actions header order and footer as last flex sibling outside body', async () => {
    const wrapper = mount(UiDrawer, {
      props: { open: true, title: '抽屉标题', size: 'sm' },
      slots: {
        default: '<div style="height:800px">正文</div>',
        footer: '<button type="button" class="ui-btn ui-btn--secondary">取消</button><button type="button" class="ui-btn ui-btn--primary">保存</button>',
      },
      attachTo: document.body,
    });
    try {
      await flushPromises();
      const panel = document.body.querySelector<HTMLElement>('.ui-drawer-panel')!;
      for (const [size, cls] of [['sm', 'ui-drawer-panel--sm'], ['md', 'ui-drawer-panel--md'], ['lg', 'ui-drawer-panel--lg']] as const) {
        await wrapper.setProps({ size });
        expect(panel.classList.contains(cls)).toBe(true);
      }
      await wrapper.setProps({ size: 'lg' });
      const header = panel.querySelector<HTMLElement>('.ui-drawer-header')!;
      const closeBtn = header.querySelector<HTMLButtonElement>('.ui-close-btn')!;
      expect(header.firstElementChild).toBe(closeBtn);
      expect(closeBtn.compareDocumentPosition(header.querySelector('h2')!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

      const body = panel.querySelector<HTMLElement>('.ui-drawer-body')!;
      const footer = panel.querySelector<HTMLElement>('.ui-drawer-footer')!;
      expect(footer.parentElement).toBe(panel);
      expect(panel.lastElementChild).toBe(footer);
      expect(body.contains(footer)).toBe(false);
      expect(Array.from(footer.children).map((el) => el.textContent)).toEqual(['取消', '保存']);

      const css = readFileSync(resolve(process.cwd(), 'src/components/ui/ui.css'), 'utf-8');
      for (const [cls, w] of [['sm', 400], ['md', 560], ['lg', 720]]) {
        expect(css).toContain(`.ui-drawer-panel--${cls} { width: ${w}px; }`);
      }
      expect(css).toMatch(/\.ui-drawer-panel\s*\{[^}]*height:\s*100dvh;/);
      expect(css).toMatch(/\.ui-dialog-header,\s*\.ui-drawer-header\s*\{[^}]*min-height:\s*60px;[^}]*padding:\s*0 var\(--space-7\);/);
      expect(css).toMatch(/\.ui-dialog-panel \.ui-dialog-title,\s*\.ui-drawer-panel \.ui-drawer-title,\s*\.board-create-drawer \.ui-drawer-title\s*\{[^}]*font-size:\s*var\(--fs-lg\);[^}]*line-height:\s*24px;/);
      expect(css).toMatch(/\.ui-dialog-footer,\s*\.ui-drawer-footer\s*\{[^}]*flex-wrap:\s*nowrap;[^}]*gap:\s*var\(--space-4\);[^}]*min-height:\s*64px;[^}]*padding:\s*var\(--space-5\)\s*var\(--space-7\);/);
      expect(css).toMatch(/\.ui-dialog-footer,\s*\.ui-drawer-footer\s*\{[^}]*border-top:\s*1px solid var\(--line\);[^}]*box-shadow:/);
    } finally {
      wrapper.unmount();
    }
  });

  it('UiDialog supports sm/md/lg/xl tiers, max height and right close; Alert disables close button and overlay close', async () => {
    const wrapper = mount(UiDialog, {
      props: { open: true, title: '普通弹窗', size: 'sm' },
      slots: { default: '<p>正文</p>' },
      attachTo: document.body,
    });
    try {
      await flushPromises();
      const panel = document.body.querySelector<HTMLElement>('.ui-dialog-panel')!;
      for (const cls of ['ui-dialog-panel--sm', 'ui-dialog-panel--md', 'ui-dialog-panel--lg', 'ui-dialog-panel--xl']) {
        expect(panel.classList.contains(cls)).toBe(cls === 'ui-dialog-panel--sm');
      }
      await wrapper.setProps({ size: 'xl' });
      expect(panel.classList.contains('ui-dialog-panel--xl')).toBe(true);
      const header = panel.querySelector<HTMLElement>('.ui-dialog-header')!;
      expect(header.lastElementChild).toBe(header.querySelector('.ui-close-btn'));
      expect(panel.getAttribute('role')).toBe('dialog');

      await wrapper.setProps({ variant: 'alert' });
      expect(panel.getAttribute('role')).toBe('alertdialog');
      expect(panel.classList.contains('ui-dialog-panel--sm')).toBe(true);
      expect(panel.classList.contains('ui-dialog-panel--xl')).toBe(false);
      expect(panel.querySelector('.ui-close-btn')).toBeNull();

      const overlay = document.body.querySelector<HTMLElement>('.ui-overlay')!;
      overlay.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
      expect(wrapper.emitted('close') ?? []).toHaveLength(0);
      expect(wrapper.emitted('update:open') ?? []).toHaveLength(0);

      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
      expect(wrapper.emitted('cancel')).toHaveLength(1);
      expect(wrapper.emitted('close') ?? []).toHaveLength(0);
      expect(wrapper.emitted('update:open')?.at(-1)).toEqual([false]);
      await wrapper.setProps({ open: false });
      await flushPromises();
      expect(wrapper.emitted('close')).toHaveLength(1);

      const css = readFileSync(resolve(process.cwd(), 'src/components/ui/ui.css'), 'utf-8');
      for (const [cls, w] of [['sm', 400], ['md', 560], ['lg', 720], ['xl', 880]]) {
        expect(css).toContain(`.ui-dialog-panel--${cls} { width: ${w}px; }`);
      }
      expect(css).toMatch(/\.ui-dialog-panel\s*\{[^}]*max-height:\s*calc\(100dvh - 48px\);/);
      expect(css).toMatch(/\.ui-overlay\s*\{[^}]*padding:\s*var\(--space-8\) var\(--space-6\);/);
    } finally {
      wrapper.unmount();
    }
  });

  it('only the top overlay responds to Escape and motion CSS uses 200/160ms transform fades with Reduce Motion reset', async () => {
    const bottom = mount(UiDialog, {
      props: { open: true, title: '底层', 'onUpdate:open': (v: boolean) => { void bottom.setProps({ open: v }); } },
      attachTo: document.body,
    });
    const top = mount(UiDialog, {
      props: { open: true, title: '顶层', variant: 'alert', 'onUpdate:open': (v: boolean) => { void top.setProps({ open: v }); } },
      attachTo: document.body,
    });
    try {
      await flushPromises();
      expect(document.body.style.overflow).toBe('hidden');
      expect(document.querySelectorAll('.ui-dialog-panel')).toHaveLength(2);
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
      await flushPromises();
      expect(top.props('open')).toBe(false);
      expect(top.emitted('close')).toHaveLength(1);
      expect(bottom.emitted('close') ?? []).toHaveLength(0);
      expect(bottom.props('open')).toBe(true);
    } finally {
      top.unmount();
      bottom.unmount();
    }
    expect(document.body.style.overflow).toBe('');

    const motion = readFileSync(resolve(process.cwd(), 'src/styles/motion.css'), 'utf-8');
    expect(motion).toMatch(/\.drawer-panel-enter-active\s*\{\s*transition:\s*transform 200ms[^;]*opacity 200ms/);
    expect(motion).toMatch(/\.drawer-panel-leave-active\s*\{\s*transition:\s*transform 160ms[^;]*opacity 160ms/);
    expect(motion).toMatch(/\.drawer-panel-enter-from,\s*\.drawer-panel-leave-to\s*\{\s*transform:\s*translateX\(16px\);/);
    expect(motion).toMatch(/\.ui-dialog-enter-active \.ui-dialog-panel\s*\{\s*transition:\s*transform 200ms[^;]*opacity 200ms/);
    expect(motion).toMatch(/\.ui-dialog-leave-active \.ui-dialog-panel\s*\{\s*transition:\s*transform 160ms[^;]*opacity 160ms/);
    expect(motion).toMatch(/\.ui-dialog-enter-from \.ui-dialog-panel,\s*\.ui-dialog-leave-to \.ui-dialog-panel\s*\{\s*transform:\s*translateY\(4px\);/);
    expect(motion).toContain('.ui-dialog-enter-from .ui-dialog-panel');
    expect(motion).toMatch(/html\.reduce-motion[\s\S]*?\.ui-dialog-enter-from \.ui-dialog-panel,\s*html\.reduce-motion \.ui-dialog-leave-to \.ui-dialog-panel[\s\S]*?transform:\s*none !important;/);
  });
});
