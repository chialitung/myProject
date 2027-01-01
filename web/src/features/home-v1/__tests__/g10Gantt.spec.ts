import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils';
import { createPinia, setActivePinia, type Pinia } from 'pinia';
import { apiClient } from '../../../api/client';
import { useHomeBoardStore } from '../../../stores/homeBoard';
import V1Gantt from '../V1Gantt.vue';
import type { HomeBoardData } from '../../../models/home/types';

function boardFixture(): HomeBoardData {
  return {
    today: '2026-12-10',
    project: { id: 1, name: 'G10排期项目' },
    modules: [
      { id: 1, name: '研发模块甲', orderNo: 1, archived: false },
      { id: 2, name: '交付模块乙', orderNo: 2, archived: false },
    ],
    stages: [],
    tasks: [],
    risks: [{ id: 3, moduleId: 1, stageId: 11, title: '风险保留项', status: 'open' }],
    agenda: [],
    recordLinks: [],
    stakeholders: [],
  };
}

function stageList() {
  return [
    { id: 11, moduleId: 1, seq: 1, stageKey: 'dev', name: '开发实施', status: 'in_progress', planStart: '2026-12-01', planEnd: '2026-12-20', isEstimated: 0, progress: 40 },
    { id: 12, moduleId: 1, seq: 2, stageKey: 'st', name: '系统测试', status: 'not_started', planStart: '2027-01-05', planEnd: '2027-01-25', isEstimated: 1, progress: 0 },
    { id: 21, moduleId: 2, seq: 1, stageKey: 'ui', name: '界面设计', status: 'done', planStart: '2026-11-10', planEnd: '2026-11-28', isEstimated: 0, progress: 100 },
  ];
}

function rawStageRows() {
  return stageList().map((s) => ({
    id: s.id, module_id: s.moduleId, seq: s.seq, stage_key: s.stageKey, name: s.name, status: s.status,
    plan_start: s.planStart, plan_end: s.planEnd, progress: s.progress, is_estimated: s.isEstimated, archived: 0, order_no: s.seq,
  }));
}

