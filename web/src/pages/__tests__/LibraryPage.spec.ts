import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import LibraryPage from '../LibraryPage.vue';
import LibraryPanel from '../../features/library/LibraryPanel.vue';
import { UiPageHeader, UiTabs } from '../../components/ui';
import router from '../../router';

const wrappers: VueWrapper[] = [];

beforeEach(async () => {
  setActivePinia(createPinia());
  await router.push('/library');
  await router.isReady();
});

afterEach(() => {
  for (const w of wrappers.splice(0)) w.unmount();
});

async function mountPage() {
  const wrapper = mount(LibraryPage, {
    attachTo: document.body,
    global: {
      plugins: [router, createPinia()],
      stubs: {
        LibraryPanel: true,
      },
    },
  });
  wrappers.push(wrapper);
  await flushPromises();
  return wrapper;
}

describe('LibraryPage shell', () => {
  it('registers /library as a bare route', () => {
    const record = router.options.routes.find((r) => r.path === '/library');
    expect(record?.meta?.bare).toBe(true);
    expect(router.currentRoute.value.meta.bare).toBe(true);
  });

  it('renders header shell with single H1 and trailing back link without tabs or QaPanel', async () => {
    const wrapper = await mountPage();
    expect(wrapper.find('.ui-page-header-shell').exists()).toBe(true);
    expect(wrapper.find('.ui-page-header-shell .ui-page-header').exists()).toBe(true);
    const shell = wrapper.get('.ui-page-header-shell');

    const h1s = wrapper.findAll('h1');
    expect(h1s).toHaveLength(1);
    expect(h1s[0].text()).toBe('资料库');

    const iconBox = shell.get('.ui-page-header-icon');
    expect(iconBox.attributes('aria-hidden')).toBe('true');
    expect(iconBox.find('svg').attributes('width')).toBe('18');
    expect(iconBox.find('svg').attributes('height')).toBe('18');

    expect(wrapper.findComponent(UiTabs).exists()).toBe(false);
    expect(wrapper.find('[data-testid="library-tabs"]').exists()).toBe(false);
    expect(wrapper.text()).not.toContain('智能问答');
    expect(wrapper.text()).not.toContain('资料管理');
    expect(wrapper.findComponent(LibraryPanel).exists()).toBe(true);

    const main = shell.get('.ui-page-header-main');
    const back = main.get('.ui-back-link');
    expect(back.attributes('href')).toBe('/');
    expect(back.text()).toContain('返回');
    const mainChildren = Array.from(main.element.children);
    expect(mainChildren.at(-1)).toBe(back.element);
  });

  it('passes ?q= query to LibraryPanel initialSearch without qa tab routing', async () => {
    await router.push({ path: '/library', query: { q: '确认单' } });
    const wrapper = await mountPage();
    expect(wrapper.findComponent(LibraryPanel).props('initialSearch')).toBe('确认单');
    expect(wrapper.findComponent(UiTabs).exists()).toBe(false);
    expect(wrapper.get('.ui-back-link').element.tagName).toBe('A');
    expect(wrapper.findComponent(UiPageHeader).exists()).toBe(true);
  });
});
