import { flushPromises, mount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { createMemoryHistory, createRouter, type Router } from 'vue-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { defineComponent, nextTick } from 'vue';
import { ApiError, apiClient } from '../../../api/client';
import { vSafeHtml } from '../../../directives/safeHtml';
import { createDialogState, openCreateDialog } from '../../../features/records/createBus';
import { useWorkspaceStore } from '../../../stores/workspace';
import DrawerStack from '../DrawerStack.vue';
import CreateRecordDialog from '../../record/CreateRecordDialog.vue';

const RichTextStub = { props: ['modelValue'], emits: ['update:modelValue'], template: '<div />' };

function apiResult(data: unknown, revision = 1) {
  return {
    data, revision, etag: null,
    meta: { etag: null, revision, headers: new Headers() },
  } as never;
}

describe('DrawerStack URL 与键盘栈行为', () => {
  afterEach(() => {
    document.body.innerHTML = '';
  });

  it('push 更新 query rec，Esc 只关最上层，go back 逐层回退', async () => {
    vi.spyOn(apiClient, 'get').mockImplementation(async (path: string) => {
      const [, kind, id] = path.split('/');
      return apiResult({
        id: Number(id),
        kind,
        title: `${kind}-${id} 标题`,
        status: 'doing',
        progress: [],
        links: [],
        revision: 1,
      });
    });

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/', component: { template: '<div>view</div>' } }],
    });
    await router.push('/?view=board');
    await router.isReady();

    const Host = defineComponent({
      components: { DrawerStack },
      template: '<div><DrawerStack /></div>',
    });
    const wrapper = mount(Host, {
      attachTo: document.body,
      global: { plugins: [createPinia(), router], directives: { 'safe-html': vSafeHtml } },
    });

    const stack = wrapper.findComponent(DrawerStack);
    (stack.vm as unknown as { push: (ref: string) => Promise<unknown> }).push('task:1');
    await flushPromises();
    expect(router.currentRoute.value.query.rec).toBe('task:1');
    expect(router.currentRoute.value.query.view).toBe('board');
    expect(document.querySelectorAll('.record-drawer')).toHaveLength(1);

    (stack.vm as unknown as { push: (ref: string) => Promise<unknown> }).push('risk:2');
    await flushPromises();
    expect(router.currentRoute.value.query.rec).toBe('task:1,risk:2');
    expect(document.querySelectorAll('.record-drawer')).toHaveLength(2);

    (stack.vm as unknown as { push: (ref: string) => Promise<unknown> }).push('task:3');
    await flushPromises();
    expect(document.querySelectorAll('.record-drawer')).toHaveLength(3);

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
    await flushPromises();
    await nextTick();
    expect(router.currentRoute.value.query.rec).toBe('task:1,risk:2');
    expect(document.querySelectorAll('.record-drawer')).toHaveLength(2);

    await router.replace('/?view=board');
    await flushPromises();
    (stack.vm as unknown as { push: (ref: string) => Promise<unknown> }).push('task:1');
    await flushPromises();
    (stack.vm as unknown as { push: (ref: string) => Promise<unknown> }).push('risk:2');
    await flushPromises();
    expect(document.querySelectorAll('.record-drawer')).toHaveLength(2);

    router.back();
    await new Promise((resolve) => setTimeout(resolve, 20));
    await flushPromises();
    expect(router.currentRoute.value.query.rec).toBe('task:1');
    expect(document.querySelectorAll('.record-drawer')).toHaveLength(1);

    wrapper.unmount();
  });
});

