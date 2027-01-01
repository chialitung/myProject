import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { flushPromises, mount } from '@vue/test-utils';
import { createPinia } from 'pinia';
import { afterEach, describe, expect, it } from 'vitest';
import { createMemoryHistory, createRouter } from 'vue-router';
import * as paletteLogic from '../../layout/commandPaletteLogic';
import SidebarNav from '../../../features/shell/SidebarNav.vue';
import TopContextBar from '../../../features/shell/TopContextBar.vue';
import NotFoundPage from '../../../pages/NotFoundPage.vue';
import UiBackLink from '../UiBackLink.vue';
import UiPageHeader from '../UiPageHeader.vue';

const CANONICAL_NAMES: Record<string, string> = {
  '/': '项目进展总览',
  '/board': '工作看板',
  '/requirements': '需求管理',
  '/reports': '周报中心',
  '/settings': '配置中心',
};

const mounted: Array<{ unmount: () => void }> = [];

function track<T extends { unmount: () => void }>(wrapper: T): T {
  mounted.push(wrapper);
  return wrapper;
}

afterEach(() => {
  while (mounted.length) mounted.pop()?.unmount();
});

async function makeRouter(initial = '/') {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: { template: '<div>home</div>' } },
      { path: '/board', component: { template: '<div>board</div>' } },
      { path: '/gantt', component: { template: '<div>gantt</div>' } },
      { path: '/settings', component: { template: '<div>settings</div>' } },
      { path: '/:pathMatch(.*)*', component: NotFoundPage },
    ],
  });
  await router.push(initial);
  await router.isReady();
  return router;
}

describe('S-06 page name single source', () => {
  it('exports canonical PAGE_NAMES map and derives labels from it', () => {
    expect(paletteLogic.PAGE_NAMES).toEqual(CANONICAL_NAMES);
    expect(paletteLogic.pageNameFor('/')).toBe('项目进展总览');
    expect(paletteLogic.pageNameFor('/settings?tab=knowledge')).toBe('配置中心');
    expect(paletteLogic.backLabelFor('/')).toBe('返回');
    expect(paletteLogic.backLabelFor('/board')).toBe('返回工作看板');
  });

  it('derives sidebar, top bar and command palette `/` labels from PAGE_NAMES', async () => {
    expect(paletteLogic.VIEW_ACTIONS.find((v) => v.path === '/')?.label).toBe('项目进展总览');
    expect(paletteLogic.quickActions().find((i) => i.path === '/')?.label).toBe('项目进展总览');

    const router = await makeRouter('/board');
    const pinia = createPinia();
    const sidebar = track(mount(SidebarNav, {
      props: { collapsed: false },
      global: { plugins: [router, pinia] },
    }));
    const homeLink = sidebar.find('.sidebar-bottom a[href="/"]');
    expect(homeLink.exists()).toBe(true);
    expect(homeLink.find('.nav-label').text()).toBe(CANONICAL_NAMES['/']);
    expect(homeLink.attributes('aria-label')).toBe(CANONICAL_NAMES['/']);
    expect(sidebar.text()).not.toContain('首页看板');

    const topRouter = await makeRouter('/gantt');
    const topBar = track(mount(TopContextBar, {
      global: { plugins: [topRouter, createPinia()], stubs: { SavedViewsBar: true } },
    }));
    const segments = topBar.findAll('.view-segments a.segment-btn');
    const homeSegment = segments.find((s) => s.attributes('href')?.split('?')[0] === '/');
    expect(homeSegment?.text()).toBe(CANONICAL_NAMES['/']);
    expect(segments.map((s) => s.text())).not.toContain('总览');
    expect(segments.map((s) => s.text())).not.toContain('首页看板');
  });
});

describe('S-06b UiBackLink and UiPageHeader label generation', () => {
  it('UiBackLink no longer hardcodes 返回项目看板 in source', () => {
    const source = readFileSync(resolve(process.cwd(), 'src/components/ui/UiBackLink.vue'), 'utf-8');
    expect(source).not.toContain('返回项目看板');
  });

  it('UiBackLink renders 返回 for `/`, 返回{目标页面规范名} for other `to` and supports label override', async () => {
    const router = await makeRouter('/board');
    const wrapper = track(mount(UiBackLink, { global: { plugins: [router] } }));
    expect(wrapper.find('a').attributes('href')).toBe('/');
    expect(wrapper.text()).toBe('返回');

    await wrapper.setProps({ to: '/board' });
    expect(wrapper.find('a').attributes('href')).toBe('/board');
    expect(wrapper.text()).toBe('返回工作看板');

    await wrapper.setProps({ to: '/settings?tab=knowledge' });
    expect(wrapper.text()).toBe('返回配置中心');

    await wrapper.setProps({ to: '/board', label: '需求管理' });
    expect(wrapper.find('a').attributes('href')).toBe('/board');
    expect(wrapper.text()).toBe('返回需求管理');
  });

  it('UiPageHeader forwards backTo and optional backLabel to UiBackLink', async () => {
    const router = await makeRouter('/board');
    const header = track(mount(UiPageHeader, {
      props: { title: '工作看板' },
      global: { plugins: [router] },
    }));
    const back = header.find('.ui-back-link');
    expect(back.attributes('href')).toBe('/');
    expect(back.text()).toBe('返回');
    expect(Array.from(header.find('.ui-page-header-main').element.children).pop()).toBe(back.element);

    await header.setProps({ backTo: '/board' });
    expect(header.find('.ui-back-link').attributes('href')).toBe('/board');
    expect(header.find('.ui-back-link').text()).toBe('返回工作看板');

    await header.setProps({ backLabel: '项目进展总览' });
    expect(header.find('.ui-back-link').text()).toBe('返回项目进展总览');

    await header.setProps({ showBack: false });
    expect(header.find('.ui-back-link').exists()).toBe(false);
  });
});

describe('S-06c NotFoundPage real link navigation', () => {
  it('renders an anchor with 返回 to / and supports browser history back', async () => {
    const router = await makeRouter('/no-such-page');
    const wrapper = track(mount(NotFoundPage, { global: { plugins: [router] } }));
    expect(wrapper.text()).toContain('页面不存在');
    expect(wrapper.text()).not.toContain('返回工作台');
    const link = wrapper.find('a.ui-back-link');
    expect(link.exists()).toBe(true);
    expect(link.element.tagName).toBe('A');
    expect(link.attributes('href')).toBe('/');
    expect(link.text()).toBe('返回');
    expect(link.find('svg').exists()).toBe(true);

    await link.trigger('click');
    await flushPromises();
    expect(router.currentRoute.value.path).toBe('/');

    router.back();
    await flushPromises();
    expect(router.currentRoute.value.path).toBe('/no-such-page');
  });
});
