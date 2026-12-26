import { flushPromises, mount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { createMemoryHistory, createRouter, type Router } from 'vue-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { RecordSummary } from '../../../api/types';
import { useWorkspaceStore } from '../../../stores/workspace';
import KanbanView from '../KanbanView.vue';

const mocks = vi.hoisted(() => ({
  fetchRecords: vi.fn(),
  updateRecord: vi.fn(),
}));

vi.mock('../../../api/modules', async (importOriginal) => {
  const mod = await importOriginal<typeof import('../../../api/modules')>();
  return {
    ...mod,
    fetchRecords: mocks.fetchRecords,
    updateRecord: mocks.updateRecord,
    getWorkspaceRevision: () => 7,
  };
});

function makeCard(id: number, title: string, status: string): RecordSummary {
  return {
    id, kind: 'task', title, status, module_id: 1, module_name: '核心研发',
    stage_id: 11, stage_name: '开发阶段', owner: '林工', revision: 7,
  } as unknown as RecordSummary;
}

const task1 = makeCard(1, '待办工作项甲', 'todo');
const task2 = makeCard(2, '进行中工作项乙', 'doing');

function mediaController(initialCompact = false) {
  let matches = initialCompact;
  const listeners = new Set<(e: { matches: boolean }) => void>();
  const mql = {
    media: '(max-width: 1024px)',
    get matches() { return matches; },
    onchange: null,
    addEventListener: (_type: string, cb: (e: { matches: boolean }) => void) => listeners.add(cb),
    removeEventListener: (_type: string, cb: (e: { matches: boolean }) => void) => listeners.delete(cb),
    addListener() {}, removeListener() {}, dispatchEvent: () => false,
  };
  vi.stubGlobal('matchMedia', vi.fn((query: string) => (query === '(max-width: 1024px)' ? mql : { ...mql, media: query, matches: false })));
  return {
    setCompact(value: boolean) {
      matches = value;
      for (const cb of listeners) cb({ matches: value });
    },
  };
}

async function mountKanban(initialCompact = false) {
  const media = mediaController(initialCompact);
  const pinia = createPinia();
  setActivePinia(pinia);
  const workspace = useWorkspaceStore();
  workspace.modules = [
    { id: 1, name: '核心研发', stages: [{ id: 11, name: '开发阶段' }] },
    { id: 2, name: '交付保障', stages: [{ id: 21, name: '交付阶段' }] },
  ] as never;
  const router: Router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/board', component: KanbanView },
      { path: '/', component: { template: '<div>home</div>' } },
    ],
  });
  await router.push('/board?group=status');
  await router.isReady();
  const wrapper = mount(KanbanView, {
    attachTo: document.body,
    global: { plugins: [pinia, router] },
  });
  await flushPromises();
  return { wrapper, router, media };
}

