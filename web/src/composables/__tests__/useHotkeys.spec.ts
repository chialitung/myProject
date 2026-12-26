import { mount } from '@vue/test-utils';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { defineComponent, ref } from 'vue';
import { isEditableElement, shouldIgnoreSingleKey, useHotkeys } from '../useHotkeys';
import { hasOpenModal } from '../../components/ui/shared';

function keyEvent(key: string, target: EventTarget, init: KeyboardEventInit = {}): KeyboardEvent {
  const event = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...init });
  Object.defineProperty(event, 'target', { value: target });
  return event;
}

describe('useHotkeys', () => {
  afterEach(() => {
    document.body.innerHTML = '';
  });

  it('识别可编辑目标并忽略无修饰键单字母快捷键', () => {
    const input = document.createElement('input');
    const textarea = document.createElement('textarea');
    const select = document.createElement('select');
    const div = document.createElement('div');
    div.setAttribute('contenteditable', 'true');
    const button = document.createElement('button');

    for (const el of [input, textarea, select, div]) {
      expect(isEditableElement(el)).toBe(true);
      expect(shouldIgnoreSingleKey(keyEvent('g', el))).toBe(true);
      expect(shouldIgnoreSingleKey(keyEvent('k', el, { ctrlKey: true }))).toBe(false);
      expect(shouldIgnoreSingleKey(keyEvent('s', el, { metaKey: true }))).toBe(false);
    }
    expect(isEditableElement(button)).toBe(false);
    expect(shouldIgnoreSingleKey(keyEvent('g', button))).toBe(false);
    expect(shouldIgnoreSingleKey(keyEvent('Enter', input))).toBe(false);
  });

  it('组件挂载注册全局监听并在卸载时移除', () => {
    const onOpenPalette = vi.fn();
    const onSave = vi.fn();
    const Comp = defineComponent({
      setup() {
        useHotkeys({ onOpenPalette, onSave });
        return () => null;
      },
    });
    const wrapper = mount(Comp);
    const input = document.createElement('input');
    document.body.appendChild(input);

    window.dispatchEvent(keyEvent('k', document.body, { ctrlKey: true }));
    expect(onOpenPalette).toHaveBeenCalledTimes(1);
    window.dispatchEvent(keyEvent('s', input, { metaKey: true }));
    expect(onSave).toHaveBeenCalledTimes(1);

    wrapper.unmount();
    window.dispatchEvent(keyEvent('k', document.body, { ctrlKey: true }));
    expect(onOpenPalette).toHaveBeenCalledTimes(1);
  });

  it('Mod+K 有模态时不打开、面板已开时关闭，Mod+S 不被全局屏蔽', () => {
    const paletteOpen = ref(false);
    const onSave = vi.fn();
    const Comp = defineComponent({
      setup() {
        useHotkeys({
          onOpenPalette: () => {
            if (paletteOpen.value) {
              paletteOpen.value = false;
              return;
            }
            if (!hasOpenModal()) paletteOpen.value = true;
          },
          onSave,
        });
        return () => null;
      },
    });
    const wrapper = mount(Comp);
    const modal = document.createElement('div');
    modal.setAttribute('aria-modal', 'true');
    document.body.appendChild(modal);

    window.dispatchEvent(keyEvent('k', document.body, { ctrlKey: true }));
    expect(paletteOpen.value).toBe(false);
    window.dispatchEvent(keyEvent('s', document.body, { metaKey: true }));
    expect(onSave).toHaveBeenCalledTimes(1);

    modal.remove();
    window.dispatchEvent(keyEvent('k', document.body, { metaKey: true }));
    expect(paletteOpen.value).toBe(true);
    document.body.appendChild(modal);
    window.dispatchEvent(keyEvent('k', document.body, { ctrlKey: true }));
    expect(paletteOpen.value).toBe(false);

    wrapper.unmount();
    modal.remove();
  });
});
