import { flushPromises, mount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import axe from 'axe-core';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { apiClient } from '../../../api/client';
import V1MdField from '../V1MdField.vue';
import V1RecordEditor from '../V1RecordEditor.vue';

async function runAxe(container: Element, rules: string[]) {
  const results = await axe.run(container as HTMLElement, {
    runOnly: { type: 'rule', values: rules },
    resultTypes: ['violations'],
  });
  return results.violations;
}

describe('V1 编辑器无障碍修复', () => {
  beforeEach(() => {
    localStorage.clear();
    setActivePinia(createPinia());
    vi.spyOn(apiClient, 'get').mockImplementation(async (path: string) => ({
      data: path === '/stakeholders' ? [{ id: 1, name: '张三', role: '研发' }] : {},
      revision: 1,
      etag: null,
      meta: { etag: null, revision: 1, headers: new Headers() },
    } as never));
  });

  afterEach(() => {
    vi.restoreAllMocks();
    document.body.innerHTML = '';
  });

  it('富文本 textbox 不含 aria-expanded 等不支持属性，列表按钮可访问名称包含可见文本，axe 零违规', async () => {
    const wrapper = mount(V1MdField, {
      props: { id: 'tk-detail', label: '工作项描述', modelValue: '初始内容' },
      attachTo: document.body,
    });
    try {
      await vi.waitFor(() => expect(wrapper.find('.ProseMirror').exists()).toBe(true), { timeout: 5000 });
      await flushPromises();
      const textbox = wrapper.find('#tk-detail');
      expect(textbox.attributes('role')).toBe('textbox');
      expect(textbox.attributes('aria-expanded')).toBeUndefined();

      await wrapper.find('[data-mention-add]').trigger('click');
      await flushPromises();
      expect(textbox.attributes('aria-expanded')).toBeUndefined();
      expect(textbox.attributes('aria-autocomplete')).toBeUndefined();
      expect(textbox.attributes('aria-controls')).toBeUndefined();

      const bullet = wrapper.find('button[data-md="bullet"]');
      const ordered = wrapper.find('button[data-md="ordered"]');
      expect(bullet.attributes('aria-label')).toContain(bullet.text());
      expect(ordered.attributes('aria-label')).toContain(ordered.text());

      const textboxViolations = await runAxe(textbox.element, ['aria-allowed-attr']);
      expect(textboxViolations).toEqual([]);
      const toolbarViolations = await runAxe(wrapper.find('.rich-tools').element, ['label-content-name-mismatch', 'aria-allowed-attr']);
      expect(toolbarViolations).toEqual([]);
    } finally {
      wrapper.unmount();
    }
  }, 15000);

  it('编辑器标题先 H2 后无低级标题，类型标签为非标题元素，关闭按钮为 UiCloseButton', async () => {
    const host = document.createElement('div');
    const h1 = document.createElement('h1');
    h1.textContent = '工作看板';
    host.appendChild(h1);
    document.body.appendChild(host);

    const wrapper = mount(V1RecordEditor, {
      props: { kind: 'task', active: true },
      attachTo: host,
      global: {
        stubs: {
          V1MdField: true,
          FieldAiReviewDialog: true,
          MaterialSourcePanel: true,
        },
      },
    });
    try {
      await flushPromises();
      const identity = wrapper.find('.record-identity');
      expect(identity.element.firstElementChild?.tagName).toBe('P');
      expect(identity.find('.record-kind-label').element.tagName).toBe('P');
      expect(identity.find('h3').exists()).toBe(false);
      expect(identity.find('h2').exists()).toBe(true);

      expect(identity.findAll('h1, h2, h3').map((h) => h.element.tagName)).toEqual(['H2']);
      const flowHeadings = Array.from((wrapper.element as HTMLElement).querySelectorAll('h1, h2, h3, h4'))
        .filter((el: Element) => !el.closest('dialog'))
        .map((el: Element) => el.tagName);
      expect(flowHeadings[0]).toBe('H2');

      const close = wrapper.find('.dr-head .head-actions .ui-close-btn');
      expect(close.exists()).toBe(true);
      expect(close.attributes('aria-label')).toBe('关闭');
      expect(close.find('svg').attributes('width')).toBe('16');
      expect(close.find('svg').attributes('height')).toBe('16');
      expect(wrapper.find('.dr-head .dr-x').exists()).toBe(false);

      const violations = await runAxe(wrapper.element, ['heading-order', 'aria-allowed-attr']);
      expect(violations).toEqual([]);
    } finally {
      wrapper.unmount();
      host.remove();
    }
  });
});