describe('抽屉表单保存后关闭与失败保留', () => {
  let router: Router;
  let wrapper: ReturnType<typeof mount> | null = null;
  const records = new Map<string, Record<string, unknown>>();
  const precheckIssues: Array<{ severity: string; field: string; message: string }> = [];

  function makeItem(kind: string, id: number) {
    return {
      id, kind, title: `${kind}-${id} 原标题`, status: kind === 'task' ? 'todo' : 'open',
      module_id: 1, stage_id: 11,
      owner: '张三', detail: '初始详情', desc: '初始风险描述', result: '', actual_date: '',
      progress: [], links: [], revision: 1,
    };
  }

  async function mountStack(initialRec: string): Promise<Router> {
    router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/', component: { template: '<div>view</div>' } }],
    });
    await router.push(`/?view=board&rec=${initialRec}`);
    await router.isReady();
    const pinia = createPinia();
    setActivePinia(pinia);
    const Host = defineComponent({
      components: { DrawerStack },
      template: '<div><DrawerStack /></div>',
    });
    wrapper = mount(Host, {
      attachTo: document.body,
      global: {
        plugins: [pinia, router],
        directives: { 'safe-html': vSafeHtml },
        stubs: { RichTextEditor: RichTextStub },
      },
    });
    await flushPromises();
    return router;
  }

  async function openEditorAndFillTitle(kind: string, id: number, title: string) {
    const drawer = document.querySelector<HTMLElement>(`.record-drawer[data-endpoint="${kind}:${id}"]`)!;
    expect(drawer).toBeTruthy();
    drawer.querySelector<HTMLButtonElement>('[data-testid="drawer-edit-btn"]')!.click();
    await flushPromises();
    const input = document.querySelector<HTMLInputElement>('.record-drawer [data-testid="form-title"] input')!;
    expect(input).toBeTruthy();
    input.value = title;
    input.dispatchEvent(new Event('input', { bubbles: true }));
    await nextTick();
    return drawer;
  }

  function clickSave(drawer: HTMLElement) {
    drawer.querySelector<HTMLButtonElement>('[data-testid="form-save-btn"]')!.click();
  }

  beforeEach(() => {
    localStorage.clear();
    precheckIssues.length = 0;
    records.clear();
    for (const kind of ['task', 'risk', 'agenda']) records.set(`${kind}:1`, makeItem(kind, 1));
    vi.spyOn(apiClient, 'get').mockImplementation(async (path: string) => {
      if (path === '/settings/ai') return apiResult({ configured: false });
      if (path === '/records') return apiResult({ items: [], total: 0 });
      const m = /^\/records\/([^/]+)\/(\d+)$/.exec(path);
      if (m) return apiResult({ ...records.get(`${m[1]}:${m[2]}`)! });
      return apiResult({});
    });
    vi.spyOn(apiClient, 'post').mockImplementation(async (path: string, body?: unknown) => {
      if (path === '/precheck/local') return apiResult({ issues: precheckIssues, duplicates: [] });
      if (path === '/records') {
        const payload = body as { kind: string; data: Record<string, unknown> };
        const created = {
          ...makeItem(payload.kind, 99), ...payload.data, id: 99, progress: [], links: [], revision: 1,
        };
        records.set(`${payload.kind}:99`, created);
        return apiResult(created, 2);
      }
      return apiResult({}, 2);
    });
    vi.spyOn(apiClient, 'patch').mockImplementation(async (path: string, body?: unknown) => {
      const m = /^\/records\/([^/]+)\/(\d+)$/.exec(path);
      const key = `${m![1]}:${m![2]}`;
      const cur = records.get(key)!;
      const updated = { ...cur, ...((body as { changes: Record<string, unknown> }).changes), revision: Number(cur.revision) + 1 };
      records.set(key, updated);
      return apiResult({ item: updated }, 2);
    });
  });

  afterEach(() => {
    wrapper?.unmount();
    wrapper = null;
    createDialogState.open = false;
    document.body.innerHTML = '';
  });

  it.each(['task', 'risk', 'agenda'])('%s 编辑保存成功后关闭对应抽屉', async (kind) => {
    await mountStack(`${kind}:1`);
    const drawer = await openEditorAndFillTitle(kind, 1, `修改后${kind}标题`);

    clickSave(drawer);
    await flushPromises();

    expect(apiClient.patch).toHaveBeenCalledTimes(1);
    expect(router.currentRoute.value.query.rec).toBeUndefined();
    expect(router.currentRoute.value.query.view).toBe('board');
    expect(document.querySelectorAll('.record-drawer')).toHaveLength(0);
  });

  it('前端校验失败不关闭抽屉、保留输入且不发送 PATCH', async () => {
    await mountStack('task:1');
    const drawer = await openEditorAndFillTitle('task', 1, '   ');

    clickSave(drawer);
    await flushPromises();

    expect(apiClient.patch).not.toHaveBeenCalled();
    expect(document.querySelectorAll('.record-drawer')).toHaveLength(1);
    expect(drawer.querySelector('[data-testid="form-error-banner"]')?.textContent).toContain('标题');
    expect((drawer.querySelector('[data-testid="form-title"] input') as HTMLInputElement).value).toBe('   ');
  });

  it('未做修改时点击保存不算保存成功，抽屉保持打开且不发送 PATCH', async () => {
    await mountStack('task:1');
    const drawer = document.querySelector<HTMLElement>('.record-drawer[data-endpoint="task:1"]')!;
    drawer.querySelector<HTMLButtonElement>('[data-testid="drawer-edit-btn"]')!.click();
    await flushPromises();

    clickSave(drawer);
    await flushPromises();

    expect(apiClient.patch).not.toHaveBeenCalled();
    expect(document.querySelectorAll('.record-drawer')).toHaveLength(1);
    expect(drawer.textContent).toContain('未做修改');
  });

  it('预检缺项阻塞提醒不关闭抽屉、保留输入且不发送 PATCH', async () => {
    precheckIssues.push({ severity: 'error', field: 'owner', message: '负责人缺项阻塞提醒' });
    await mountStack('risk:1');
    const drawer = document.querySelector<HTMLElement>('.record-drawer[data-endpoint="risk:1"]')!;
    drawer.querySelector<HTMLButtonElement>('[data-testid="drawer-edit-btn"]')!.click();
    await flushPromises();
    const ownerInput = drawer.querySelector<HTMLInputElement>('[data-testid="form-owner"] input')!;
    ownerInput.value = '李四';
    ownerInput.dispatchEvent(new Event('input', { bubbles: true }));
    await new Promise((resolve) => setTimeout(resolve, 320));
    await flushPromises();

    clickSave(drawer);
    await flushPromises();

    expect(apiClient.patch).not.toHaveBeenCalled();
    expect(document.querySelectorAll('.record-drawer')).toHaveLength(1);
    expect(drawer.querySelector('[data-testid="form-error-banner"]')?.textContent).toContain('负责人缺项阻塞提醒');
    expect((drawer.querySelector('[data-testid="form-owner"] input') as HTMLInputElement).value).toBe('李四');
  });

  it('未完成依赖 409 提醒保留抽屉，确认仍要完成并保存成功后才关闭', async () => {
    vi.mocked(apiClient.patch)
      .mockRejectedValueOnce(new ApiError(409, 'unfinished_dependencies', '仍有未完成依赖', { pending: ['task:9'] }));
    await mountStack('task:1');
    const drawer = await openEditorAndFillTitle('task', 1, '完成主项标题');

    clickSave(drawer);
    await flushPromises();

    expect(document.querySelectorAll('.record-drawer')).toHaveLength(1);
    expect(drawer.querySelector('[data-testid="form-dep-confirm"]')).toBeTruthy();
    expect(drawer.querySelector('[data-testid="form-dep-confirm"]')?.textContent).toContain('task:9');
    expect((drawer.querySelector('[data-testid="form-title"] input') as HTMLInputElement).value).toBe('完成主项标题');

    drawer.querySelector<HTMLButtonElement>('[data-testid="form-ack-deps"]')!.click();
    await flushPromises();

    expect(apiClient.patch).toHaveBeenCalledTimes(2);
    expect(document.querySelectorAll('.record-drawer')).toHaveLength(0);
    expect(router.currentRoute.value.query.rec).toBeUndefined();
  });

  it('412 版本冲突保留抽屉与输入，后端 400 失败同样保留抽屉与输入', async () => {
    vi.mocked(apiClient.patch)
      .mockRejectedValueOnce(new ApiError(412, 'revision_conflict', '版本冲突'))
      .mockRejectedValueOnce(new ApiError(400, 'invalid', '后端字段校验未通过'));
    await mountStack('agenda:1');
    const drawer = await openEditorAndFillTitle('agenda', 1, '冲突草稿标题');

    clickSave(drawer);
    await flushPromises();

    expect(document.querySelectorAll('.record-drawer')).toHaveLength(1);
    expect(document.querySelector('[data-testid="conflict-dialog"]')).toBeTruthy();
    expect((drawer.querySelector('[data-testid="form-title"] input') as HTMLInputElement).value).toBe('冲突草稿标题');

    document.querySelector<HTMLButtonElement>('[data-testid="conflict-merge-save"]')!.click();
    await flushPromises();

    expect(apiClient.patch).toHaveBeenCalledTimes(2);
    expect(document.querySelectorAll('.record-drawer')).toHaveLength(1);
    expect(drawer.querySelector('[data-testid="form-error-banner"]')?.textContent).toContain('后端字段校验未通过');
    expect((drawer.querySelector('[data-testid="form-title"] input') as HTMLInputElement).value).toBe('冲突草稿标题');
  });

  it('新建工作项保存成功关闭新建弹窗，校验失败与接口失败保留新建弹窗及输入', async () => {
    router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/', component: { template: '<div>view</div>' } }],
    });
    await router.push('/?view=board');
    await router.isReady();
    const pinia = createPinia();
    setActivePinia(pinia);
    const workspace = useWorkspaceStore();
    workspace.modules = [{ id: 1, name: '模块一', stages: [{ id: 11, name: '阶段一' }] }] as never;
    const Host = defineComponent({
      components: { CreateRecordDialog },
      template: '<div><CreateRecordDialog /></div>',
    });
    wrapper = mount(Host, {
      attachTo: document.body,
      global: {
        plugins: [pinia, router],
        directives: { 'safe-html': vSafeHtml },
        stubs: { RichTextEditor: RichTextStub },
      },
    });
    openCreateDialog('task', { detail: '新建详情内容' });
    await flushPromises();

    // 缺标题校验失败不关闭
    let saveBtn = document.body.querySelector<HTMLButtonElement>('[data-testid="form-save-btn"]')!;
    saveBtn.click();
    await flushPromises();
    expect(createDialogState.open).toBe(true);
    expect(document.body.querySelector('[data-testid="record-form"]')).toBeTruthy();

    const input = document.body.querySelector<HTMLInputElement>('[data-testid="form-title"] input')!;
    input.value = '新建草稿标题';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    await nextTick();

    // 接口失败不关闭并保留输入
    vi.mocked(apiClient.post).mockRejectedValueOnce(new Error('网络异常新建失败'));
    saveBtn.click();
    await flushPromises();
    expect(createDialogState.open).toBe(true);
    expect(document.body.querySelector('[data-testid="form-error-banner"]')?.textContent).toContain('网络异常新建失败');
    expect((document.body.querySelector('[data-testid="form-title"] input') as HTMLInputElement).value).toBe('新建草稿标题');

    // 再次保存成功关闭新建弹窗
    saveBtn = document.body.querySelector<HTMLButtonElement>('[data-testid="form-save-btn"]')!;
    saveBtn.click();
    await flushPromises();
    expect(apiClient.post).toHaveBeenCalledWith('/records', expect.objectContaining({ kind: 'task' }));
    expect(createDialogState.open).toBe(false);
    expect(document.body.querySelector('[data-testid="record-form"]')).toBeNull();
  });
});