describe('KanbanView 顶栏、卡片键盘与移动替代', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    mocks.fetchRecords.mockReset();
    mocks.updateRecord.mockReset();
    mocks.fetchRecords.mockImplementation(async (params: { status?: string }) => {
      const items = params.status === 'todo' ? [task1] : params.status === 'doing' ? [task2] : [];
      return { data: { items, page: { has_more: false, next_cursor: null } }, revision: 7 } as never;
    });
    mocks.updateRecord.mockImplementation(async (_kind: string, id: number, changes: Record<string, unknown>) => ({
      data: { item: { ...task1, id, ...changes } },
      revision: 8,
    } as never));
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    document.body.innerHTML = '';
  });

  it('玻璃壳主行 icon/H1/分组/UiBackLink 依次排列，正文工具行在壳外且顺序为类型、搜索、日期/归档、刷新、新建', async () => {
    const { wrapper } = await mountKanban(false);
    try {
      const shell = wrapper.get('header.ui-page-header-shell');
      expect(shell.classes()).not.toContain('ui-page-header');
      const titleRow = shell.get('.kanban-title-row');
      const back = titleRow.find('.ui-back-link.board-back');
      expect(back.exists()).toBe(true);
      expect(back.element.tagName).toBe('A');
      expect(back.attributes('href')).toBe('/');
      expect(back.text()).toBe('返回项目进展总览');
      expect(back.find('svg').attributes('width')).toBe('16');

      const icon = titleRow.find('.ui-page-header-icon');
      expect(icon.exists()).toBe(true);
      expect(icon.attributes('aria-hidden')).toBe('true');
      expect(icon.find('svg').exists()).toBe(true);

      const rowChildren = Array.from(titleRow.element.children);
      expect(rowChildren[0].classList.contains('ui-page-header-icon')).toBe(true);
      expect(rowChildren[1].tagName).toBe('H1');
      expect(rowChildren[rowChildren.length - 1]).toBe(back.element);
      expect(titleRow.element.querySelector('h1.view-title')!.compareDocumentPosition(back.element) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
      expect(titleRow.element.querySelector('.group-switch')!.compareDocumentPosition(back.element) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

      const filtersWrapper = wrapper.get('.kanban-filters');
      expect(shell.element.contains(filtersWrapper.element)).toBe(false);
      expect(wrapper.find('.ui-page-header-toolbar').exists()).toBe(false);
      expect(filtersWrapper.element.parentElement).toBe(wrapper.find('.kanban-view').element);
      const filters = filtersWrapper.element;
      const order = Array.from(filters.children);
      expect(order[0].classList.contains('kind-toggles')).toBe(true);
      expect(order[1].getAttribute('data-testid')).toBe('board-search');
      expect(order[2].classList.contains('date-range-filter')).toBe(true);
      expect(order[3].classList.contains('ui-switch')).toBe(true);
      expect(order[4].getAttribute('data-testid')).toBe('kanban-refresh-btn');
      expect(order[5].getAttribute('data-testid')).toBe('kanban-create-menu');
      expect(wrapper.find('[data-testid="kanban-filter-btn"]').exists()).toBe(false);
    } finally {
      wrapper.unmount();
    }
  });

  it('窄桌面切换到筛选弹层，日期与隐藏归档收进 UiPopover 且搜索、新建保持渲染', async () => {
    const { wrapper, media } = await mountKanban(true);
    try {
      expect(wrapper.find('[data-testid="kanban-filter-btn"]').exists()).toBe(true);
      expect(wrapper.find('.kanban-filters [data-testid="kanban-date-from"]').exists()).toBe(false);
      expect(wrapper.find('[data-testid="board-search"]').isVisible()).toBe(true);
      expect(wrapper.find('[data-testid="kanban-new-btn"]').isVisible()).toBe(true);
      expect(wrapper.find('.ui-back-link.board-back').isVisible()).toBe(true);

      await wrapper.find('[data-testid="kanban-filter-btn"]').trigger('click');
      await flushPromises();
      const panel = document.body.querySelector('.ui-popover-panel') as HTMLElement;
      expect(panel).toBeTruthy();
      expect(panel.querySelector('[data-testid="kanban-date-from"]')).toBeTruthy();
      expect(panel.querySelector('[data-testid="kanban-date-to"]')).toBeTruthy();
      expect(panel.querySelector('.ui-switch')).toBeTruthy();

      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
      await flushPromises();
      expect(document.body.querySelector('.ui-popover-panel')).toBeNull();

      media.setCompact(false);
      await wrapper.vm.$nextTick();
      expect(wrapper.find('.kanban-filters [data-testid="kanban-date-from"]').exists()).toBe(true);
      expect(wrapper.find('[data-testid="kanban-filter-btn"]').exists()).toBe(false);
    } finally {
      wrapper.unmount();
    }
  });

  it('article 不用交互包裹角色，.card-open 原生按钮打开记录并支持键盘激活', async () => {
    const { wrapper, router } = await mountKanban(false);
    try {
      await wrapper.vm.$nextTick();
      const card = wrapper.find('.kanban-card[data-card-key="task:1"]');
      expect(card.exists()).toBe(true);
      expect(card.attributes('role')).toBeUndefined();
      expect(card.attributes('tabindex')).toBe('-1');
      expect(card.attributes('draggable')).toBe('true');

      const openBtn = card.find('button.card-open');
      expect(openBtn.exists()).toBe(true);
      expect(openBtn.attributes('type')).toBe('button');
      expect(openBtn.text()).toContain('待办工作项甲');

      await openBtn.trigger('keydown', { key: 'Enter' });
      await openBtn.trigger('click');
      await flushPromises();
      expect(router.currentRoute.value.query.rec).toBe('task:1');

      await router.replace({ path: '/board', query: { group: 'status' } });
      await flushPromises();
      await openBtn.trigger('keydown', { key: ' ' });
      await openBtn.trigger('click');
      await flushPromises();
      expect(router.currentRoute.value.query.rec).toBe('task:1');
    } finally {
      wrapper.unmount();
    }
  });

  it('“移动到”原生 select 只列当前列以外目标，复用 moveCardTo 并复位 placeholder', async () => {
    const { wrapper } = await mountKanban(false);
    try {
      const card = wrapper.find('.kanban-card[data-card-key="task:1"]');
      const select = card.find('select.card-move-select');
      expect(select.exists()).toBe(true);
      expect(select.element.tagName).toBe('SELECT');
      expect(select.attributes('aria-label')).toContain('移动到');
      const options = select.findAll('option');
      expect(options.map((o) => o.text())).toEqual(['移动到…', '进行中', '已完成']);
      expect(options.map((o) => o.attributes('value'))).toEqual(['', 'doing', 'done']);

      await select.setValue('doing');
      await flushPromises();
      expect(mocks.updateRecord).toHaveBeenCalledWith('task', 1, { status: 'doing' }, { ifMatch: 7 });
      expect((select.element as HTMLSelectElement).value).toBe('');
      expect(wrapper.find('.kanban-card[data-card-key="task:1"]').exists()).toBe(true);
      expect(wrapper.find('[data-column-key="doing"] .kanban-card[data-card-key="task:1"]').exists()).toBe(true);
    } finally {
      wrapper.unmount();
    }
  });
});