describe('V1Gantt G-10 键盘、缩放与分区状态', () => {
  let pinia: Pinia;
  let wrapper: VueWrapper | null = null;

  async function mountGantt() {
    pinia = createPinia();
    setActivePinia(pinia);
    const store = useHomeBoardStore();
    store.board = boardFixture();
    store.ganttStages = stageList();
    store.partitions.core.loaded = true;
    store.partitions.schedule.loaded = true;
    store.loaded = true;

    wrapper = mount(V1Gantt, { attachTo: document.body, global: { plugins: [pinia] } });
    await flushPromises();
    const sc = wrapper.find<HTMLElement>('#gantt-scroll').element;
    Object.defineProperty(sc, 'clientWidth', { configurable: true, value: 1200 });
    return { wrapper, store, sc };
  }

  afterEach(() => {
    wrapper?.unmount();
    wrapper = null;
    document.body.innerHTML = '';
  });

  it('不显示键盘提示文案与排期表入口，方向键平移、加减号缩放、Esc 关闭面板并归还焦点', async () => {
    const { wrapper: w, sc } = await mountGantt();
    const toggle = w.find<HTMLButtonElement>('#gantt-toggle');
    expect(toggle.attributes('aria-label')).toBe('图例与工具');
    expect(toggle.text()).toContain('图例与工具');
    expect(toggle.attributes('aria-expanded')).toBe('false');
    expect(w.find('#gantt-table-toggle').exists()).toBe(false);
    expect(w.find('table.gantt-schedule-table').exists()).toBe(false);

    await toggle.trigger('click');
    expect(toggle.attributes('aria-expanded')).toBe('true');
    const panel = w.find('#gantt-actions');
    expect(panel.isVisible()).toBe(true);
    expect(panel.find('[data-testid="gantt-keyboard-help"]').exists()).toBe(false);
    expect(panel.text()).not.toContain('键盘操作');

    sc.scrollLeft = 400;
    await w.find('#gantt-scroll').trigger('keydown', { key: 'ArrowRight' });
    expect(sc.scrollLeft).toBeGreaterThan(400);
    const afterRight = sc.scrollLeft;
    await w.find('#gantt-scroll').trigger('keydown', { key: 'ArrowLeft' });
    expect(sc.scrollLeft).toBeLessThan(afterRight);

    expect(w.find('#zoom-reset').text()).toContain('100%');
    await w.find('#gantt-scroll').trigger('keydown', { key: '+' });
    await flushPromises();
    expect(w.find('#zoom-reset').text()).toContain('125%');
    await w.find('#gantt-scroll').trigger('keydown', { key: '-' });
    await flushPromises();
    expect(w.find('#zoom-reset').text()).toContain('100%');

    await w.find('#gantt-scroll').trigger('keydown', { key: 'Escape' });
    await flushPromises();
    expect(w.find('#gantt-actions').isVisible()).toBe(false);
    expect(document.activeElement?.id).toBe('gantt-toggle');
  });

  it('缩放按钮具备限幅、重置与中心锚定行为且标签可访问', async () => {
    const { wrapper: w } = await mountGantt();
    await w.find('#gantt-toggle').trigger('click');
    const inBtn = w.find<HTMLButtonElement>('#zoom-in');
    const outBtn = w.find<HTMLButtonElement>('#zoom-out');
    expect(inBtn.attributes('aria-label')).toBe('放大时间轴');
    expect(outBtn.attributes('aria-label')).toBe('缩小时间轴');

    await inBtn.trigger('click');
    await flushPromises();
    expect(w.find('#zoom-reset').text()).toBe('125%');
    await w.find('#zoom-reset').trigger('click');
    await flushPromises();
    expect(w.find('#zoom-reset').text()).toBe('100%');

    for (let i = 0; i < 10; i += 1) {
      if (!(outBtn.element as HTMLButtonElement).disabled) await outBtn.trigger('click');
      await flushPromises();
    }
    expect(outBtn.attributes('disabled')).toBeDefined();
    expect(w.find('#zoom-reset').text()).toBe('60%');

    for (let i = 0; i < 12; i += 1) {
      const btn = w.find<HTMLButtonElement>('#zoom-in');
      if (!btn.element.disabled) await btn.trigger('click');
      await flushPromises();
    }
    expect(w.find<HTMLButtonElement>('#zoom-in').element.disabled).toBe(true);
    expect(w.find('#zoom-reset').text()).toBe('300%');
  });

  it('进行中阶段显示 doing 绿线标识，且逾期与临期优先级高于进行中', async () => {
    const { wrapper: w, store } = await mountGantt();
    store.ganttStages = [
      ...stageList(),
      { id: 13, moduleId: 1, seq: 3, stageKey: 'uat', name: '用户验收', status: 'in_progress', planStart: '2026-12-01', planEnd: '2026-12-12', isEstimated: 0, progress: 20 },
      { id: 14, moduleId: 1, seq: 4, stageKey: 'deploy', name: '部署上线', status: 'in_progress', planStart: '2026-11-01', planEnd: '2026-12-09', isEstimated: 0, progress: 80 },
    ];
    store.expanded.add(1);
    await flushPromises();

    const clsOf = (id: number) => w.get(`.g-row.stg .bar[data-stage="${id}"]`).classes();
    expect(clsOf(11)).toContain('doing');
    expect(clsOf(11)).not.toContain('overdue');
    expect(clsOf(11)).not.toContain('soon');
    expect(clsOf(13)).toContain('soon');
    expect(clsOf(13)).not.toContain('doing');
    expect(clsOf(14)).toContain('overdue');
    expect(clsOf(14)).not.toContain('doing');

    await w.get('#gantt-toggle').trigger('click');
    const legendText = w.get('.gantt-legend').text();
    expect(legendText).toContain('进行中');
  });

  it('阶段条为原生可聚焦 button，aria-label 含模块、阶段、起止日期与状态，点击打开详情', async () => {
    const { wrapper: w, store } = await mountGantt();
    store.expanded.add(1);
    await flushPromises();

    const bar = w.find<HTMLElement>('.g-row.stg .bar[data-stage="11"]');
    expect(bar.element.tagName).toBe('BUTTON');
    expect(bar.attributes('tabindex')).not.toBe('-1');
    const aria = bar.attributes('aria-label') || '';
    for (const part of ['研发模块甲', '开发实施', '2026-12-01', '2026-12-20', '进行中']) expect(aria).toContain(part);
    expect(bar.attributes('title')).toBe('从 2026-12-01 到 2026-12-20，持续 20 天');
    expect(w.find('.g-row.mod .bar[data-stage="11"]').attributes('title')).toBe('从 2026-12-01 到 2026-12-20，持续 20 天');

    await bar.trigger('click');
    expect(w.emitted('open-stage')?.[0]).toEqual([11]);

    const toggle = w.find('button.g-label[data-toggle="1"]');
    expect(toggle.attributes('aria-expanded')).toBe('true');
    expect(toggle.attributes('aria-controls')).toBe('children-1');
  });

  it('排期首次失败显示 role=alert 与独立重试且没有伪造条，重试成功恢复甘特条', async () => {
    const { wrapper: w, store } = await mountGantt();
    store.partitions.schedule.loaded = false;
    store.partitions.schedule.error = '排期接口 500';
    store.partitions.schedule.status = 500;
    store.ganttStages = [];
    await flushPromises();

    const alertBox = w.get('[data-testid="gantt-error"]');
    expect(alertBox.attributes('role')).toBe('alert');
    expect(alertBox.text()).toContain('排期接口 500');
    expect(w.findAll('.bar')).toHaveLength(0);
    expect(w.find('[data-testid="gantt-error-placeholder"]').exists()).toBe(true);

    vi.spyOn(apiClient, 'get').mockResolvedValue({ data: rawStageRows(), revision: 8, etag: null, meta: { etag: null, revision: 8, headers: new Headers() } });
    await w.find<HTMLButtonElement>('#gantt-retry').trigger('click');
    await flushPromises();

    expect(apiClient.get).toHaveBeenCalledWith('/stages');
    expect(w.find('[data-testid="gantt-error"]').exists()).toBe(false);
    expect(w.findAll('.g-row.mod .bar').length).toBe(3);
  });

  it('排期刷新失败保留上次数据并标注上次更新数据，首次加载显示骨架/busy 而非空态', async () => {
    const { wrapper: w, store } = await mountGantt();
    store.partitions.schedule.error = '网络波动导致刷新失败';
    await flushPromises();
    expect(w.findAll('.g-row.mod .bar').length).toBe(3);
    expect(w.get('[data-testid="gantt-error"]').text()).toContain('上次更新数据');

    store.partitions.schedule.loaded = false;
    store.partitions.schedule.error = '';
    store.partitions.schedule.loading = true;
    await flushPromises();
    expect(w.find('[data-testid="gantt-loading"]').exists()).toBe(true);
    expect(w.find('#gantt-scroll').attributes('aria-busy')).toBe('true');
    expect(w.findAll('.bar')).toHaveLength(0);
  });

  it('无模块且加载完成时显示空态与键盘可达的创建入口', async () => {
    const { wrapper: w, store } = await mountGantt();
    store.board = { ...boardFixture(), modules: [] };
    store.ganttStages = [];
    await flushPromises();
    expect(w.find('[data-testid="gantt-empty"]').text()).toContain('尚无模块');
    const btn = w.get('#gantt-add-module');
    expect(btn.element.tagName).toBe('BUTTON');
    await btn.trigger('click');
    expect(w.emitted('manage-modules')).toHaveLength(1);
  });

  it('排期先成功而核心模块元数据未就绪时保持骨架与 busy，不显示假空态', async () => {
    const { wrapper: w, store } = await mountGantt();
    store.board = null;
    store.loaded = false;
    store.partitions.core.loaded = false;
    store.partitions.core.loading = true;
    store.partitions.core.error = '';
    store.partitions.schedule.loaded = true;
    store.partitions.schedule.loading = false;
    store.ganttStages = stageList();
    await flushPromises();

    expect(w.find('[data-testid="gantt-empty"]').exists()).toBe(false);
    expect(w.find('[data-testid="gantt-loading"]').exists()).toBe(true);
    expect(w.find('#gantt-scroll').attributes('aria-busy')).toBe('true');
    expect(w.text()).not.toContain('暂无模块');

    store.board = boardFixture();
    store.partitions.core.loaded = true;
    store.partitions.core.loading = false;
    store.loaded = true;
    await flushPromises();
    expect(w.findAll('.g-row.mod')).toHaveLength(2);
    expect(w.find('#gantt-scroll').attributes('aria-busy')).toBe('false');

    store.board = null;
    store.partitions.core.loaded = false;
    store.partitions.core.error = '核心元数据 500';
    await flushPromises();
    expect(w.find('[data-testid="gantt-module-error"]').exists()).toBe(true);
    expect(w.find('[data-testid="gantt-empty"]').exists()).toBe(false);
  });

  it('今天标记线独立于负层级网格层且排在行之后，保证悬停底色不遮挡虚线', async () => {
    const { wrapper: w } = await mountGantt();
    const root = w.find<HTMLElement>('#gantt').element;
    const todayLine = root.querySelector<HTMLElement>('.today-line');
    expect(todayLine).not.toBeNull();
    expect(todayLine!.parentElement).toBe(root);
    expect(root.querySelector('.grid-overlay .today-line')).toBeNull();
    const rows = Array.from(root.querySelectorAll('.g-row.mod'));
    expect(rows.length).toBeGreaterThan(0);
    for (const row of rows) {
      expect(row.compareDocumentPosition(todayLine!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    }
  });
});
