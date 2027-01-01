import { flushPromises, mount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { nextTick } from 'vue';
import { ApiError, apiClient } from '../../../api/client';
import { vSafeHtml } from '../../../directives/safeHtml';
import { useWorkspaceStore } from '../../../stores/workspace';
import RecordForm from '../../../features/records/RecordForm.vue';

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
      return apiResult({
        items: [
          { id: 5, kind: 'task', title: '关联任务A', status: 'todo', owner: '张三' },
          { id: 6, kind: 'task', title: '完成任务B', status: 'done', owner: '李四' },
        ],
        total: 2,
      });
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

  it('服务端 agenda_type、关联任务/风险、补录项、日期与富文本错误均有真实错误节点且不受无关编辑影响', async () => {
    vi.mocked(apiClient.post).mockRejectedValueOnce(new ApiError(400, 'invalid', '字段校验失败', {
      fields: [
        { field: 'agenda_type', message: '事项类型不被允许' },
        { field: 'task_ids', message: '关联工作项无效' },
        { field: 'risk_ids', message: '关联风险无效' },
        { field: 'completion_task_id', message: '补录工作项不符合条件' },
        { field: 'owner', message: '负责人不是有效干系人' },
        { field: 'due_date', message: '截止日期超出允许范围' },
        { field: 'conclusion', message: '结论长度不符合要求' },
      ],
    }));
    const w = await mountForm({ createKind: 'agenda', initialValues: { title: '初始事项标题' } });
    await w.get('form[data-testid="record-form"]').trigger('submit');
    await flushPromises();

    const selectors = [
      '#agenda-type-select',
      '[data-testid="form-task-ids"] input[type="checkbox"]',
      '[data-testid="form-risk-ids"] input[type="checkbox"]',
      '#agenda-completion-task',
      '[data-testid="form-owner"] input',
      '[data-testid="form-agenda-due"] input',
    ];
    for (const sel of selectors) {
      const el = document.querySelector<HTMLElement>(sel)!;
      expect(el, sel).toBeTruthy();
      expect(el.getAttribute('aria-invalid'), sel).toBe('true');
      const ids = (el.getAttribute('aria-describedby') || '').split(/\s+/).filter(Boolean);
      expect(ids.length, sel).toBeGreaterThan(0);
      expect(ids.every((id) => document.getElementById(id) !== null), sel).toBe(true);
      expect(ids.some((id) => (document.getElementById(id)?.textContent || '').trim().length > 0), sel).toBe(true);
    }
    const concl = document.querySelector<HTMLElement>('.ProseMirror[aria-label="结论"]')!;
    expect(concl).toBeTruthy();
    expect(concl.getAttribute('aria-invalid')).toBe('true');
    expect(document.getElementById(concl.getAttribute('aria-describedby')!)?.textContent).toContain('结论长度');
    expect(document.getElementById('agenda-type-select')?.getAttribute('aria-describedby')).toBeTruthy();
    const agendaTypeErrId = document.getElementById('agenda-type-select')!.getAttribute('aria-describedby')!;
    expect(document.getElementById(agendaTypeErrId)?.textContent).toContain('事项类型不被允许');
    assertAllInvalidDescribedBy(document.querySelector<HTMLElement>('.record-form')!);

    await w.get('[data-testid="form-title"] input').setValue('只改无关标题');
    await flushPromises();
    for (const sel of selectors) {
      expect(document.querySelector<HTMLElement>(sel)!.getAttribute('aria-invalid'), `unrelated:${sel}`).toBe('true');
    }

    await w.get('[data-testid="form-owner"] input').setValue('新负责人');
    await flushPromises();
    expect(document.querySelector<HTMLElement>('[data-testid="form-owner"] input')!.hasAttribute('aria-invalid')).toBe(false);
    expect(document.querySelector<HTMLElement>('#agenda-type-select')!.getAttribute('aria-invalid')).toBe('true');

    await w.get('#agenda-type-select').setValue('communicate');
    await flushPromises();
    expect(document.getElementById(agendaTypeErrId)).toBeNull();
  });

  it('风险服务端 due_date 映射到风险日期控件，action 与 task_id 错误均可关联并仅本字段清除', async () => {
    vi.mocked(apiClient.patch).mockRejectedValueOnce(new ApiError(400, 'invalid', '字段校验失败', {
      fields: [
        { field: 'due_date', message: '风险日期必须在工作日' },
        { field: 'action', message: '应对措施需更具体' },
        { field: 'task_id', message: '归属工作项阶段不一致' },
      ],
    }));
    const w = await mountForm({
      item: { id: 2, kind: 'risk', title: '风险标题', desc: '风险描述', status: 'open', due: '2027-01-05', action: '', task_id: null, module_id: 1, revision: 1 },
    });
    await w.get('[data-testid="form-owner"] input').setValue('王工');
    await w.get('form[data-testid="record-form"]').trigger('submit');
    await flushPromises();

    const dueInput = document.querySelector<HTMLInputElement>('[data-testid="form-risk-due"] input')!;
    const taskSel = document.querySelector<HTMLSelectElement>('#risk-task-select')!;
    expect(dueInput.getAttribute('aria-invalid')).toBe('true');
    expect(document.getElementById(dueInput.getAttribute('aria-describedby')!)?.textContent).toContain('风险日期');
    expect(taskSel.getAttribute('aria-invalid')).toBe('true');
    expect(document.getElementById(taskSel.getAttribute('aria-describedby')!)?.textContent).toContain('归属工作项');
    assertAllInvalidDescribedBy(document.querySelector<HTMLElement>('.record-form')!);

    await w.get('[data-testid="form-title"] input').setValue('修改无关风险标题');
    await flushPromises();
    expect(dueInput.getAttribute('aria-invalid')).toBe('true');
    expect(taskSel.getAttribute('aria-invalid')).toBe('true');

    await w.get('[data-testid="form-risk-due"] input').setValue('2027-01-12');
    await flushPromises();
    expect(dueInput.hasAttribute('aria-invalid')).toBe(false);
    expect(taskSel.getAttribute('aria-invalid')).toBe('true');
  });

  it('保存时缺少进展日期标记日期输入并聚焦日期而非正文；进展正文缺失聚焦正文', async () => {
    const w = await mountForm({
      createKind: 'task',
      initialValues: { title: '任务标题', module_id: 1, stage_id: 10, detail: '详情内容', owner: '张三' },
    });
    const progressDate = w.get('[data-testid="progress-date"]');
    const progressBody = w.get('[data-testid="progress-body"]');
    await progressBody.setValue('只有正文没有日期');
    await progressDate.setValue('');
    await w.get('form[data-testid="record-form"]').trigger('submit');
    await flushPromises();

    const dateEl = progressDate.element as HTMLInputElement;
    expect(dateEl.getAttribute('aria-invalid')).toBe('true');
    expect(document.getElementById(dateEl.getAttribute('aria-describedby')!)?.textContent).toContain('进展日期');
    expect(document.activeElement).toBe(dateEl);

    await progressDate.setValue('2027-01-08');
    expect(dateEl.hasAttribute('aria-invalid')).toBe(false);
    await progressBody.setValue('');
    await w.get('[data-testid="progress-add"]').trigger('click');
    await flushPromises();
    const bodyEl = progressBody.element as HTMLInputElement;
    expect(bodyEl.getAttribute('aria-invalid')).toBe('true');
    expect(document.getElementById(bodyEl.getAttribute('aria-describedby')!)?.textContent).toContain('进展内容');
    expect(document.activeElement).toBe(bodyEl);
    expect(vi.mocked(apiClient.post).mock.calls.some((c) => c[0] === '/records')).toBe(false);
  });


  it('行内进展仅标记实际无效字段并在主保存与行内保存后聚焦对应控件', async () => {
    const w = await mountForm({
      item: {
        id: 1, kind: 'task', title: '原标题', status: 'todo', owner: '张三',
        module_id: 1, stage_id: 10, detail: '初始详情', result: '',
        plan_start: '', due_date: '', actual_date: '', need_info: false, revision: 1,
        progress: [{ id: 'p1', date: '2027-01-06', body: '初始进展正文' }],
      },
    });
    await w.get('[data-testid="progress-edit"]').trigger('click');
    await flushPromises();
    const card = w.find('.progress-item.is-editing');
    expect(card.exists()).toBe(true);
    await vi.waitFor(() => expect(card.element.querySelector('.ProseMirror')).toBeTruthy(), { timeout: 5000 });
    const bodyRte = w.findAllComponents({ name: 'RichTextEditor' }).find((c) => card.element.contains(c.element as Element))!;
    expect(bodyRte).toBeTruthy();

    const dateEl = () => card.element.querySelector('input[type="date"]') as HTMLInputElement;
    const bodyEl = () => card.element.querySelector('.ProseMirror') as HTMLElement;

    // 场景 A：正文空、日期有效，走主 form-save-btn（handleSave）路径
    bodyRte.vm.$emit('update:modelValue', '');
    await flushPromises();
    expect(await (w.vm as unknown as { save: () => Promise<boolean> }).save()).toBe(false);
    expect(dateEl().getAttribute('aria-invalid')).toBeNull();
    expect(dateEl().getAttribute('aria-describedby')).toBeNull();
    expect(bodyEl().getAttribute('aria-invalid')).toBe('true');
    const bodyDescId = bodyEl().getAttribute('aria-describedby')!;
    expect(document.getElementById(bodyDescId)?.textContent).toContain('进展内容不能为空');
    expect(document.activeElement).toBe(bodyEl());
    expect(apiClient.patch).not.toHaveBeenCalled();

    // 本字段修改才清除：改无关标题不清除，改正文清除
    await w.get('[data-testid="form-title"] input').setValue('改无关主标题');
    await flushPromises();
    expect(bodyEl().getAttribute('aria-invalid')).toBe('true');
    bodyRte.vm.$emit('update:modelValue', '补回的正文');
    await flushPromises();
    expect(bodyEl().getAttribute('aria-invalid')).toBeNull();

    // 场景 B：日期空、正文有效，走主保存路径
    await card.find('input[type="date"]').setValue('');
    expect(await (w.vm as unknown as { save: () => Promise<boolean> }).save()).toBe(false);
    expect(dateEl().getAttribute('aria-invalid')).toBe('true');
    expect(document.getElementById(dateEl().getAttribute('aria-describedby')!)?.textContent).toContain('进展日期不能为空');
    expect(bodyEl().getAttribute('aria-invalid')).toBeNull();
    expect(document.activeElement).toBe(dateEl());
    expect(apiClient.patch).not.toHaveBeenCalled();

    // 行内保存按钮路径：正文空、日期有效与日期空、正文有效
    await card.find('input[type="date"]').setValue('2027-01-06');
    bodyRte.vm.$emit('update:modelValue', '');
    await flushPromises();
    await card.get('[data-testid="progress-edit-save"]').trigger('click');
    await flushPromises();
    expect(dateEl().getAttribute('aria-invalid')).toBeNull();
    expect(bodyEl().getAttribute('aria-invalid')).toBe('true');
    expect(document.activeElement).toBe(bodyEl());

    bodyRte.vm.$emit('update:modelValue', '有效正文');
    await card.find('input[type="date"]').setValue('');
    await flushPromises();
    await card.get('[data-testid="progress-edit-save"]').trigger('click');
    await flushPromises();
    expect(dateEl().getAttribute('aria-invalid')).toBe('true');
    expect(bodyEl().getAttribute('aria-invalid')).toBeNull();
    expect(document.activeElement).toBe(dateEl());
    expect(apiClient.patch).not.toHaveBeenCalled();
  });
});
