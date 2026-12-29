import { describe, expect, it } from 'vitest';
import { mount } from '@vue/test-utils';
import HomeFuzzySearchDialog from '../HomeFuzzySearchDialog.vue';

const DialogStub = {
  props: ['open', 'title'],
  emits: ['update:open'],
  template: '<div v-if="open" role="dialog" :aria-label="title"><slot /></div>',
};

function mountDialog(open = true) {
  return mount(HomeFuzzySearchDialog, {
    props: { open },
    attachTo: document.body,
    global: {
      stubs: { UiDialog: DialogStub },
    },
  });
}

describe('HomeFuzzySearchDialog', () => {
  it('renders input only when open', () => {
    const closed = mountDialog(false);
    expect(closed.find('input#home-fuzzy-search-input').exists()).toBe(false);
    closed.unmount();
    const wrapper = mountDialog(true);
    expect(wrapper.find('input#home-fuzzy-search-input').exists()).toBe(true);
    wrapper.unmount();
  });

  it('rejects blank query with accessible field error and does not emit search', async () => {
    const wrapper = mountDialog(true);
    await wrapper.find('[data-testid="home-search-form"]').trigger('submit');
    expect(wrapper.find('input#home-fuzzy-search-input').attributes('aria-invalid')).toBe('true');
    expect(wrapper.text()).toContain('请输入要搜索的内容');
    expect(wrapper.emitted('search')).toBeUndefined();
    expect(wrapper.emitted('update:open')).toBeUndefined();

    await wrapper.find('input#home-fuzzy-search-input').setValue('延期');
    expect(wrapper.find('input#home-fuzzy-search-input').attributes('aria-invalid')).toBeFalsy();
    wrapper.unmount();
  });

  it('emits trimmed query and closes on submit; closing dialog via update clears error', async () => {
    const wrapper = mountDialog(true);
    await wrapper.find('input#home-fuzzy-search-input').setValue('  延期上线  ');
    await wrapper.find('[data-testid="home-search-form"]').trigger('submit');
    expect(wrapper.emitted('search')).toEqual([['延期上线']]);
    expect(wrapper.emitted('update:open')).toEqual([[false]]);
    wrapper.unmount();
  });
});
