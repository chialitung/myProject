import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount } from '@vue/test-utils';
import DocManagementMenu from '../DocManagementMenu.vue';

const RouterLinkStub = {
  props: ['to'],
  template: '<a :href="typeof to === \'string\' ? to : \'\'" :data-to="typeof to === \'string\' ? to : JSON.stringify(to)" role="menuitem"><slot /></a>',
};

function mountMenu(options?: { attachTo?: HTMLElement }) {
  return mount(DocManagementMenu, {
    props: { closeDelayMs: 200 },
    ...(options?.attachTo ? { attachTo: options.attachTo } : {}),
    global: {
      stubs: { RouterLink: RouterLinkStub },
    },
  });
}

describe('DocManagementMenu', () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('opens on hover with 资料导入, 档案仓库 and 会议记录 links and keeps open while pointer stays inside', async () => {
    const wrapper = mountMenu();
    expect(wrapper.find('#doc-management-menu').exists()).toBe(false);
    expect(wrapper.find('#doc-management-trigger').attributes('aria-expanded')).toBe('false');

    await wrapper.trigger('mouseenter');
    expect(wrapper.find('#doc-management-menu').exists()).toBe(true);
    expect(wrapper.find('#doc-management-trigger').attributes('aria-expanded')).toBe('true');

    const links = wrapper.findAll('.doc-mgmt-item');
    expect(links).toHaveLength(3);
    expect(links.map((l) => l.text())).toEqual(['资料导入', '档案仓库', '会议记录']);
    expect(links[0].attributes('href')).toBe('/ai/material');
    expect(links[1].attributes('href')).toBe('/library');
    expect(links[2].attributes('href')).toBe('/meetings');

    // Moving inside group (e.g. from trigger to menu) cancels any pending close
    await wrapper.find('#doc-management-menu').trigger('mouseenter');
    await vi.advanceTimersByTimeAsync(500);
    expect(wrapper.find('#doc-management-menu').exists()).toBe(true);
  });

  it('waits 200ms after mouse leaves before closing the menu', async () => {
    const wrapper = mountMenu();
    await wrapper.trigger('mouseenter');
    await wrapper.trigger('mouseleave');

    await vi.advanceTimersByTimeAsync(199);
    expect(wrapper.find('#doc-management-menu').exists()).toBe(true);

    await vi.advanceTimersByTimeAsync(1);
    expect(wrapper.find('#doc-management-menu').exists()).toBe(false);
    expect(wrapper.find('#doc-management-trigger').attributes('aria-expanded')).toBe('false');
  });

  it('cancels pending close when pointer re-enters within 200ms', async () => {
    const wrapper = mountMenu();
    await wrapper.trigger('mouseenter');
    await wrapper.trigger('mouseleave');
    await vi.advanceTimersByTimeAsync(120);
    await wrapper.trigger('mouseenter');

    await vi.advanceTimersByTimeAsync(500);
    expect(wrapper.find('#doc-management-menu').exists()).toBe(true);
  });

  it('supports click pin, Escape close with trigger focus return, and link navigation closing', async () => {
    const wrapper = mountMenu({ attachTo: document.body });
    const btn = wrapper.find('#doc-management-trigger');
    await btn.trigger('click');
    expect(wrapper.find('#doc-management-menu').exists()).toBe(true);

    await wrapper.trigger('mouseleave');
    await vi.advanceTimersByTimeAsync(500);
    expect(wrapper.find('#doc-management-menu').exists()).toBe(true);

    await wrapper.trigger('keydown', { key: 'Escape' });
    expect(wrapper.find('#doc-management-menu').exists()).toBe(false);
    expect(document.activeElement).toBe(btn.element);

    await wrapper.trigger('mouseenter');
    await wrapper.find('#archive-warehouse-link').trigger('click');
    expect(wrapper.find('#doc-management-menu').exists()).toBe(false);
    wrapper.unmount();
  });
});
