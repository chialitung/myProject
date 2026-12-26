import { flushPromises, mount, type VueWrapper } from '@vue/test-utils';
import { defineComponent, h, nextTick, ref } from 'vue';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import UiDrawer from '../UiDrawer.vue';
import UiDropdownMenu from '../UiDropdownMenu.vue';
import UiPopover from '../UiPopover.vue';
import UiSelect from '../UiSelect.vue';

function pressKey(key: string, init: KeyboardEventInit = {}) {
  const target = (document.activeElement as HTMLElement | null) ?? document;
  const ev = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...init });
  target.dispatchEvent(ev);
  return ev;
}

function triggerEl(): HTMLElement {
  return document.querySelector<HTMLElement>('[data-test="trig"]')!;
}

function panelEl(): HTMLElement | null {
  return document.body.querySelector<HTMLElement>('.ui-popover-panel');
}

describe('UiPopover G-05 键盘与焦点契约', () => {
  let wrapper: VueWrapper | null = null;

  beforeEach(() => {
    document.body.innerHTML = '';
  });

  afterEach(() => {
    wrapper?.unmount();
    wrapper = null;
    document.body.innerHTML = '';
  });

  it('S-05a 触发器 ARIA、role=dialog、非模态不锁滚动且不设置 #app inert', async () => {
    const appRoot = document.createElement('div');
    appRoot.id = 'app';
    document.body.appendChild(appRoot);
    wrapper = mount(UiPopover, {
      props: { ariaLabel: '筛选面板' },
      slots: {
        reference: '<button type="button" data-test="trig">筛选</button>',
        default: '<button type="button">第一项</button>',
      },
      attachTo: appRoot,
    });
    const btn = wrapper.get('button');
    expect(btn.element.tagName).toBe('BUTTON');
    expect(btn.attributes('aria-expanded')).toBe('false');
    expect(btn.attributes('aria-controls')).toBeTruthy();

    await btn.trigger('click');
    await nextTick();
    const panel = panelEl()!;
    expect(panel).toBeTruthy();
    expect(panel.getAttribute('role')).toBe('dialog');
    expect(panel.getAttribute('aria-modal')).toBeNull();
    expect(btn.attributes('aria-expanded')).toBe('true');
    expect(btn.attributes('aria-controls')).toBe(panel.id);
    expect(panel.id).toBeTruthy();
    expect(document.body.style.overflow).not.toBe('hidden');
    expect(appRoot.hasAttribute('inert')).toBe(false);
  });

  it('S-05b Enter/Space 打开并移交焦点首项，无焦点项时聚焦面板本身，Space 不触发默认滚动', async () => {
    wrapper = mount(UiPopover, {
      slots: {
        reference: '<button type="button" data-test="trig">触发</button>',
        default: '<button type="button" id="p1">第一项</button><button type="button" id="p2">第二项</button>',
      },
      attachTo: document.body,
    });
    triggerEl().focus();
    pressKey('Enter');
    await nextTick();
    expect(panelEl()).not.toBeNull();
    expect(document.activeElement?.id).toBe('p1');
    expect(triggerEl().getAttribute('aria-expanded')).toBe('true');

    triggerEl().focus();
    const spaceEv = pressKey(' ');
    expect(spaceEv.defaultPrevented).toBe(true);
    await nextTick();
    expect(panelEl()).toBeNull();
    expect(document.activeElement).toBe(triggerEl());

    pressKey(' ');
    await nextTick();
    expect(panelEl()).not.toBeNull();
    expect(document.activeElement?.id).toBe('p1');

    wrapper.unmount();
    wrapper = mount(UiPopover, {
      slots: {
        reference: '<button type="button" data-test="trig">纯文本触发</button>',
        default: '<span>纯文本内容</span>',
      },
      attachTo: document.body,
    });
    triggerEl().focus();
    pressKey('Enter');
    await nextTick();
    expect(document.activeElement).toBe(panelEl());
  });

  it('S-05c Tab 严格按面板内 DOM 顺序前进、末项 Tab 到触发器后一项、首项 Shift+Tab 回触发器再 Shift+Tab 到前一项', async () => {
    const Host = defineComponent({
      setup() {
        return () => [
          h('button', { type: 'button', id: 'before' }, '前按钮'),
          h(UiPopover, null, {
            reference: () => h('button', { type: 'button', 'data-test': 'trig' }, '触发'),
            default: () => [
              h('button', { type: 'button', id: 'a1' }, 'A1'),
              h('input', { id: 'a2' }),
              h('button', { type: 'button', id: 'a3' }, 'A3'),
            ],
          }),
          h('button', { type: 'button', id: 'after' }, '后按钮'),
        ];
      },
    });
    wrapper = mount(Host, { attachTo: document.body });
    const btn = triggerEl();
    btn.focus();
    pressKey('Enter');
    await nextTick();
    expect(document.activeElement?.id).toBe('a1');
    pressKey('Tab');
    expect(document.activeElement?.id).toBe('a2');
    pressKey('Tab');
    expect(document.activeElement?.id).toBe('a3');
    pressKey('Tab');
    await nextTick();
    await nextTick();
    expect(panelEl()).toBeNull();
    expect(document.activeElement?.id).toBe('after');

    btn.focus();
    pressKey('Enter');
    await nextTick();
    expect(document.activeElement?.id).toBe('a1');
    pressKey('Tab', { shiftKey: true });
    expect(document.activeElement).toBe(btn);
    pressKey('Tab', { shiftKey: true });
    await nextTick();
    await nextTick();
    expect(panelEl()).toBeNull();
    expect(document.activeElement?.id).toBe('before');
  });

  it('S-05d 第 2 个控件按 Escape 关闭并精确回到触发按钮本身，包装器内其他按钮不抢回焦', async () => {
    const Host = defineComponent({
      setup() {
        return () =>
          h(UiPopover, null, {
            reference: () => [
              h('button', { type: 'button', id: 'main-trig' }, '主触发'),
              h('button', { type: 'button', id: 'side-btn' }, '旁按钮'),
            ],
            default: () => [
              h('button', { type: 'button', id: 'f1' }, 'F1'),
              h('button', { type: 'button', id: 'f2' }, 'F2'),
            ],
          });
      },
    });
    wrapper = mount(Host, { attachTo: document.body });
    const main = document.getElementById('main-trig')!;
    main.focus();
    pressKey('Enter');
    await nextTick();
    document.getElementById('f2')!.focus();
    pressKey('Escape');
    await nextTick();
    expect(panelEl()).toBeNull();
    expect(main.getAttribute('aria-expanded')).toBe('false');
    expect(document.activeElement).toBe(main);
  });

  it('S-05d 抽屉内打开 Popover 按一次 Escape 只关 Popover，抽屉仍打开', async () => {
    const Host = defineComponent({
      setup() {
        const open = ref(true);
        return () =>
          h(UiDrawer, { open: open.value, title: '宿主抽屉', 'onUpdate:open': (v: boolean) => (open.value = v) }, {
            default: () =>
              h(UiPopover, { ariaLabel: '抽屉内Popover' }, {
                reference: () => h('button', { type: 'button', id: 'd-pop-trig' }, '抽屉内触发'),
                default: () => [
                  h('button', { type: 'button', id: 'd-f1' }, 'D1'),
                  h('button', { type: 'button', id: 'd-f2' }, 'D2'),
                ],
              }),
          });
      },
    });
    wrapper = mount(Host, { attachTo: document.body });
    await flushPromises();
    expect(document.querySelector('.ui-drawer-panel')).not.toBeNull();

    document.getElementById('d-pop-trig')!.focus();
    pressKey('Enter');
    await nextTick();
    expect(panelEl()).not.toBeNull();
    expect(document.activeElement?.id).toBe('d-f1');
    pressKey('Escape');
    await nextTick();
    await flushPromises();
    expect(panelEl()).toBeNull();
    expect(document.querySelector('.ui-drawer-panel')).not.toBeNull();
    expect(document.activeElement).toBe(document.getElementById('d-pop-trig'));
  });

  it('S-05e 指针点击外部输入框、按钮、空白关闭浮层且不抢回焦点，再次点击/Enter 正常切换', async () => {
    const Host = defineComponent({
      setup() {
        return () => [
          h('input', { id: 'ext-input', type: 'text' }),
          h(UiPopover, { ariaLabel: '测试浮层' }, {
            reference: () => h('button', { type: 'button', id: 'p-trig' }, '打开'),
            default: () => [h('button', { type: 'button', id: 'in-btn' }, '内按钮')],
          }),
          h('button', { type: 'button', id: 'ext-btn' }, '外部按钮'),
        ];
      },
    });
    wrapper = mount(Host, { attachTo: document.body });
    const trig = document.getElementById('p-trig')!;
    const input = document.getElementById('ext-input') as HTMLInputElement;

    trig.click();
    await nextTick();
    document.getElementById('in-btn')!.focus();
    input.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true }));
    input.focus();
    await nextTick();
    expect(panelEl()).toBeNull();
    await new Promise((r) => setTimeout(r, 220));
    expect(document.activeElement).toBe(input);
    expect(document.activeElement).not.toBe(trig);

    trig.click();
    await nextTick();
    expect(panelEl()).not.toBeNull();
    const extBtn = document.getElementById('ext-btn')!;
    extBtn.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true }));
    extBtn.click();
    await nextTick();
    expect(panelEl()).toBeNull();
    expect(document.activeElement).not.toBe(trig);

    trig.click();
    await nextTick();
    expect(panelEl()).not.toBeNull();
    document.body.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true }));
    await nextTick();
    expect(panelEl()).toBeNull();
    expect(document.activeElement).not.toBe(trig);

    trig.click();
    await nextTick();
    expect(panelEl()).not.toBeNull();
    trig.click();
    await nextTick();
    expect(panelEl()).toBeNull();
    trig.focus();
    pressKey('Enter');
    await nextTick();
    expect(panelEl()).not.toBeNull();
  });

  it('焦点离开浮层与触发器到外部可聚焦控件时（focusin）浮层随之关闭且不抢焦点', async () => {
    const Host = defineComponent({
      setup() {
        return () => [
          h(UiPopover, null, {
            reference: () => h('button', { type: 'button', 'data-test': 'trig' }, '打开'),
            default: () => [h('button', { type: 'button', id: 'in1' }, '内1')],
          }),
          h('button', { type: 'button', id: 'outside-btn' }, '外部'),
        ];
      },
    });
    wrapper = mount(Host, { attachTo: document.body });
    triggerEl().focus();
    pressKey('Enter');
    await nextTick();
    expect(panelEl()).not.toBeNull();
    const outside = document.getElementById('outside-btn')!;
    outside.focus();
    outside.dispatchEvent(new FocusEvent('focusin', { bubbles: true }));
    await nextTick();
    expect(panelEl()).toBeNull();
    expect(document.activeElement).toBe(outside);
  });

  it('抽屉内 UiSelect 与 UiDropdownMenu 按 Escape 只关自身菜单并返回触发器', async () => {
    const Host = defineComponent({
      setup() {
        const open = ref(true);
        const val = ref<string | number>('a');
        return () =>
          h(UiDrawer, { open: open.value, title: '抽屉' }, {
            default: () => [
              h(UiSelect, {
                id: 'in-select',
                modelValue: val.value,
                'onUpdate:modelValue': (v: string | number) => (val.value = v),
                options: [{ value: 'a', label: '选项 A' }, { value: 'b', label: '选项 B' }],
              }),
              h(UiDropdownMenu, { label: '菜单触发', items: [{ key: '1', label: '菜单一' }, { key: '2', label: '菜单二' }] }),
            ],
          });
      },
    });
    wrapper = mount(Host, { attachTo: document.body });
    await flushPromises();

    const selectTrig = document.getElementById('in-select')!;
    selectTrig.focus();
    pressKey('ArrowDown');
    await nextTick();
    expect(document.querySelector('.ui-select-menu')).not.toBeNull();
    pressKey('Escape');
    await nextTick();
    expect(document.querySelector('.ui-select-menu')).toBeNull();
    expect(document.querySelector('.ui-drawer-panel')).not.toBeNull();
    expect(document.activeElement).toBe(selectTrig);

    const ddBtn = Array.from(document.querySelectorAll<HTMLButtonElement>('.ui-dropdown button')).find((b) => b.textContent?.includes('菜单触发'))!;
    ddBtn.focus();
    ddBtn.click();
    await nextTick();
    expect(document.querySelector('[role="menu"]')).not.toBeNull();
    pressKey('Escape');
    await nextTick();
    expect(document.querySelector('[role="menu"]')).toBeNull();
    expect(document.querySelector('.ui-drawer-panel')).not.toBeNull();
    expect(document.activeElement).toBe(ddBtn);
    expect(ddBtn.getAttribute('aria-expanded')).toBe('false');
    expect(ddBtn.getAttribute('aria-controls')).toBeTruthy();
  });
});
