import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils';
import { createPinia, setActivePinia, type Pinia } from 'pinia';
import { createMemoryHistory, createRouter, type Router } from 'vue-router';
import { ApiError, apiClient } from '../../api/client';
import { vSafeHtml } from '../../directives/safeHtml';
import { useHomeBoardStore } from '../../stores/homeBoard';
import V1HomePage from '../V1HomePage.vue';
import V1Gantt from '../../features/home-v1/V1Gantt.vue';
import V1RecordEditor from '../../features/home-v1/V1RecordEditor.vue';

const MdFieldStub = {
  name: 'V1MdField',
  props: ['modelValue', 'label'],
  emits: ['update:modelValue'],
  template: '<input class="md-stub" :value="modelValue" @input="$emit(\'update:modelValue\', $event.target.value)" />',
};

function seedBoard() {
  return {
    today: '2026-12-24',
    project: { id: 1, name: '项目' },
    modules: [{ id: 1, name: '研发模块', orderNo: 0 }],
    stages: [{ id: 11, moduleId: 1, seq: 1, stageKey: 'dev', name: '开发', status: 'doing' }],
    tasks: [
      { id: 1, moduleId: 1, stageId: 11, title: '父工作项', detail: '父详情', status: 'todo', owner: '张三', dueDate: '2026-12-28', progress: [] },
      { id: 2, moduleId: 1, stageId: 11, title: '子工作项', detail: '子详情', status: 'todo', owner: '李四', dueDate: '2026-12-28', progress: [] },
    ],
    risks: [{ id: 1, moduleId: 1, stageId: 11, title: '风险标题', desc: '风险描述', status: 'open', owner: '王五' }],
    agenda: [{ id: 1, moduleId: 1, type: 'report', title: '事项标题', detail: '事项详情', status: 'open', owner: '赵六' }],
    recordLinks: [],
    stakeholders: [],
  };
}

