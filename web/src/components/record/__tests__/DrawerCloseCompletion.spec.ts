import { flushPromises, mount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { createMemoryHistory, createRouter, type Router } from 'vue-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { defineComponent, nextTick, ref } from 'vue';
import { apiClient } from '../../../api/client';
import { vSafeHtml } from '../../../directives/safeHtml';
import DrawerStack from '../../../features/shell/DrawerStack.vue';
import RecordDrawerShell from '../../../features/records/RecordDrawerShell.vue';

function apiResult(data: unknown, revision = 1) {
  return {
    data, revision, etag: null,
    meta: { etag: null, revision, headers: new Headers() },
  } as never;
}

interface CloseSnapshot {
  closedEndpoints: string[];
  remaining: number;
  refsLength: number;
  panelCount: number;
  removedStillConnected: boolean;
  bodyOverflow: string;
  appInert: boolean;
}

describe('DrawerStack 实际关闭后的完成通知契约', () => {
  let router: Router;
  let appRoot: HTMLElement;
  let wrapper: ReturnType<typeof mount> | null = null;
  const closeEvents: CloseSnapshot[] = [];

  beforeEach(async () => {
    localStorage.clear();
    closeEvents.length = 0;
    document.body.innerHTML = '';
    appRoot = document.createElement('div');
    appRoot.id = 'app';
    document.body.appendChild(appRoot);

    vi.spyOn(apiClient, 'get').mockImplementation(async (path: string) => {
      if (path === '/settings/ai') return apiResult({ configured: false });
      if (path === '/records') return apiResult({ items: [], total: 0 });
      const m = /^\/records\/([^/]+)\/(\d+)$/.exec(path);
      const kind = m?.[1] || 'task';
      const id = Number(m?.[2] || 1);
      return apiResult({
        id, kind, title: `${kind}-${id} 标题`, status: 'todo', owner: '张三',
        module_id: 1, stage_id: 11, detail: '初始详情', desc: '', result: '',
        plan_start: '', due_date: '', actual_date: '', revision: 1, progress: [], links: [],
      });
    });
    vi.spyOn(apiClient, 'post').mockImplementation(async () => apiResult({ issues: [], duplicates: [] }));
    vi.spyOn(apiClient, 'patch').mockImplementation(async (_path: string, body?: unknown) => {
      const changes = (body as { changes?: Record<string, unknown> })?.changes ?? {};
      return apiResult({ item: { id: 1, kind: 'task', title: '已保存标题', status: 'todo', owner: '张三', module_id: 1, stage_id: 11, detail: '初始详情', ...changes, revision: 2 } }, 2);
    });

    router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/board', component: { template: '<div>board</div>' } }],
    });
    await router.push('/board');
    await router.isReady();
    setActivePinia(createPinia());
  });

  afterEach(() => {
    wrapper?.unmount();
    wrapper = null;
    document.body.innerHTML = '';
    document.body.style.overflow = '';
    vi.restoreAllMocks();
  });

  async function mountStack(initialRec: string) {
    wrapper?.unmount();
    wrapper = null;
    await router.replace(initialRec ? `/board?rec=${initialRec}` : '/board');
    await flushPromises();
    const Host = defineComponent({
      components: { DrawerStack },
      setup() {
        const ds = ref<{ refs: string[] } | null>(null);
        function onClose(payload: { closedEndpoints: string[]; remaining: number }) {
          closeEvents.push({
            closedEndpoints: payload.closedEndpoints,
            remaining: payload.remaining,
            refsLength: ds.value?.refs.length ?? -1,
            panelCount: document.querySelectorAll('.record-drawer').length,
            removedStillConnected: payload.closedEndpoints.some(
              (ep) => document.querySelector(`.record-drawer[data-endpoint="${ep}"]`) !== null,
            ),
            bodyOverflow: document.body.style.overflow,
            appInert: appRoot.hasAttribute('inert'),
          });
        }
        return { ds, onClose };
      },
      template: '<div><DrawerStack ref="ds" @close="onClose" /></div>',
    });
    const pinia = createPinia();
    setActivePinia(pinia);
    wrapper = mount(Host, {
      attachTo: document.body,
      global: {
        plugins: [pinia, router],
        directives: { 'safe-html': vSafeHtml },
        stubs: { RichTextEditor: { props: ['modelValue'], template: '<div class="rte-stub" />' } },
      },
    });
    await flushPromises();
    await nextTick();
    return wrapper;
  }

  it('干净关闭：Shell 只发请求，DrawerStack 在 refs 减少、DOM 移除与锁释放后发一次完成通知', async () => {
    await mountStack('task:1');
    expect(closeEvents).toHaveLength(0);

    const shell = wrapper!.findComponent(RecordDrawerShell);
    document.querySelector<HTMLButtonElement>('.record-drawer .ui-close-btn')!.click();
    await flushPromises();
    await nextTick();

    expect(shell.emitted('close')).toBeUndefined();
    expect(shell.emitted('request-close')).toHaveLength(1);
    expect(closeEvents).toHaveLength(1);
    expect(closeEvents[0]).toEqual({
      closedEndpoints: ['task:1'], remaining: 0, refsLength: 0,
      panelCount: 0, removedStillConnected: false, bodyOverflow: '', appInert: false,
    });
    expect(router.currentRoute.value.query.rec).toBeUndefined();
  });

  it('拒绝关闭（继续编辑）零完成通知；放弃修改与保存成功各恰好一次完成通知', async () => {
    await mountStack('task:1');
    document.querySelector<HTMLButtonElement>('.record-drawer [data-testid="drawer-edit-btn"]')!.click();
    await flushPromises();
    const titleInput = document.querySelector<HTMLInputElement>('.record-drawer [data-testid="form-title"] input')!;
    titleInput.value = '未保存草稿标题';
    titleInput.dispatchEvent(new Event('input', { bubbles: true }));
    await nextTick();

    document.querySelector<HTMLButtonElement>('.record-drawer .ui-close-btn')!.click();
    await flushPromises();
    expect(document.querySelector('[role="alertdialog"]')).toBeTruthy();
    expect(closeEvents).toHaveLength(0);

    document.querySelector<HTMLButtonElement>('[data-testid="record-dirty-stay"]')!.click();
    await flushPromises();
    expect(document.querySelectorAll('.record-drawer')).toHaveLength(1);
    expect((document.querySelector('.record-drawer [data-testid="form-title"] input') as HTMLInputElement).value).toBe('未保存草稿标题');
    expect(closeEvents).toHaveLength(0);
    expect(document.body.style.overflow).toBe('hidden');

    document.querySelector<HTMLButtonElement>('.record-drawer .ui-close-btn')!.click();
    await flushPromises();
    document.querySelector<HTMLButtonElement>('[data-testid="record-dirty-discard"]')!.click();
    await flushPromises();
    await nextTick();
    expect(closeEvents).toHaveLength(1);
    expect(closeEvents[0].panelCount).toBe(0);
    expect(closeEvents[0].removedStillConnected).toBe(false);
    expect(closeEvents[0].bodyOverflow).toBe('');
    expect(closeEvents[0].appInert).toBe(false);

    await mountStack('task:1');
    document.querySelector<HTMLButtonElement>('.record-drawer [data-testid="drawer-edit-btn"]')!.click();
    await flushPromises();
    const input2 = document.querySelector<HTMLInputElement>('.record-drawer [data-testid="form-title"] input')!;
    input2.value = '保存成功标题';
    input2.dispatchEvent(new Event('input', { bubbles: true }));
    await nextTick();
    document.querySelector<HTMLButtonElement>('.record-drawer [data-testid="form-save-btn"]')!.click();
    await flushPromises();
    await nextTick();

    expect(closeEvents).toHaveLength(2);
    expect(closeEvents[1].remaining).toBe(0);
    expect(closeEvents[1].refsLength).toBe(0);
    expect(closeEvents[1].panelCount).toBe(0);
    expect(closeEvents[1].bodyOverflow).toBe('');
    expect(router.currentRoute.value.query.rec).toBeUndefined();
  });

  it('多层栈只关顶层时发一次完成通知且保留底层锁；关最后一层后释放锁', async () => {
    await mountStack('task:1,risk:2');
    expect(document.querySelectorAll('.record-drawer')).toHaveLength(2);
    expect(closeEvents).toHaveLength(0);

    const topPanel = document.querySelector('.record-drawer[data-depth="1"]')!;
    topPanel.querySelector<HTMLButtonElement>('.ui-close-btn')!.click();
    await flushPromises();
    await nextTick();

    expect(closeEvents).toHaveLength(1);
    expect(closeEvents[0].closedEndpoints).toEqual(['risk:2']);
    expect(closeEvents[0].remaining).toBe(1);
    expect(closeEvents[0].refsLength).toBe(1);
    expect(closeEvents[0].panelCount).toBe(1);
    expect(closeEvents[0].removedStillConnected).toBe(false);
    expect(closeEvents[0].bodyOverflow).toBe('hidden');
    expect(closeEvents[0].appInert).toBe(true);

    document.querySelector<HTMLButtonElement>('.record-drawer[data-depth="0"] .ui-close-btn')!.click();
    await flushPromises();
    await nextTick();
    expect(closeEvents).toHaveLength(2);
    expect(closeEvents[1].panelCount).toBe(0);
    expect(closeEvents[1].bodyOverflow).toBe('');
    expect(closeEvents[1].appInert).toBe(false);
  });
});
