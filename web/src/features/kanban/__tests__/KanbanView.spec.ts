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

function makeDataTransfer() {
  const data: Record<string, string> = {};
  return {
    effectAllowed: '',
    dropEffect: '',
    setData: vi.fn((type: string, value: string) => { data[type] = value; }),
    getData: vi.fn((type: string) => data[type] || ''),
  };
}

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
    mocks.fetchRecords.mockImplementation(async (params: { status?: string; module_id?: number }) => {
      const items = params.module_id === 1 ? [task1, task2] : params.status === 'todo' ? [task1] : params.status === 'doing' ? [task2] : [];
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
      expect(back.text()).toBe('返回');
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

  it('类型标签拆分为工作/风险/汇报/沟通/决策，单选切换并按子类查询', async () => {
    const { wrapper } = await mountKanban(false);
    try {
      const tabs = wrapper.findAll('.kind-toggles [role="tab"]');
      expect(tabs.map((t) => t.text())).toEqual(['工作', '风险', '汇报', '沟通', '决策']);
      expect(tabs[0].attributes('aria-selected')).toBe('true');
      expect(wrapper.get('.kind-badge').text()).toBe('工作');

      mocks.fetchRecords.mockClear();
      await wrapper.get('[data-tab="report"]').trigger('click');
      await flushPromises();
      expect(wrapper.get('[data-tab="report"]').attributes('aria-selected')).toBe('true');
      expect(wrapper.get('[data-tab="task"]').attributes('aria-selected')).toBe('false');
      const reportCalls = mocks.fetchRecords.mock.calls.map((c) => c[0]);
      expect(reportCalls.length).toBeGreaterThan(0);
      for (const p of reportCalls) {
        expect(p).toMatchObject({ kind: 'agenda', agenda_type: 'report' });
      }

      await wrapper.get('[data-tab="report"]').trigger('keydown', { key: 'ArrowRight' });
      await flushPromises();
      expect(wrapper.get('[data-tab="communicate"]').attributes('aria-selected')).toBe('true');
      expect(mocks.fetchRecords.mock.calls.at(-1)?.[0]).toMatchObject({ kind: 'agenda', agenda_type: 'communicate' });

      await wrapper.get('[data-tab="risk"]').trigger('click');
      await flushPromises();
      expect(mocks.fetchRecords.mock.calls.at(-1)?.[0].kind).toBe('risk');
      expect(mocks.fetchRecords.mock.calls.at(-1)?.[0].agenda_type).toBeUndefined();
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

  it('卡片在两种分组下按模块到阶段顺序显示归属', async () => {
    const { wrapper, router } = await mountKanban(false);
    try {
      const expectContext = () => {
        const card = wrapper.get('.kanban-card[data-card-key="task:1"]');
        const context = card.get('.card-context');
        expect(context.find('.card-module').text()).toBe('核心研发');
        expect(context.find('.card-stage').text()).toBe('开发阶段');
        const hierarchy = Array.from(context.element.querySelectorAll('.card-module, .card-stage'));
        expect(hierarchy.map((el) => el.textContent)).toEqual(['核心研发', '开发阶段']);
        expect(card.find('.card-bottom .card-stage').exists()).toBe(false);
        expect(card.get('button.card-open').text()).toContain('核心研发');
      };

      expectContext();
      await router.replace({ path: '/board', query: { group: 'module' } });
      await flushPromises();
      expectContext();
    } finally {
      wrapper.unmount();
    }
  });

  it('模块缺失时显示未分配模块', async () => {
    mocks.fetchRecords.mockImplementation(async (params: { status?: string }) => ({
      data: { items: params.status === 'todo' ? [{ ...task1, module_name: '' }] : [], page: { has_more: false, next_cursor: null } },
      revision: 7,
    } as never));
    const { wrapper } = await mountKanban(false);
    try {
      const card = wrapper.get('.kanban-card[data-card-key="task:1"]');
      expect(card.get('.card-module').text()).toBe('未分配模块');
      expect(card.get('.card-stage').text()).toBe('开发阶段');
    } finally {
      wrapper.unmount();
    }
  });

  it('卡片不提供“移动到”控件，拖拽移动复用业务校验', async () => {
    const { wrapper } = await mountKanban(false);
    try {
      const card = wrapper.get('.kanban-card[data-card-key="task:1"]');
      expect(card.find('.card-move-select').exists()).toBe(false);
      expect(card.text()).not.toContain('移动到');
      const dataTransfer = makeDataTransfer();

      await card.trigger('dragstart', { dataTransfer });
      await wrapper.get('[data-column-key="doing"] .kanban-drop-zone').trigger('drop', { dataTransfer });
      await flushPromises();
      expect(dataTransfer.setData).toHaveBeenCalledWith('text/plain', 'task:1');
      expect(mocks.updateRecord).toHaveBeenCalledWith('task', 1, { status: 'doing' }, { ifMatch: 7 });
      expect(wrapper.find('[data-column-key="doing"] .kanban-card[data-card-key="task:1"]').exists()).toBe(true);
    } finally {
      wrapper.unmount();
    }
  });

  it('模块分组拖拽先选择目标阶段，取消时不写入', async () => {
    const { wrapper, router } = await mountKanban(false);
    try {
      await router.replace({ path: '/board', query: { group: 'module' } });
      await flushPromises();
      const card = wrapper.get('.kanban-card[data-card-key="task:1"]');
      const dataTransfer = makeDataTransfer();
      await card.trigger('dragstart', { dataTransfer });
      await wrapper.get('[data-column-key="2"] .kanban-drop-zone').trigger('drop', { dataTransfer });
      await flushPromises();

      expect(document.body.querySelector('[data-testid="stage-pick-select"]')).not.toBeNull();
      expect(mocks.updateRecord).not.toHaveBeenCalled();
      const cancel = Array.from(document.body.querySelectorAll('button')).find((button) => button.textContent === '取消');
      expect(cancel).toBeDefined();
      cancel!.click();
      await flushPromises();
      expect(mocks.updateRecord).not.toHaveBeenCalled();
      expect(wrapper.find('[data-column-key="1"] .kanban-card[data-card-key="task:1"]').exists()).toBe(true);
    } finally {
      wrapper.unmount();
    }
  });

  it('拖拽写入失败时回滚卡片并显示错误', async () => {
    mocks.updateRecord.mockRejectedValueOnce(new Error('写入失败'));
    const { wrapper } = await mountKanban(false);
    try {
      const card = wrapper.get('.kanban-card[data-card-key="task:1"]');
      const dataTransfer = makeDataTransfer();
      await card.trigger('dragstart', { dataTransfer });
      await wrapper.get('[data-column-key="doing"] .kanban-drop-zone').trigger('drop', { dataTransfer });
      await flushPromises();

      expect(wrapper.find('[data-column-key="todo"] .kanban-card[data-card-key="task:1"]').exists()).toBe(true);
      expect(wrapper.find('[data-column-key="doing"] .kanban-card[data-card-key="task:1"]').exists()).toBe(false);
      expect(wrapper.get('.card-inline-error[role="alert"]').text()).toContain('写入失败');
    } finally {
      wrapper.unmount();
    }
  });
});
