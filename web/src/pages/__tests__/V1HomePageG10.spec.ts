import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils';
import { createPinia, setActivePinia, type Pinia } from 'pinia';
import { createMemoryHistory, createRouter, type Router } from 'vue-router';
import { ApiError, apiClient } from '../../api/client';
import { vSafeHtml } from '../../directives/safeHtml';
import { useHomeBoardStore } from '../../stores/homeBoard';
import V1HomePage from '../V1HomePage.vue';
import type { HomeBoardData } from '../../features/home-v1/types';

const MdFieldStub = {
  name: 'V1MdField',
  props: ['modelValue', 'label'],
  emits: ['update:modelValue'],
  template: '<input class="md-stub" :value="modelValue" @input="$emit(\'update:modelValue\', $event.target.value)" />',
};

function boardFixture(empty = false): HomeBoardData {
  return {
    today: '2026-12-10',
    project: { id: 1, name: '状态矩阵项目' },
    modules: empty ? [] : [{ id: 1, name: '核心模块', orderNo: 1, archived: false }],
    stages: empty ? [] : [
      { id: 11, moduleId: 1, seq: 1, stageKey: 'dev', name: '开发实施', status: 'in_progress', planStart: '2026-12-01', planEnd: '2026-12-20' },
      { id: 12, moduleId: 1, seq: 2, stageKey: 'st', name: '逾期阶段', status: 'in_progress', planStart: '2026-11-20', planEnd: '2026-12-05' },
    ],
    tasks: empty ? [] : [{ id: 1, moduleId: 1, stageId: 11, title: '现有工作项', status: 'todo', owner: '张三', dueDate: '2026-12-12', progress: [] }],
    risks: empty ? [] : [{ id: 2, moduleId: 1, stageId: 11, title: '现有风险', status: 'open', owner: '王五' }],
    agenda: empty ? [] : [{ id: 3, moduleId: 1, type: 'report', title: '现有事项', status: 'open', owner: '赵六' }],
    recordLinks: [],
    stakeholders: [],
  };
}

function rawStagesFor(b: HomeBoardData) {
  return b.stages.map((s) => ({
    id: s.id, module_id: s.moduleId, seq: s.seq, stage_key: s.stageKey, name: s.name, status: s.status,
    plan_start: s.planStart, plan_end: s.planEnd, is_estimated: 0, progress: 0, archived: 0, order_no: s.seq,
  }));
}

function ok<T>(data: T, rev = 5) {
  return { data, revision: rev, etag: null, meta: { etag: null, revision: rev, headers: new Headers() } };
}

