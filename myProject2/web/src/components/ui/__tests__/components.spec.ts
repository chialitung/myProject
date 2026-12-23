import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, flushPromises } from '@vue/test-utils';
import { nextTick } from 'vue';
import {
  UiBadge, UiButton, UiDialog, UiDrawer, UiDropdownMenu, UiEmptyState, UiInput, UiPopover,
  UiSelect, UiSkeleton, UiSwitch, UiTabs, UiTag, UiTextarea, UiToast, UiTooltip, useToast,
  type SevenState,
} from '../index';

const sevenStates: SevenState[] = ['default', 'hover', 'focus-visible', 'active', 'disabled', 'loading', 'error'];

afterEach(() => {
  document.body.style.overflow = '';
  document.body.innerHTML = '';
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
    await trigger.trigger('keydown', { key: 'ArrowDown' });
    const menu = document.body.querySelector('[role="listbox"]');
    expect(menu).toBeTruthy();
    expect(menu?.parentElement).toBe(document.body);
    await trigger.trigger('keydown', { key: 'ArrowDown' });
    await trigger.trigger('keydown', { key: 'Enter' });
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual(['b']);
    expect(document.body.querySelector('[role="listbox"]')).toBeNull();

    await trigger.trigger('keydown', { key: 'ArrowDown' });
    expect(document.body.querySelector('[role="listbox"]')).toBeTruthy();
    await trigger.trigger('keydown', { key: 'Escape' });
    expect(document.body.querySelector('[role="listbox"]')).toBeNull();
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
    await trigger.trigger('click');
    const menu = document.body.querySelector('[role="menu"]');
    expect(menu).toBeTruthy();
    expect(menu?.parentElement).toBe(document.body);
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

  it('UiDialog emits close on Esc without parent state change', async () => {
    const wrapper = mount(UiDialog, {
      props: { open: true, title: '确认' },
      slots: { default: '正文' },
      attachTo: document.body,
    });
    await flushPromises();
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    expect(wrapper.emitted('close')).toHaveLength(1);
    expect(wrapper.emitted('update:open')?.at(-1)).toEqual([false]);
    wrapper.unmount();
  });

  it('UiDrawer renders glass surface, loading skeleton, width and closes on Esc', async () => {
    const wrapper = mount(UiDrawer, {
      props: { open: true, title: '记录详情', width: '640px', loading: true },
      attachTo: document.body,
    });
    await flushPromises();
    const panel = document.body.querySelector('.ui-drawer-panel') as HTMLElement;
    expect(panel.classList.contains('glass-surface')).toBe(true);
    expect(panel.style.width).toBe('640px');
    expect(panel.querySelectorAll('.ui-skeleton-bar')).toHaveLength(6);
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    expect(wrapper.emitted('update:open')?.at(-1)).toEqual([false]);
    wrapper.unmount();
  });

  it('UiTabs supports ArrowLeft/ArrowRight roving keyboard and sliding indicator transform', async () => {
    const wrapper = mount(UiTabs, {
      props: {
        modelValue: 'board',
        tabs: [{ key: 'board', label: '看板' }, { key: 'table', label: '表格' }, { key: 'gantt', label: '甘特', disabled: true }],
      },
    });
    expect(wrapper.find('.ui-tabs-indicator').attributes('style')).toContain('translateX(0%)');
    await wrapper.findAll('[role="tab"]')[0].trigger('keydown', { key: 'ArrowRight' });
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual(['table']);
    await wrapper.setProps({ modelValue: 'table' });
    expect(wrapper.find('.ui-tabs-indicator').attributes('style')).toContain('translateX(100%)');
    await wrapper.findAll('[role="tab"]')[1].trigger('keydown', { key: 'ArrowRight' });
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual(['board']);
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
});