describe('首页 V1HomePage 保存成功后关闭对应抽屉', () => {
  let pinia: Pinia;
  let router: Router;
  let wrapper: VueWrapper | null = null;
  let board: ReturnType<typeof seedBoard>;

  async function mountHome(initialPath = '/') {
    router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/', component: V1HomePage }],
    });
    await router.push(initialPath);
    await router.isReady();
    wrapper = mount(V1HomePage, {
      attachTo: document.body,
      global: {
        plugins: [pinia, router],
        directives: { 'safe-html': vSafeHtml },
        stubs: {
          V1MdField: MdFieldStub,
          V1Gantt: { template: '<div />' },
          V1RecordListView: { template: '<div />' },
          V1StageEditor: { template: '<div />' },
          MaterialStudio: { template: '<div />' },
          FieldAiReviewDialog: { template: '<div />' },
        },
      },
    });
    await flushPromises();
    return wrapper;
  }

  async function clickEdit(scope: ParentNode = document) {
    (scope.querySelector('[data-ws-edit]') as HTMLButtonElement).click();
    await flushPromises();
  }

  beforeEach(() => {
    localStorage.clear();
    board = seedBoard();
    pinia = createPinia();
    setActivePinia(pinia);
    const store = useHomeBoardStore();
    store.startRealtime = () => undefined;
    store.stopRealtime = () => undefined;

    vi.spyOn(apiClient, 'get').mockImplementation(async (path: string) => ({
      data: path === '/home-board' ? board : path === '/session' ? { revision: 1 } : { progress: [] },
      revision: 1,
      etag: null,
      meta: { etag: null, revision: 1, headers: new Headers() },
    }) as never);
    vi.spyOn(apiClient, 'post').mockImplementation(async (path: string, body?: unknown) => {
      const kind = (body as { kind?: string })?.kind || 'task';
      return {
        data: { id: 99, kind, ...(body as { data?: object })?.data },
        revision: 2, etag: null, meta: { etag: null, revision: 2, headers: new Headers() },
      } as never;
    });
    vi.spyOn(apiClient, 'patch').mockImplementation(async (path: string, body?: unknown) => {
      const changes = (body as { changes?: Record<string, unknown> })?.changes || {};
      return {
        data: { item: { id: 1, ...changes, progress: [] } },
        revision: 2, etag: null, meta: { etag: null, revision: 2, headers: new Headers() },
      } as never;
    });
  });

  afterEach(() => {
    wrapper?.unmount();
    wrapper = null;
    document.body.innerHTML = '';
    document.body.style.overflow = '';
  });

  it.each([
    ['task', 1, '#tk-title', '任务已改'],
    ['risk', 1, '#rk-title', '风险已改'],
    ['agenda', 1, '#ag-title', '事项已改'],
  ] as const)('首页编辑 %s 保存成功后关闭抽屉并清除 rec', async (kind, id, selector, nextTitle) => {
    const w = await mountHome(`/?rec=${kind}:${id}`);
    await clickEdit();
    const titleInput = document.querySelector<HTMLInputElement>(selector);
    expect(titleInput).toBeTruthy();
    titleInput!.value = nextTitle;
    titleInput?.dispatchEvent(new Event('input', { bubbles: true }));
    await w.vm.$nextTick();

    (document.querySelector('[data-ws-save]') as HTMLButtonElement).click();
    await flushPromises();

    expect(apiClient.patch).toHaveBeenCalledTimes(1);
    expect(document.querySelectorAll('.ws-page')).toHaveLength(0);
    expect(document.getElementById('workspace')?.classList.contains('open')).toBe(false);
    expect(router.currentRoute.value.query.rec).toBeUndefined();
  });

  it.each([
    ['task', '#kw-add', '#tk-title', '#tk-detail'],
    ['risk', '#risk-add', '#rk-title', '#rk-desc'],
    ['agenda', '#agenda-add', '#ag-title', '#ag-detail'],
  ] as const)('首页新建 %s 保存成功后直接关闭抽屉而不转成编辑抽屉', async (_kind, addBtn, titleSel, bodySel) => {
    const w = await mountHome('/');
    (document.querySelector(addBtn) as HTMLButtonElement).click();
    await w.vm.$nextTick();

    for (const sel of [titleSel, bodySel]) {
      const el = document.querySelector<HTMLInputElement>(sel)!;
      el.value = '新建内容草稿';
      el.dispatchEvent(new Event('input', { bubbles: true }));
    }
    if (_kind === 'task') {
      const mod = document.querySelector<HTMLSelectElement>('#tk-module')!;
      mod.value = '1';
      mod.dispatchEvent(new Event('change', { bubbles: true }));
      await w.vm.$nextTick();
      const stg = document.querySelector<HTMLSelectElement>('#tk-stage')!;
      stg.value = '11';
      stg.dispatchEvent(new Event('change', { bubbles: true }));
      const due = document.querySelector<HTMLInputElement>('#tk-due')!;
      due.value = '2026-12-28';
      due.dispatchEvent(new Event('input', { bubbles: true }));
      const owner = document.querySelector<HTMLInputElement>('#tk-owner')!;
      owner.value = '张三';
      owner.dispatchEvent(new Event('input', { bubbles: true }));
    }
    await w.vm.$nextTick();

    (document.querySelector('[data-ws-save]') as HTMLButtonElement).click();
    await flushPromises();

    expect(apiClient.post).toHaveBeenCalledTimes(1);
    expect(document.querySelectorAll('.ws-page')).toHaveLength(0);
    expect(document.getElementById('workspace')?.classList.contains('open')).toBe(false);
    expect(router.currentRoute.value.query.rec).toBeUndefined();
  });

  it('子记录抽屉保存成功只关闭子抽屉并保留父抽屉，URL rec 回到父记录', async () => {
    const w = await mountHome('/?rec=task:1');
    const editors = w.findAllComponents(V1RecordEditor);
    expect(editors).toHaveLength(1);
    editors[0]!.vm.$emit('open-record', 'task', 2);
    await flushPromises();
    expect(w.findAllComponents(V1RecordEditor)).toHaveLength(2);
    expect(router.currentRoute.value.query.rec).toBe('task:2');

    await clickEdit(document.querySelector('.ws-page.is-child')!);
    const childTitle = document.querySelector<HTMLInputElement>('.ws-page.is-child #tk-title')!;
    childTitle.value = '子工作项已改';
    childTitle.dispatchEvent(new Event('input', { bubbles: true }));
    await w.vm.$nextTick();
    const saveBtns = document.querySelectorAll<HTMLButtonElement>('.ws-page.is-child [data-ws-save]');
    saveBtns[0]!.click();
    await flushPromises();

    expect(document.querySelectorAll('.ws-page')).toHaveLength(1);
    expect(document.querySelector('.ws-page.is-child')).toBeNull();
    expect(document.getElementById('workspace')?.classList.contains('open')).toBe(true);
    expect(document.querySelector('.ws-page [data-read-field="title"] .read-value')?.textContent).toBe('父工作项');
    expect(router.currentRoute.value.query.rec).toBe('task:1');
  });

  it('首页本地校验失败与接口保存失败保留抽屉和输入', async () => {
    const w = await mountHome('/?rec=task:1');
    await clickEdit();
    const title = document.querySelector<HTMLInputElement>('#tk-title')!;
    title.value = '';
    title.dispatchEvent(new Event('input', { bubbles: true }));
    await w.vm.$nextTick();
    (document.querySelector('[data-ws-save]') as HTMLButtonElement).click();
    await flushPromises();
    expect(apiClient.patch).not.toHaveBeenCalled();
    expect(document.getElementById('workspace')?.classList.contains('open')).toBe(true);
    expect(document.querySelector<HTMLInputElement>('#tk-title')?.value).toBe('');

    title.value = '接口失败草稿';
    title.dispatchEvent(new Event('input', { bubbles: true }));
    await w.vm.$nextTick();
    vi.mocked(apiClient.patch).mockRejectedValueOnce(new ApiError(500, 'server_error', '服务端保存失败'));
    (document.querySelector('[data-ws-save]') as HTMLButtonElement).click();
    await flushPromises();

    expect(document.getElementById('workspace')?.classList.contains('open')).toBe(true);
    expect(document.querySelector('.error-summary')?.textContent).toContain('服务端保存失败');
    expect(document.querySelector<HTMLInputElement>('#tk-title')?.value).toBe('接口失败草稿');
  });

  it('首页前置依赖未完成 409 阻塞先保留抽屉，确认仍然完成后保存成功才关闭', async () => {
    vi.mocked(apiClient.patch).mockRejectedValueOnce(
      new ApiError(409, 'unfinished_dependencies', '仍有未完成依赖', { pending: ['task:9'] }),
    );
    await mountHome('/?rec=task:1');
    await clickEdit();
    const statusDone = document.querySelector<HTMLButtonElement>('[data-seg="tk-status"] [data-val="done"]')!;
    statusDone.click();
    const resultInput = document.querySelector<HTMLInputElement>('#tk-result')!;
    resultInput.value = '已完成';
    resultInput.dispatchEvent(new Event('input', { bubbles: true }));
    await flushPromises();

    (document.querySelector('[data-ws-save]') as HTMLButtonElement).click();
    await flushPromises();

    expect(document.getElementById('workspace')?.classList.contains('open')).toBe(true);
    expect(document.getElementById('dep-dialog')?.hasAttribute('open')).toBe(true);

    (document.querySelector('#dep-dialog .btn.primary') as HTMLButtonElement).click();
    await flushPromises();

    expect(apiClient.patch).toHaveBeenCalledTimes(2);
    expect(document.querySelectorAll('.ws-page')).toHaveLength(0);
    expect(document.getElementById('workspace')?.classList.contains('open')).toBe(false);
  });

  it('三栏显示未完结记录、按日期升序、逾期标签统一且风险直接展开', async () => {
    localStorage.setItem('tm-board-preferences', JSON.stringify({ workScope: 'late', agendaOrder: 'due' }));
    (board.tasks as unknown as Record<string, unknown>[]).push(
      { id: 3, moduleId: 1, stageId: 11, title: '远期工作', status: 'todo', dueDate: '2027-02-01' },
      { id: 4, moduleId: 1, stageId: 11, title: '无日期工作', status: 'doing' },
      { id: 5, moduleId: 1, stageId: 11, title: '逾期工作', status: 'todo', dueDate: '2026-12-22' },
      { id: 6, moduleId: 1, stageId: 11, title: '已完成工作', status: 'done', dueDate: '2026-12-20' },
    );
    const longDesc = '这是一段非常详细的风险跟进说明，用于验证长描述默认完整展开且没有展开收起交互按钮。';
    (board.risks as unknown as Record<string, unknown>[]).push(
      { id: 2, moduleId: 1, stageId: 11, title: '跟进中风险', desc: longDesc, status: 'doing', due: '2026-12-23' },
      { id: 3, moduleId: 1, stageId: 11, title: '已解决风险不应出现', desc: '', status: 'resolved', due: '2026-12-20' },
      { id: 4, moduleId: 1, stageId: 11, title: '已忽略风险不应出现', desc: '', status: 'ignored', due: '2026-12-20' },
    );
    (board.agenda as unknown as Record<string, unknown>[]).push(
      { id: 2, moduleId: 1, type: 'communicate', title: '逾期沟通', status: 'doing', dueDate: '2026-12-21' },
      { id: 3, moduleId: 1, type: 'report', title: '已完成事项', status: 'done', dueDate: '2026-12-19' },
    );

    await mountHome('/');

    expect(document.getElementById('kw-title')?.textContent).toBe('工作');
    for (const sel of ['#kw-period', '#risk-period', '#agenda-priority', '#agenda-count', '#kw-note', '.below-grid .panel-head-filter', '.below-grid .panel-count']) {
      expect(document.querySelector(sel), sel).toBeNull();
    }
    for (const sel of ['#kw-all', '#kw-add', '#risk-all', '#risk-add', '#agenda-all', '#agenda-add']) {
      expect(document.querySelector(sel), sel).not.toBeNull();
    }

    const ids = (listSel: string, attr: string) =>
      Array.from(document.querySelectorAll(`${listSel} .mini-row`)).map((el) => el.getAttribute(attr));

    expect(ids('#keywork-list', 'data-task')).toEqual(['5', '1', '2', '3', '4']);
    expect(ids('#risk-list', 'data-risk')).toEqual(['2', '1']);
    expect(ids('#agenda-list', 'data-agenda')).toEqual(['2', '1']);

    for (const listSel of ['#keywork-list', '#risk-list', '#agenda-list']) {
      for (const row of document.querySelectorAll(`${listSel} .mini-row`)) {
        expect(row.children.length).toBe(3);
        expect(row.children[0]?.classList.contains('mini-tag')).toBe(true);
        expect(row.children[1]?.classList.contains('mini-main')).toBe(true);
        expect(row.children[2]?.classList.contains('mini-date')).toBe(true);
        expect(row.querySelector('.mini-date small')).toBeNull();
        expect(row.querySelector('.mini-date')?.classList.contains('late')).toBe(false);
      }
    }

    const kwDates = Array.from(document.querySelectorAll('#keywork-list .mini-date')).map((el) => el.textContent);
    expect(kwDates).toEqual(['2026-12-22', '2026-12-28', '2026-12-28', '2027-02-01', '未定']);

    const lateTask = document.querySelector('[data-task="5"]')!;
    expect(lateTask.querySelector('.task-alert')?.textContent).toContain('已逾期');
    expect(document.querySelector('[data-task="3"] .task-alert')).toBeNull();

    const riskList = document.getElementById('risk-list')!;
    expect(riskList.querySelectorAll('details, summary')).toHaveLength(0);
    const doingRisk = document.querySelector('[data-risk="2"]')!;
    expect(doingRisk.querySelector('.mini-tag')?.textContent).toBe('进行中');
    expect(doingRisk.querySelector('.risk-description')?.textContent).toContain('交互按钮');
    expect(doingRisk.querySelector('.task-alert')?.textContent).toContain('已逾期');
    expect(doingRisk.querySelector('.mini-date')?.textContent).toBe('2026-12-23');
    expect(document.querySelector('[data-risk="1"] .mini-date')?.textContent).toBe('未定');
    expect(document.querySelector('[data-risk="1"] .mini-tag')?.textContent).toBe('待解决');

    const lateAgenda = document.querySelector('[data-agenda="2"]')!;
    expect(lateAgenda.querySelector('.task-alert')?.textContent).toContain('已逾期');
    expect(lateAgenda.querySelector('.mini-date')?.textContent).toBe('2026-12-21');
    expect(document.body.textContent).not.toContain('已解决风险不应出现');
  });

  describe('管理模块抽屉内联重命名', () => {
    async function openModuleDialog() {
      const w = await mountHome('/');
      w.findComponent(V1Gantt).vm.$emit('manage-modules');
      await w.vm.$nextTick();
      const row = document.querySelector<HTMLElement>('[data-module-row="1"]')!;
      const input = row.querySelector<HTMLInputElement>('.module-rename-input')!;
      return { w, row, input };
    }

    async function typeDraft(w: VueWrapper, input: HTMLInputElement, value: string) {
      input.value = value;
      input.dispatchEvent(new Event('input', { bubbles: true }));
      await w.vm.$nextTick();
    }

    it('仅在草稿 trim 非空且不同于当前名称时显示保存和清除图标，无文字重命名按钮', async () => {
      const { w, row, input } = await openModuleDialog();
      const saveBtn = () => row.querySelector<HTMLButtonElement>('.module-rename-btn.save');
      const clearBtn = () => row.querySelector<HTMLButtonElement>('.module-rename-btn.clear');

      expect(row.textContent).not.toContain('重命名');
      expect(saveBtn()).toBeNull();
      expect(clearBtn()).toBeNull();

      for (const value of ['   ', '研发模块']) {
        await typeDraft(w, input, value);
        expect(saveBtn()).toBeNull();
        expect(clearBtn()).toBeNull();
      }

      await typeDraft(w, input, '  研发新名  ');
      expect(saveBtn()).not.toBeNull();
      expect(clearBtn()).not.toBeNull();
      expect(saveBtn()!.getAttribute('aria-label')).toBe('保存名称 研发模块');
      expect(saveBtn()!.title).toBe('保存名称');
      expect(saveBtn()!.querySelector('svg')?.getAttribute('aria-hidden')).toBe('true');
      expect(clearBtn()!.getAttribute('aria-label')).toBe('清除重命名 研发模块');
      expect(clearBtn()!.title).toBe('清除');
      expect(clearBtn()!.querySelector('svg')?.getAttribute('aria-hidden')).toBe('true');
    });

    it('清除按钮把草稿恢复为空并隐藏图标，不发起请求', async () => {
      const { w, row, input } = await openModuleDialog();
      await typeDraft(w, input, '待清除名称');
      expect(row.querySelector('.module-rename-actions')).not.toBeNull();

      row.querySelector<HTMLButtonElement>('.module-rename-btn.clear')!.click();
      await w.vm.$nextTick();

      expect(input.value).toBe('');
      expect(row.querySelector('.module-rename-actions')).toBeNull();
      expect(apiClient.patch).not.toHaveBeenCalled();
    });

    it('保存按钮调用 updateModule 接口并在完成后清空草稿，busy 期间禁用图标按钮', async () => {
      const { w, row, input } = await openModuleDialog();
      await typeDraft(w, input, '  新研发模块  ');

      let resolvePatch!: (value: unknown) => void;
      vi.mocked(apiClient.patch).mockImplementationOnce(() => new Promise((resolve) => { resolvePatch = resolve; }) as never);

      row.querySelector<HTMLButtonElement>('.module-rename-btn.save')!.click();
      await w.vm.$nextTick();

      expect(apiClient.patch).toHaveBeenCalledWith('/modules/1', { changes: { name: '新研发模块' } }, { ifMatch: expect.any(Number) });
      expect(row.querySelector<HTMLButtonElement>('.module-rename-btn.save')?.disabled).toBe(true);
      expect(row.querySelector<HTMLButtonElement>('.module-rename-btn.clear')?.disabled).toBe(true);

      resolvePatch({ data: { item: { id: 1, name: '新研发模块' } }, revision: 2, etag: null, meta: {} });
      await flushPromises();

      expect(input.value).toBe('');
      expect(row.querySelector('.module-rename-actions')).toBeNull();
    });
  });
});
