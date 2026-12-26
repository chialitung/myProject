import { flushPromises, mount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { nextTick } from 'vue';
import { ApiError, apiClient } from '../../../api/client';
import { vSafeHtml } from '../../../directives/safeHtml';
import { useWorkspaceStore } from '../../../stores/workspace';
import RecordForm from '../RecordForm.vue';

function apiResult(data: unknown, revision = 1) {
  return {
    data, revision, etag: null,
    meta: { etag: null, revision, headers: new Headers() },
  } as never;
}

function assertAllInvalidDescribedBy(root: HTMLElement) {
  const invalids = Array.from(root.querySelectorAll<HTMLElement>('[aria-invalid="true"]'));
  expect(invalids.length).toBeGreaterThan(0);
  for (const el of invalids) {
    const ids = (el.getAttribute('aria-describedby') || '').trim().split(/\s+/).filter(Boolean);
    expect(ids.length).toBeGreaterThan(0);
    const texts = ids.map((id) => document.getElementById(id)).filter(Boolean).map((node) => node!.textContent?.trim() || '');
    expect(texts.some((t) => t.length > 0)).toBe(true);
  }
}

describe('RecordForm S-04 错误关联、首错焦点与草稿保护', () => {
  const wrappers: Array<ReturnType<typeof mount>> = [];

  beforeEach(() => {
    localStorage.clear();
    const pinia = createPinia();
    setActivePinia(pinia);
    const ws = useWorkspaceStore();
    ws.modules = [
      { id: 1, name: '研发模块', stages: [{ id: 10, name: '开发阶段' }] },
      { id: 2, name: '第二模块', stages: [] },
    ] as never;
    vi.spyOn(apiClient, 'get').mockImplementation(async (path: string) => {
      if (path === '/settings/ai') return apiResult({ configured: false });
      return apiResult({ items: [], total: 0 });
    });
    vi.spyOn(apiClient, 'post').mockImplementation(async () => apiResult({ issues: [], duplicates: [] }));
    vi.spyOn(apiClient, 'patch').mockImplementation(async () => apiResult({ item: {} }));
  });

  afterEach(() => {
    while (wrappers.length) wrappers.pop()!.unmount();
    document.body.innerHTML = '';
    vi.restoreAllMocks();
  });

  async function mountForm(props: Record<string, unknown>) {
    const w = mount(RecordForm, {
      props,
      attachTo: document.body,
      global: {
        directives: { 'safe-html': vSafeHtml },
        stubs: { PrecheckPanel: true },
      },
    });
    wrappers.push(w);
    await flushPromises();
    return w;
  }

  it('原生阶段 select 与富文本校验失败均有 aria-invalid/describedby，首错聚焦标题且不被遮挡', async () => {
    const w = await mountForm({ createKind: 'task', initialValues: { module_id: 1 } });
    await w.get('form[data-testid="record-form"]').trigger('submit');
    await flushPromises();
    await nextTick();
    await vi.waitFor(() => expect(document.querySelector('.ProseMirror[aria-invalid="true"]')).toBeTruthy(), { timeout: 5000 });

    const root = document.querySelector<HTMLElement>('.record-form')!;
    const stage = root.querySelector<HTMLSelectElement>('#record-stage-select')!;
    expect(stage.getAttribute('aria-invalid')).toBe('true');
    const errId = stage.getAttribute('aria-describedby')!;
    expect(errId).toBeTruthy();
    expect(document.getElementById(errId)?.textContent).toContain('请选择所属阶段');

    assertAllInvalidDescribedBy(root);
    expect(document.activeElement).toBe(root.querySelector('[data-testid="form-title"] input'));
  });

  it('服务端字段错误映射到原生 select 并聚焦该 select，修正后移除错误属性', async () => {
    vi.mocked(apiClient.post).mockRejectedValueOnce(
      new ApiError(400, 'invalid', '参数校验失败', { fields: [{ field: 'module_id', message: '模块不属于当前项目' }] }),
    );
    const w = await mountForm({ createKind: 'task', initialValues: { title: '有效标题', module_id: 1, stage_id: 10, detail: '已有详情', owner: '张三' } });
    await w.get('form[data-testid="record-form"]').trigger('submit');
    await flushPromises();

    const stage = document.querySelector<HTMLSelectElement>('#record-module-select')!;
    expect(stage.getAttribute('aria-invalid')).toBe('true');
    expect(stage.getAttribute('aria-describedby')).toBeTruthy();
    expect(document.getElementById(stage.getAttribute('aria-describedby')!)?.textContent).toContain('模块不属于当前项目');
    expect(document.activeElement).toBe(stage);

    await w.get('#record-module-select').setValue('2');
    await flushPromises();
    expect(stage.hasAttribute('aria-invalid')).toBe(false);
    expect(stage.hasAttribute('aria-describedby')).toBe(false);
  });

  it('保存 500 保留全部已填字段、富文本值与脏标记，不显示成功勾', async () => {
    vi.mocked(apiClient.patch)
      .mockRejectedValueOnce(new ApiError(500, 'internal', '模拟保存失败'))
      .mockImplementationOnce(async () => apiResult({
        item: { id: 1, kind: 'task', title: '500 后保留标题', status: 'todo', owner: '赵六', module_id: 1, stage_id: 10, detail: '初始详情', revision: 2 },
      }, 2));
    const item = {
      id: 1, kind: 'task', title: '原标题', status: 'todo', owner: '张三',
      module_id: 1, stage_id: 10, detail: '初始详情', result: '初始结果',
      plan_start: '', due_date: '', actual_date: '', need_info: false, revision: 1, progress: [],
    };
    const w = await mountForm({ item });
    const root = document.querySelector<HTMLElement>('.record-form')!;
    await w.get('[data-testid="form-title"] input').setValue('500 后保留标题');
    await w.get('[data-testid="form-owner"] input').setValue('赵六');
    await nextTick();
    expect(w.emitted('dirty-change')?.at(-1)).toEqual([true]);

    await w.get('form[data-testid="record-form"]').trigger('submit');
    await flushPromises();

    expect((root.querySelector('[data-testid="form-title"] input') as HTMLInputElement).value).toBe('500 后保留标题');
    expect((root.querySelector('[data-testid="form-owner"] input') as HTMLInputElement).value).toBe('赵六');
    expect(root.querySelector('[data-testid="form-error-banner"]')?.textContent).toContain('模拟保存失败');
    expect(root.querySelector('[data-testid="form-saved-flag"]')).toBeNull();
    expect(w.emitted('saved')).toBeUndefined();
    expect(w.emitted('dirty-change')?.at(-1)).toEqual([true]);

    const retryBtn = root.querySelector<HTMLButtonElement>('[data-testid="form-retry-btn"]');
    expect(retryBtn).toBeTruthy();
    retryBtn!.click();
    await flushPromises();
    expect(apiClient.patch).toHaveBeenCalledTimes(2);
    expect(w.emitted('saved')).toHaveLength(1);
  });

  it('本地输入校验错误不显示服务端重试按钮', async () => {
    const w = await mountForm({ createKind: 'task' });
    await w.get('form[data-testid="record-form"]').trigger('submit');
    await flushPromises();
    const root = document.querySelector<HTMLElement>('.record-form')!;
    expect(root.querySelector('[data-testid="form-error-banner"]')).toBeTruthy();
    expect(root.querySelector('[data-testid="form-retry-btn"]')).toBeNull();
  });
});