describe('V1HomePage G-10 页面状态矩阵', () => {
  let pinia: Pinia;
  let router: Router;
  let wrapper: VueWrapper | null = null;

  async function mountHome(opts: { rec?: string; stubGantt?: boolean } = {}) {
    router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/', component: V1HomePage }],
    });
    await router.push(opts.rec ? `/?rec=${opts.rec}` : '/');
    await router.isReady();

    const store = useHomeBoardStore();
    store.startRealtime = () => undefined;
    store.stopRealtime = () => undefined;

    wrapper = mount(V1HomePage, {
      attachTo: document.body,
      global: {
        plugins: [pinia, router],
        directives: { 'safe-html': vSafeHtml },
        stubs: {
          V1MdField: MdFieldStub,
          V1RecordListView: { template: '<div />' },
          V1StageEditor: { template: '<div />' },
          MaterialStudio: { template: '<div />' },
          FieldAiReviewDialog: { template: '<div />' },
          ...(opts.stubGantt === false ? {} : { V1Gantt: { template: '<div class="gantt-stub" />' } }),
        },
      },
    });
    await flushPromises();
    return wrapper;
  }

  beforeEach(() => {
    localStorage.clear();
    pinia = createPinia();
    setActivePinia(pinia);
  });

  afterEach(() => {
    wrapper?.unmount();
    wrapper = null;
    document.body.innerHTML = '';
    document.body.style.overflow = '';
  });

  it('加载期间 aria-busy 与骨架可见、指标不闪 0；空数据返回后显示创建入口且可键盘触发', async () => {
    let release!: () => void;
    const gate = new Promise<void>((r) => { release = r; });
    const empty = boardFixture(true);
    vi.spyOn(apiClient, 'get').mockImplementation(async (path: string) => {
      await gate;
      return path === '/home-board' ? ok(empty) as never : ok([]) as never;
    });

    await mountHome({ stubGantt: false });
    expect(document.getElementById('stats')?.getAttribute('aria-busy')).toBe('true');
    const values = Array.from(document.querySelectorAll('#stats .stat .v')).map((el) => el.textContent?.trim());
    expect(values).toEqual(['—', '—', '—', '—', '—']);
    expect(document.querySelectorAll('.ui-skeleton').length).toBeGreaterThan(0);
    expect(document.querySelectorAll('.bar')).toHaveLength(0);

    release();
    await flushPromises();
    await wrapper?.vm.$nextTick();
    expect(document.getElementById('stats')?.getAttribute('aria-busy')).toBe('false');
    const addBtn = document.querySelector<HTMLButtonElement>('#gantt-add-module')!;
    expect(addBtn).not.toBeNull();
    expect(addBtn.textContent).toContain('新增模块');
    addBtn.focus();
    expect(document.activeElement).toBe(addBtn);
    addBtn.click();
    await flushPromises();
    expect(document.getElementById('module-manager-dialog')?.hasAttribute('open')).toBe(true);

    const taskAdd = document.querySelector<HTMLButtonElement>('[data-empty-add="task"]')!;
    expect(taskAdd).toBeTruthy();
    taskAdd.click();
    await flushPromises();
    expect(document.getElementById('workspace')?.classList.contains('open')).toBe(true);
  });

  it('核心首次失败指标显示 — 而非 0，独立重试只请求 /home-board', async () => {
    const b = boardFixture();
    let coreCalls = 0;
    let scheduleCalls = 0;
    vi.spyOn(apiClient, 'get').mockImplementation(async (path: string) => {
      if (path === '/stages') { scheduleCalls += 1; return ok(rawStagesFor(b)) as never; }
      coreCalls += 1;
      if (coreCalls === 1) throw new ApiError(500, 'server_error', '首页核心服务异常');
      return ok(b) as never;
    });

    await mountHome({ stubGantt: false });
    expect(document.querySelector('[data-testid="core-error-banner"]')?.getAttribute('role')).toBe('alert');
    const values = Array.from(document.querySelectorAll('#stats .stat .v')).map((el) => el.textContent?.trim());
    expect(values).toEqual(['—', '—', '—', '—', '—']);
    expect(document.querySelectorAll('#keywork-list .mini-row')).toHaveLength(0);
    expect(document.querySelector('[data-testid="kw-empty"]')).toBeNull();

    document.querySelector<HTMLButtonElement>('[data-testid="core-retry"]')!.click();
    await flushPromises();
    expect(coreCalls).toBe(2);
    expect(scheduleCalls).toBe(1);
    expect(document.querySelector('[data-testid="core-error-banner"]')).toBeNull();
    expect(document.querySelectorAll('#keywork-list .mini-row')).toHaveLength(1);
  });

  it('排期 500 部分失败：指标与风险列表不受影响，甘特原位报错并独立重试且不重复请求核心接口', async () => {
    const b = boardFixture();
    let coreCalls = 0;
    let scheduleCalls = 0;
    vi.spyOn(apiClient, 'get').mockImplementation(async (path: string) => {
      if (path === '/home-board') { coreCalls += 1; return ok(b) as never; }
      scheduleCalls += 1;
      if (scheduleCalls === 1) throw new ApiError(500, 'server_error', '甘特排期接口 500');
      return ok(rawStagesFor(b)) as never;
    });

    const w = await mountHome({ stubGantt: false });
    expect(w.find('[data-testid="gantt-error"]').isVisible()).toBe(true);
    expect(w.find('[data-testid="gantt-error"]').text()).toContain('甘特排期接口 500');
    expect(w.findAll('.bar')).toHaveLength(0);
    expect(w.findAll('#keywork-list .mini-row')).toHaveLength(1);
    expect(w.findAll('#risk-list .mini-row')).toHaveLength(1);
    const statTexts = w.findAll('#stats .stat .v').map((el) => el.text());
    expect(statTexts[2]).toBe('1');
    expect(statTexts[4]).toBe('1');

    await w.find('#gantt-retry').trigger('click');
    await flushPromises();
    expect(coreCalls).toBe(1);
    expect(scheduleCalls).toBe(2);
    expect(w.find('[data-testid="gantt-error"]').exists()).toBe(false);
    expect(w.findAll('.g-row.mod .bar')).toHaveLength(2);
  });

  it.each([401, 403])('核心返回 %s：显示可读权限说明与安全去向链接，不自动重发', async (status) => {
    vi.useFakeTimers();
    try {
      let coreCalls = 0;
      vi.spyOn(apiClient, 'get').mockImplementation(async (path: string) => {
        if (path === '/stages') return ok([]) as never;
        coreCalls += 1;
        throw new ApiError(status, status === 401 ? 'unauthenticated' : 'forbidden', status === 401 ? '未登录' : '权限不足');
      });
      await mountHome({ stubGantt: true });
      const box = document.querySelector('[data-testid="home-auth-error"]')!;
      expect(box.getAttribute('role')).toBe('alert');
      expect(box.textContent).toContain(status === 401 ? '登录状态已失效' : '没有查看项目数据的权限');
      expect(document.querySelectorAll('#stats .stat .v')[4]?.textContent?.trim()).toBe('—');

      const safeLink = box.querySelector<HTMLAnchorElement>('[data-testid="home-safe-link"]')!;
      safeLink.focus();
      expect(document.activeElement).toBe(safeLink);
      if (status === 401) {
        const reauth = box.querySelector<HTMLAnchorElement>('[data-testid="home-reauth-link"]')!;
        expect(reauth.getAttribute('href')).toContain('next=');
        reauth.focus();
        expect(document.activeElement).toBe(reauth);
      }

      await vi.advanceTimersByTimeAsync(5100);
      expect(coreCalls).toBe(1);
    } finally {
      vi.useRealTimers();
    }
  });

  it('409 冲突弹出冲突框且保留本地标题，关闭冲突框不丢草稿也不报已保存', async () => {
    const b = boardFixture();
    vi.spyOn(apiClient, 'get').mockImplementation(async (path: string) =>
      path === '/home-board' ? ok(b) as never : ok(rawStagesFor(b)) as never);
    const patchSpy = vi.spyOn(apiClient, 'patch').mockRejectedValue(new ApiError(409, 'revision_conflict', '版本冲突：他人已修改'));

    await mountHome({ rec: 'task:1', stubGantt: true });
    (document.querySelector('[data-ws-edit]') as HTMLButtonElement).click();
    await flushPromises();
    const input = document.querySelector<HTMLInputElement>('#tk-title')!;
    input.value = '我的本地并发标题';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    await wrapper?.vm.$nextTick();

    document.querySelector<HTMLButtonElement>('[data-ws-save]')!.click();
    await flushPromises();

    const dlg = document.querySelector<HTMLDialogElement>('#v1-conflict-dialog')!;
    expect(dlg.hasAttribute('open')).toBe(true);
    expect(dlg.textContent).toContain('数据已被他人修改');
    expect(input.value).toBe('我的本地并发标题');
    expect(document.getElementById('workspace')?.classList.contains('open')).toBe(true);
    expect(document.getElementById('toast')?.textContent || '').not.toContain('已保存');

    const keepEditBtn = Array.from(dlg.querySelectorAll<HTMLButtonElement>('button')).find((btn) => btn.textContent?.trim() === '继续编辑')!;
    keepEditBtn.click();
    await flushPromises();
    expect(dlg.hasAttribute('open')).toBe(false);
    expect(input.value).toBe('我的本地并发标题');
    expect(document.getElementById('workspace')?.classList.contains('open')).toBe(true);

    document.querySelector<HTMLButtonElement>('[data-ws-save]')!.click();
    await flushPromises();
    expect(dlg.hasAttribute('open')).toBe(true);
    dlg.dispatchEvent(new Event('cancel', { cancelable: true }));
    await flushPromises();
    expect(dlg.hasAttribute('open')).toBe(false);
    expect(input.value).toBe('我的本地并发标题');
    expect(patchSpy).toHaveBeenCalledTimes(2);
  });

  it('冲突框可选择查看最新版本并回写服务端标题', async () => {
    const b = boardFixture();
    const updated = structuredClone(b);
    updated.tasks[0].title = '服务端最新标题';
    let hbCalls = 0;
    vi.spyOn(apiClient, 'get').mockImplementation(async (path: string) => {
      if (path === '/home-board') {
        hbCalls += 1;
        return ok(hbCalls > 1 ? updated : b) as never;
      }
      return ok(rawStagesFor(b)) as never;
    });
    vi.spyOn(apiClient, 'patch').mockRejectedValue(new ApiError(409, 'revision_conflict', '版本冲突'));

    await mountHome({ rec: 'task:1', stubGantt: true });
    (document.querySelector('[data-ws-edit]') as HTMLButtonElement).click();
    await flushPromises();
    const input = document.querySelector<HTMLInputElement>('#tk-title')!;
    input.value = '本地未保存标题';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    await wrapper?.vm.$nextTick();
    document.querySelector<HTMLButtonElement>('[data-ws-save]')!.click();
    await flushPromises();

    document.querySelector<HTMLButtonElement>('[data-testid="conflict-take-latest"]')!.click();
    await flushPromises();
    expect(document.querySelector<HTMLDialogElement>('#v1-conflict-dialog')?.hasAttribute('open')).toBe(false);
    expect(document.querySelector<HTMLInputElement>('#tk-title')?.value).toBe('服务端最新标题');
    expect(apiClient.patch).toHaveBeenCalledTimes(1);
  });

  it('核心快照 rev9 表单不会搭配排期 rev12 的 If-Match 绕过服务端版本检查', async () => {
    const b = boardFixture();
    const getSpy = vi.spyOn(apiClient, 'get').mockImplementation(async (path: string) =>
      path === '/home-board' ? ok(b, 9) as never : ok(rawStagesFor(b), 12) as never);
    const patchSpy = vi.spyOn(apiClient, 'patch').mockImplementation(async (_path: string, _body?: unknown, opts?: { ifMatch?: number | string | null }) => {
      if (opts?.ifMatch !== 11) throw new ApiError(412, 'revision_conflict', '数据已被修改');
      return ok({ item: { id: 1 } }, 12) as never;
    });

    await mountHome({ rec: 'task:1', stubGantt: true });
    (document.querySelector('[data-ws-edit]') as HTMLButtonElement).click();
    await flushPromises();
    const store = useHomeBoardStore();
    expect(store.revision).toBe(9);
    expect(store.coreRevision).toBe(9);
    expect(store.scheduleRevision).toBe(12);

    const input = document.querySelector<HTMLInputElement>('#tk-title')!;
    input.value = '旧核心表单修改标题';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    await wrapper?.vm.$nextTick();
    document.querySelector<HTMLButtonElement>('[data-ws-save]')!.click();
    await flushPromises();

    expect(getSpy).toHaveBeenCalledWith('/stages');
    expect(patchSpy).toHaveBeenCalledTimes(1);
    expect(patchSpy.mock.calls[0][2]).toMatchObject({ ifMatch: 9 });
    expect(document.querySelector<HTMLDialogElement>('#v1-conflict-dialog')?.hasAttribute('open')).toBe(true);
    expect(input.value).toBe('旧核心表单修改标题');
  });
});
