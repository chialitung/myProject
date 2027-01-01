import { flushPromises, mount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { createMemoryHistory, createRouter, type Router } from 'vue-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { defineComponent, nextTick } from 'vue';
import { ApiError, apiClient } from '../../../api/client';
import { vSafeHtml } from '../../../directives/safeHtml';
import { createDialogState, openCreateDialog } from '../../../features/records/createBus';
import { useWorkspaceStore } from '../../../stores/workspace';
import { ref } from 'vue';
import DrawerStack from '../../../features/shell/DrawerStack.vue';
import CommandPalette from '../../../features/shell/CommandPalette.vue';
import CreateRecordDialog from '../../../features/records/CreateRecordDialog.vue';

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

  it('DrawerStack 与 CommandPalette 共用嵌套锁，全部关闭后恢复滚动、inert 与焦点', async () => {
    vi.spyOn(apiClient, 'get').mockImplementation(async () => apiResult({
      id: 1, kind: 'task', title: '任务一', status: 'doing', progress: [], links: [], revision: 1,
    }));
    const appRoot = document.createElement('div');
    appRoot.id = 'app';
    const originBtn = document.createElement('button');
    originBtn.textContent = '来源按钮';
    appRoot.appendChild(originBtn);
    document.body.appendChild(appRoot);
    originBtn.focus();

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/', component: { template: '<div>view</div>' } }],
    });
    await router.push('/');
    await router.isReady();
    const paletteOpen = ref(false);
    const Host = defineComponent({
      components: { DrawerStack, CommandPalette },
      setup() {
        return { paletteOpen };
      },
      template: '<div><DrawerStack ref="ds" /><CommandPalette v-model:open="paletteOpen" /></div>',
    });
    const wrapper = mount(Host, {
      attachTo: document.body,
      global: { plugins: [createPinia(), router], directives: { 'safe-html': vSafeHtml } },
    });
    try {
      (wrapper.findComponent(DrawerStack).vm as unknown as { push: (r: string) => Promise<unknown> }).push('task:1');
      await flushPromises();
      expect(document.querySelectorAll('.record-drawer')).toHaveLength(1);
      expect(document.body.style.overflow).toBe('hidden');
      expect(appRoot.hasAttribute('inert')).toBe(true);

      paletteOpen.value = true;
      await flushPromises();
      expect(document.querySelector('[data-testid="command-palette"]')).toBeTruthy();
      expect(appRoot.hasAttribute('inert')).toBe(true);

      paletteOpen.value = false;
      await flushPromises();
      expect(document.querySelector('[data-testid="command-palette"]')).toBeNull();
      expect(document.body.style.overflow).toBe('hidden');
      expect(appRoot.hasAttribute('inert')).toBe(true);

      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
      await flushPromises();
      await nextTick();
      expect(document.querySelectorAll('.record-drawer')).toHaveLength(0);
      expect(document.body.style.overflow).toBe('');
      expect(appRoot.hasAttribute('inert')).toBe(false);
    } finally {
      wrapper.unmount();
      appRoot.remove();
      document.body.style.overflow = '';
    }
  });

  it('卡片触发节点在抽屉打开期间被替换后，Escape 关闭仍按 data-card-key 找回焦点', async () => {
    vi.spyOn(apiClient, 'get').mockImplementation(async () => apiResult({
      id: 1, kind: 'task', title: '任务一', status: 'doing', progress: [], links: [], revision: 1,
    }));
    const appRoot = document.createElement('div');
    appRoot.id = 'app';
    document.body.appendChild(appRoot);
    const makeCard = () => {
      const card = document.createElement('article');
      card.setAttribute('data-card-key', 'task:1');
      card.className = 'kanban-card';
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'card-open';
      btn.textContent = '打开卡片';
      card.appendChild(btn);
      return { card, btn };
    };
    const first = makeCard();
    appRoot.appendChild(first.card);
    first.btn.focus();

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/', component: { template: '<div>view</div>' } }],
    });
    await router.push('/board');
    await router.isReady();
    const Host = defineComponent({
      components: { DrawerStack },
      template: '<div><DrawerStack /></div>',
    });
    const wrapper = mount(Host, {
      attachTo: document.body,
      global: { plugins: [createPinia(), router], directives: { 'safe-html': vSafeHtml } },
    });
    try {
      (wrapper.findComponent(DrawerStack).vm as unknown as { push: (r: string) => Promise<unknown> }).push('task:1');
      await flushPromises();
      expect(document.querySelectorAll('.record-drawer')).toHaveLength(1);

      const replacement = makeCard();
      first.card.replaceWith(replacement.card);
      replacement.btn.focus();

      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
      await flushPromises();
      await nextTick();

      expect(document.querySelectorAll('.record-drawer')).toHaveLength(0);
      expect(replacement.card.contains(document.activeElement)).toBe(true);
      expect((document.activeElement as HTMLElement).closest('[data-card-key]')?.getAttribute('data-card-key')).toBe('task:1');

      // Active element already moved to body before push watch runs; lastOutsideFocus keeps the card.
      const firstBtn = replacement.btn;
      firstBtn.focus();
      firstBtn.blur();
      (wrapper.findComponent(DrawerStack).vm as unknown as { push: (r: string) => Promise<unknown> }).push('task:1');
      await flushPromises();
      expect(document.querySelectorAll('.record-drawer')).toHaveLength(1);
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
      await flushPromises();
      await nextTick();
      expect(document.querySelectorAll('.record-drawer')).toHaveLength(0);
      expect(replacement.card.contains(document.activeElement)).toBe(true);
    } finally {
      wrapper.unmount();
      appRoot.remove();
    }
  });

  it('关闭抽屉时卡片稍后重新挂载，短暂重试后焦点仍回到该卡片', async () => {
    vi.spyOn(apiClient, 'get').mockImplementation(async () => apiResult({
      id: 1, kind: 'task', title: '任务一', status: 'doing', progress: [], links: [], revision: 1,
    }));
    const appRoot = document.createElement('div');
    appRoot.id = 'app';
    const card = document.createElement('article');
    card.setAttribute('data-card-key', 'task:1');
    card.innerHTML = '<button type="button" class="card-open">打开</button>';
    appRoot.appendChild(card);
    document.body.appendChild(appRoot);

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/board', component: { template: '<div>view</div>' } }],
    });
    await router.push('/board');
    await router.isReady();
    const Host = defineComponent({
      components: { DrawerStack },
      template: '<div><DrawerStack /></div>',
    });
    const wrapper = mount(Host, {
      attachTo: document.body,
      global: { plugins: [createPinia(), router], directives: { 'safe-html': vSafeHtml } },
    });
    try {
      (card.querySelector('.card-open') as HTMLElement).focus();
      (wrapper.findComponent(DrawerStack).vm as unknown as { push: (r: string) => Promise<unknown> }).push('task:1');
      await flushPromises();
      card.remove();
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
      await flushPromises();
      await nextTick();
      expect(document.querySelectorAll('.record-drawer')).toHaveLength(0);
      expect(document.activeElement).not.toBe(card);

      await new Promise((resolve) => setTimeout(resolve, 25));
      const later = card.cloneNode(true) as HTMLElement;
      appRoot.appendChild(later);
      await new Promise((resolve) => setTimeout(resolve, 120));
      expect(later.contains(document.activeElement)).toBe(true);
    } finally {
      wrapper.unmount();
      appRoot.remove();
    }
  });

  it('卡片已不存在时按 palette trigger、看板新建、app-main/main 顺序回退焦点', async () => {
    vi.spyOn(apiClient, 'get').mockImplementation(async () => apiResult({
      id: 1, kind: 'task', title: '任务一', status: 'doing', progress: [], links: [], revision: 1,
    }));
    const appRoot = document.createElement('div');
    appRoot.id = 'app';
    document.body.appendChild(appRoot);

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/board', component: { template: '<div>view</div>' } }],
    });
    await router.push('/board');
    await router.isReady();
    const Host = defineComponent({
      components: { DrawerStack },
      template: '<div><DrawerStack /></div>',
    });

    for (const expected of ['palette', 'kanban-new', 'app-main', 'main'] as const) {
      appRoot.innerHTML = '';
      const paletteBtn = document.createElement('button');
      paletteBtn.setAttribute('data-palette-trigger', '');
      const newBtn = document.createElement('button');
      newBtn.setAttribute('data-testid', 'kanban-new-btn');
      newBtn.textContent = '新建';
      const appMain = document.createElement('div');
      appMain.className = 'app-main';
      appMain.tabIndex = -1;
      const mainEl = document.createElement('main');
      mainEl.tabIndex = -1;
      if (expected === 'palette') appRoot.appendChild(paletteBtn);
      if (expected === 'palette' || expected === 'kanban-new') appRoot.appendChild(newBtn);
      if (expected !== 'main') appRoot.appendChild(appMain);
      appRoot.appendChild(mainEl);

      const origin = document.createElement('button');
      origin.className = 'card-open';
      document.body.appendChild(origin);
      origin.focus();

      const wrapper = mount(Host, {
        attachTo: document.body,
        global: { plugins: [createPinia(), router], directives: { 'safe-html': vSafeHtml } },
      });
      try {
        (wrapper.findComponent(DrawerStack).vm as unknown as { push: (r: string) => Promise<unknown> }).push('task:1');
        await flushPromises();
        origin.remove();

        document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
        await flushPromises();
        await nextTick();

        if (expected === 'palette') expect(document.activeElement).toBe(paletteBtn);
        if (expected === 'kanban-new') expect(document.activeElement).toBe(newBtn);
        if (expected === 'app-main') expect(document.activeElement).toBe(appMain);
        if (expected === 'main') expect(document.activeElement).toBe(mainEl);
      } finally {
        wrapper.unmount();
        origin.remove();
      }
    }
    appRoot.remove();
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

  it('记录抽屉共享结构：左上关闭→标题，底栏固定末项且详情编辑在右删除在左、编辑保存入底栏', async () => {
    await mountStack('task:1');
    const drawer = document.querySelector<HTMLElement>('.record-drawer[data-endpoint="task:1"]')!;
    expect(drawer.classList.contains('ui-drawer-panel')).toBe(true);
    expect(drawer.classList.contains('ui-drawer-panel--md')).toBe(true);

    const header = drawer.querySelector<HTMLElement>('.ui-drawer-header')!;
    const closeBtn = header.querySelector<HTMLButtonElement>('.ui-close-btn')!;
    expect(header.firstElementChild).toBe(closeBtn);
    const title = header.querySelector('h2.drawer-title')!;
    expect(closeBtn.compareDocumentPosition(title) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    const body = drawer.querySelector<HTMLElement>('.ui-drawer-body')!;
    const footer = drawer.querySelector<HTMLElement>('.ui-drawer-footer')!;
    expect(footer.parentElement).toBe(drawer);
    expect(body.contains(footer)).toBe(false);

    const deleteBtn = footer.querySelector<HTMLButtonElement>('[data-testid="drawer-delete-btn"]')!;
    const editBtn = footer.querySelector<HTMLButtonElement>('[data-testid="drawer-edit-btn"]')!;
    expect(deleteBtn.compareDocumentPosition(editBtn) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(footer.lastElementChild).toBe(editBtn);

    editBtn.click();
    await flushPromises();
    expect(drawer.querySelectorAll('[data-testid="form-save-btn"]')).toHaveLength(1);
    const saveBtn = footer.querySelector<HTMLButtonElement>('[data-testid="form-save-btn"]')!;
    expect(footer.lastElementChild).toBe(saveBtn);
    expect(saveBtn.previousElementSibling?.textContent).toBe('取消');
    expect(body.contains(saveBtn)).toBe(false);
  });
});
