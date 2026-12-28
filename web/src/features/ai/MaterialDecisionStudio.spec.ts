import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import type { VueWrapper } from '@vue/test-utils';
import { createPinia } from 'pinia';
import { createMemoryHistory, createRouter } from 'vue-router';
import type { AiJobData, MaterialCandidate, MaterialReviewItem, MaterialReviewRelation } from '../../api/ai';
import MaterialStudio from './MaterialStudio.vue';

const apiMocks = vi.hoisted(() => ({
  applyMaterial: vi.fn(),
  recordMaterialDecisions: vi.fn(),
  cancelAiJob: vi.fn(),
  createMaterialJob: vi.fn(),
  freshWorkspaceRevision: vi.fn(),
  getAiJob: vi.fn(),
  getAiSettings: vi.fn(),
  previewMaterialReview: vi.fn(),
  resumeAiJob: vi.fn(),
}));

vi.mock('../../api/ai', () => apiMocks);
vi.mock('../../api/requirements', () => ({
  fetchRequirements: vi.fn().mockResolvedValue({ data: { items: [] } }),
}));

function cand(id: string, patch: Partial<MaterialCandidate> = {}): MaterialCandidate {
  return {
    candidate_id: id,
    status: 'accepted',
    kind: 'task',
    title: `候选${id}`,
    data: { title: `候选${id}`, detail: `详情${id}`, owner: '张三' },
    evidence_quote: `证据${id}`,
    evidences: [{ quote: `证据${id}`, start: 0, end: 4 }],
    reasons: [{ code: 'ok', message: '证据明确' }],
    ...patch,
  };
}

function previewItem(id: string, patch: Partial<MaterialReviewItem> = {}): MaterialReviewItem {
  return {
    candidate_id: id,
    kind: 'task',
    operation: 'create',
    target: null,
    before: { owner: '张三' },
    after: { owner: '李四' },
    diff: [
      { field: 'owner', label: '负责人', before: '张三', after: '李四' },
      { field: 'due_date', label: '截止日期', before: '—', after: '2027-01-20' },
      { field: 'extra', label: '第三字段', before: 'a', after: 'b' },
    ],
    existing_relations: [{ src: 'task:1', dst: 'task:99', type: 'depends_on', src_label: '已有任务A', dst_label: '已有任务B' }],
    issues: [{ field: 'owner', severity: 'warning', code: 'w1', message: '负责人建议复核' }],
    duplicates: [{ title: '相似任务标题' }],
    can_apply: true,
    ...patch,
  };
}

function jobData(id: string, candidates: MaterialCandidate[], status = 'succeeded'): AiJobData {
  return {
    job_id: id,
    kind: 'ai.material',
    status,
    progress: status === 'succeeded' ? 1 : 0.3,
    progress_message: status === 'succeeded' ? '整理完成' : '正在抽取',
    error: null,
    result: { text: '证据c1原文内容 证据c2原文内容', candidates, rejected_candidates: [], relations: [{ src: 'c1', dst: 'task:9', type: 'depends_on' }] },
    candidates,
    counts: { accepted: candidates.length, needs_review: 0, rejected: 0, total: candidates.length },
    failed_chunks: [],
    steps: [],
    usage: { settled_calls: 1, prompt_tokens: 10, completion_tokens: 10, tokens: 20, cost_yuan: 0.001 },
  };
}

function previewData(candidates: MaterialCandidate[]) {
  const relations: MaterialReviewRelation[] = [
    { src: 'c1', dst: 'task:9', type: 'depends_on', src_label: '新建联调任务', dst_label: '已有任务 #9', exists: false },
  ];
  return {
    job_id: 'job-review-1',
    items: candidates.map((c, idx) => previewItem(c.candidate_id, c.candidate_id === 'c3' ? { can_apply: false } : {
      operation: idx === 1 ? 'update' : 'create',
    })),
    relations,
  };
}

const mountedWrappers: VueWrapper[] = [];

async function mountStudio(job: AiJobData) {
  const pinia = createPinia();
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/ai/material', component: { template: '<div />' } }],
  });
  await router.push('/ai/material');
  const { useWorkspaceStore } = await import('../../stores/workspace');
  const ws = useWorkspaceStore(pinia);
  ws.modules = [{ id: 1, name: '研发模块', stages: [{ id: 10, name: '开发' }] }] as never;

  apiMocks.getAiJob.mockResolvedValue({ data: job, revision: 7 });
  apiMocks.previewMaterialReview.mockResolvedValue({ data: previewData(job.candidates), revision: 7 });

  const wrapper = mount(MaterialStudio, {
    global: { plugins: [pinia, router], stubs: { ImportHistory: true } },
  });
  mountedWrappers.push(wrapper);
  await flushPromises();
  return wrapper;
}

async function startSeededJob(wrapper: VueWrapper) {
  await wrapper.get('[data-testid="material-text"]').setValue('证据c1原文内容 证据c2原文内容');
  await wrapper.get('[data-testid="material-start"]').trigger('click');
  bodyEl<HTMLButtonElement>('[data-testid="confirm-analysis"]')!.click();
  await flushPromises();
  await flushPromises();
}

function bodyEl<T extends Element = HTMLElement>(selector: string): T | null {
  return document.body.querySelector(selector) as T | null;
}

function setNativeInput(el: HTMLInputElement | HTMLTextAreaElement, value: string) {
  el.value = value;
  el.dispatchEvent(new Event('input', { bubbles: true }));
}

describe('MaterialStudio human decision review', () => {
  beforeEach(() => {
    vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockImplementation(function (this: HTMLElement) {
      return this.classList.contains('candidate-virtual-scroll') ? 680 : 0;
    });
    vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockImplementation(function (this: HTMLElement) {
      return this.classList.contains('candidate-virtual-scroll') ? 720 : 0;
    });
    vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockImplementation(function (this: HTMLElement) {
      if (this.classList.contains('candidate-virtual-scroll')) return 680;
      if (this.classList.contains('virtual-row')) return this.querySelector('.cand-group-head') ? 44 : 200;
      return 0;
    });
    localStorage.clear();
    localStorage.setItem('tm2.activeEnvironment', 'test');
    for (const fn of Object.values(apiMocks)) fn.mockReset();
    apiMocks.getAiSettings.mockResolvedValue({ data: { is_external: false, input_price_yuan_per_million: 2 } });
    apiMocks.freshWorkspaceRevision.mockResolvedValue(7);
    apiMocks.createMaterialJob.mockResolvedValue({ data: { job_id: 'job-review-1', status: 'queued' }, revision: 7 });
  });

  afterEach(() => {
    for (const w of mountedWrappers.splice(0)) w.unmount();
    localStorage.clear();
  });

  it('starts all pending, separates batch checkboxes from decisions, and restores accept/reject', async () => {
    const list = [
      cand('c1'),
      cand('c2', { status: 'needs_review' }),
      cand('c3', { kind: 'requirement', operation: 'update' }),
    ];
    const wrapper = await mountStudio(jobData('job-review-1', list));
    expect(wrapper.find('[data-testid="material-action-bar"]').exists()).toBe(false);
    await startSeededJob(wrapper);

    expect(wrapper.find('[data-testid="material-action-bar"]').exists()).toBe(true);
    expect(wrapper.get('[data-testid="material-action-bar"]').text()).not.toContain('失败项保持已采纳可重试');
    expect(wrapper.get('[data-kind-badge="task"]').text()).toBe('工作');
    expect(wrapper.get('[data-testid="count-pending"]').text()).toBe('3');
    expect(wrapper.get('[data-testid="count-accepted"]').text()).toBe('0');
    expect(wrapper.get<HTMLButtonElement>('[data-testid="material-apply"]').attributes('disabled')).toBeDefined();

    const c1 = wrapper.get('[data-cid="c1"]');
    await c1.get('.cand-checkbox').setValue(true);
    expect(wrapper.get('[data-testid="count-accepted"]').text()).toBe('0');
    await wrapper.get('[data-testid="batch-accept"]').trigger('click');
    expect(wrapper.get('[data-testid="count-accepted"]').text()).toBe('1');

    await wrapper.get('[data-testid="tab-accepted"]').trigger('click');
    expect(wrapper.get('[data-cid="c1"]').attributes('data-decision')).toBe('accepted');
    await wrapper.get('[data-cid="c1"]').get('[data-testid="decision-reject"]').trigger('click');
    expect(wrapper.get('[data-testid="count-accepted"]').text()).toBe('0');

    await wrapper.get('[data-testid="tab-pending"]').trigger('click');
    await wrapper.get('[data-cid="c2"]').get('[data-testid="decision-reject"]').trigger('click');
    await wrapper.get('[data-testid="tab-rejected"]').trigger('click');
    const rejectedCard = wrapper.get('[data-cid="c2"]');
    expect(rejectedCard.text()).toContain('重新采纳');
    await rejectedCard.get('[data-testid="decision-accept"]').trigger('click');
    expect(wrapper.get('[data-testid="count-accepted"]').text()).toBe('1');

    await flushPromises();
    expect(apiMocks.recordMaterialDecisions.mock.calls).toEqual([
      ['job-review-1', [{ candidate_id: 'c1', decision: 'accepted' }]],
      ['job-review-1', [{ candidate_id: 'c1', decision: 'rejected' }]],
      ['job-review-1', [{ candidate_id: 'c2', decision: 'rejected' }]],
      ['job-review-1', [{ candidate_id: 'c2', decision: 'accepted' }]],
    ]);
    await wrapper.get('[data-testid="tab-pending"]').trigger('click');
    expect(wrapper.find('[data-testid="select-high-trust"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="batch-pending"]').exists()).toBe(false);
    expect(wrapper.get('[data-testid="count-accepted"]').text()).toBe('1');
    expect(wrapper.get('[data-testid="count-pending"]').text()).toBe('1');
  });

  it('opens high-density drawer, edits drafts, closes with Escape and restores after unmount without overwriting drafts', async () => {
    const list = [cand('c1'), cand('c2', { status: 'needs_review' })];
    const first = await mountStudio(jobData('job-review-1', list));
    await startSeededJob(first);

    const detailBtn = first.get('[data-cid="c1"]').get('[data-testid="card-detail"]');
    await detailBtn.trigger('click');
    await flushPromises();

    const drawerBody = bodyEl('[data-testid="material-decision-drawer-body"]')!;
    expect(drawerBody).toBeTruthy();
    expect(drawerBody.textContent).toContain('负责人建议复核');
    expect(drawerBody.textContent).toContain('相似任务标题');
    expect(drawerBody.textContent).toContain('已有任务A');
    expect(drawerBody.textContent).toContain('新建联调任务');
    expect(drawerBody.querySelectorAll('[data-testid="drawer-diff-row"]')).toHaveLength(3);

    expect(drawerBody.querySelector('[data-testid="drawer-read"]')).toBeTruthy();
    drawerBody.querySelector<HTMLButtonElement>('[data-read-field="title"]')!.click();
    await flushPromises();
    const titleInput = drawerBody.querySelector<HTMLInputElement>('[data-field="title"]')!;
    setNativeInput(titleInput, '持久化后的标题');
    await flushPromises();
    (bodyEl('[data-testid="drawer-accept"]') as HTMLButtonElement).click();
    await flushPromises();
    expect(first.get('[data-testid="count-accepted"]').text()).toBe('1');

    // Escape closes drawer on a still-visible card and restores focus
    await first.get('[data-testid="tab-all"]').trigger('click');
    const c2Detail = first.get('[data-cid="c2"]').get('[data-testid="card-detail"]');
    await c2Detail.trigger('click');
    await flushPromises();
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
    await flushPromises();
    expect(bodyEl('[data-testid="material-decision-drawer-body"]')).toBeNull();

    first.unmount();
    const keys = Object.keys(localStorage);
    expect(keys.some((k) => k.startsWith('tm2.materialReview.test.job-review-1'))).toBe(true);
    expect(keys.some((k) => k === 'tm2.materialReview.job-review-1')).toBe(false);

    const second = await mountStudio(jobData('job-review-1', list));
    const resumeBtn = second.get('[data-testid="resume-last-review"]');
    await resumeBtn.trigger('click');
    await flushPromises();
    await flushPromises();

    expect(apiMocks.getAiJob).toHaveBeenLastCalledWith('job-review-1');
    expect(second.get('[data-testid="count-accepted"]').text()).toBe('1');
    await second.get('[data-testid="tab-all"]').trigger('click');
    const c1Card = second.get('[data-cid="c1"]');
    expect(c1Card.text()).toContain('持久化后的标题');
    await c1Card.get('[data-testid="card-detail"]').trigger('click');
    await flushPromises();
    expect(bodyEl<HTMLInputElement>('[data-field="title"]')!.value).toBe('持久化后的标题');
  });

  it('keeps failed items accepted for retry and sends only unapplied accepted items on retry', async () => {
    const list = [cand('c1'), cand('c2')];
    const wrapper = await mountStudio(jobData('job-review-1', list));
    await startSeededJob(wrapper);

    apiMocks.applyMaterial
      .mockResolvedValueOnce({
        data: {
          job_id: 'job-review-1', applied_count: 1, failed_count: 1,
          results: [
            { candidate_id: 'c1', status: 'applied', kind: 'task', id: 101 },
            { candidate_id: 'c2', status: 'failed', kind: 'task', error: '负责人冲突' },
          ],
        },
        revision: 8,
      })
      .mockResolvedValueOnce({
        data: {
          job_id: 'job-review-1', applied_count: 1, failed_count: 0,
          results: [{ candidate_id: 'c2', status: 'applied', kind: 'task', id: 102 }],
        },
        revision: 9,
      });

    await wrapper.get('[data-testid="select-all-visible"]').setValue(true);
    await wrapper.get('[data-testid="batch-accept"]').trigger('click');
    expect(wrapper.get('[data-testid="material-action-bar"]').text()).not.toContain('失败项保持已采纳可重试');
    await wrapper.get('[data-testid="material-apply"]').trigger('click');
    await flushPromises();
    await flushPromises();

    expect(wrapper.get('[data-testid="material-action-bar"]').text()).toContain('失败项保持已采纳可重试');
    const vm = wrapper.vm as unknown as { appliedIds: string[]; decisions: Record<string, string> };
    expect(vm.appliedIds).toEqual(['c1']);
    expect(vm.decisions.c2).toBe('accepted');
    expect(wrapper.get('[data-testid="count-applied"]').text()).toBe('1');

    await wrapper.get('[data-testid="material-retry-failed"]').trigger('click');
    await flushPromises();
    await flushPromises();

    expect(apiMocks.applyMaterial).toHaveBeenCalledTimes(2);
    const secondBody = apiMocks.applyMaterial.mock.calls[1][0] as { selected: Array<{ candidate_id: string }> };
    expect(secondBody.selected.map((s) => s.candidate_id)).toEqual(['c2']);
    expect(vm.appliedIds.sort()).toEqual(['c1', 'c2']);
    expect(wrapper.get('[data-testid="material-apply-receipt"]').text()).toContain('成功 2 条，失败 0 条');
    expect(wrapper.get('[data-testid="material-action-bar"]').text()).not.toContain('失败项保持已采纳可重试');
  });

  it('windows large result lists with unique candidate keys and finds offscreen items via search', async () => {
    const many = Array.from({ length: 300 }, (_, i) => cand(`bulk-${i}`, { title: `批量候选${i}` }));
    const wrapper = await mountStudio(jobData('job-review-1', many));
    await startSeededJob(wrapper);

    const renderedIds = wrapper.findAll('[data-testid="material-decision-card"]').map((el) => el.attributes('data-cid'));
    expect(renderedIds.length).toBeLessThan(60);
    expect(new Set(renderedIds).size).toBe(renderedIds.length);

    await wrapper.get('[data-testid="review-search"]').setValue('批量候选250');
    await flushPromises();
    const filtered = wrapper.findAll('[data-testid="material-decision-card"]');
    expect(filtered).toHaveLength(1);
    expect(filtered[0].attributes('data-cid')).toBe('bulk-250');
  });

  it('merges cluster candidates inside the drawer and resolves merge conflicts', async () => {
    const list = [
      cand('m1', { cluster_id: 'cl-1', data: { title: '合并主项', detail: '内容A', owner: '张三' } }),
      cand('m2', { cluster_id: 'cl-1', data: { title: '合并次项', detail: '内容B', owner: '李四' } }),
    ];
    const wrapper = await mountStudio(jobData('job-review-1', list));
    await startSeededJob(wrapper);

    await wrapper.get('[data-cid="m1"]').get('[data-testid="card-detail"]').trigger('click');
    await flushPromises();
    (bodyEl('[data-testid="merge-cluster"]') as HTMLButtonElement).click();
    await flushPromises();

    const conflictSelect = bodyEl<HTMLSelectElement>('[data-testid="merge-conflict-select"]');
    expect(conflictSelect).toBeTruthy();
    conflictSelect!.value = '李四';
    conflictSelect!.dispatchEvent(new Event('change', { bubbles: true }));
    await flushPromises();

    expect(bodyEl('[data-testid="merge-conflict-select"]')).toBeNull();
    const vm = wrapper.vm as unknown as { drafts: Record<string, { owner: string }> };
    expect(vm.drafts.m1.owner).toBe('李四');
    expect(bodyEl('[data-testid="material-decision-drawer-body"]')!.textContent).toContain('已合并 2 项');
  });

  it('debounces single-item preview with overrides, updates drawer diff and ignores stale full response for edited item', async () => {
    const list = [cand('c1'), cand('c2')];
    let resolveFull!: (value: { data: ReturnType<typeof previewData> }) => void;
    const fullPromise = new Promise<{ data: ReturnType<typeof previewData> }>((r) => { resolveFull = r; });

    const wrapper = await mountStudio(jobData('job-review-1', list));
    apiMocks.previewMaterialReview.mockImplementation(async (body: {
      selected?: Array<{ candidate_id: string; overrides?: Record<string, unknown> }>;
    }) => {
      if (!body.selected) return fullPromise;
      const cid = body.selected[0].candidate_id;
      const afterOwner = String(body.selected[0].overrides?.owner ?? '');
      const item = previewItem(cid, {
        diff: [{ field: 'owner', label: '负责人', before: '张三', after: `单项新值-${afterOwner}` }],
      });
      return { data: { job_id: 'job-review-1', items: [item], relations: [] } };
    });
    await startSeededJob(wrapper);
    expect(apiMocks.previewMaterialReview).toHaveBeenCalledTimes(1);

    await wrapper.get('[data-cid="c1"]').get('[data-testid="card-detail"]').trigger('click');
    await flushPromises();
    bodyEl<HTMLButtonElement>('[data-read-field="owner"]')!.click();
    await flushPromises();
    const ownerInput = bodyEl<HTMLInputElement>('input[data-field="owner"]')!;
    setNativeInput(ownerInput, '第一次输入');
    setNativeInput(ownerInput, '王五最终');
    await flushPromises();

    await new Promise((r) => setTimeout(r, 420));
    await flushPromises();

    expect(apiMocks.previewMaterialReview).toHaveBeenCalledTimes(2);
    const singleBody = apiMocks.previewMaterialReview.mock.calls[1][0] as {
      job_id: string;
      selected?: Array<{ candidate_id: string; overrides?: Record<string, unknown> }>;
    };
    expect(singleBody.job_id).toBe('job-review-1');
    expect(singleBody.selected).toHaveLength(1);
    expect(singleBody.selected![0].candidate_id).toBe('c1');
    expect(singleBody.selected![0].overrides?.owner).toBe('王五最终');
    expect(bodyEl('[data-testid="drawer-diff"]')!.textContent).toContain('单项新值-王五最终');

    const staleItems = [
      previewItem('c1', { diff: [{ field: 'owner', label: '负责人', before: '张三', after: '陈旧全量结果' }] }),
      previewItem('c2', { diff: [{ field: 'owner', label: '负责人', before: '张三', after: '全量c2新值' }] }),
    ];
    resolveFull({ data: { job_id: 'job-review-1', items: staleItems, relations: [] } });
    await flushPromises();
    await flushPromises();

    const diffText = bodyEl('[data-testid="drawer-diff"]')!.textContent ?? '';
    expect(diffText).toContain('单项新值-王五最终');
    expect(diffText).not.toContain('陈旧全量结果');
    expect(wrapper.get('[data-cid="c2"]').text()).toContain('全量c2新值');
  });

  it('saves last pointer immediately after create and keeps current review when creation fails', async () => {
    const list = [cand('c_old')];
    const jobA = jobData('job-review-1', list);
    const wrapper = await mountStudio(jobA);
    await startSeededJob(wrapper);
    await wrapper.get('[data-cid="c_old"]').get('[data-testid="decision-accept"]').trigger('click');
    await flushPromises();
    expect(wrapper.get('[data-testid="count-accepted"]').text()).toBe('1');

    (wrapper.vm as unknown as { newImport: () => void }).newImport();
    await flushPromises();
    apiMocks.createMaterialJob.mockRejectedValueOnce(new Error('创建接口暂不可用'));
    await wrapper.get('[data-testid="material-text"]').setValue('新的会议材料内容');
    await wrapper.get('[data-testid="material-start"]').trigger('click');
    bodyEl<HTMLButtonElement>('[data-testid="confirm-analysis"]')!.click();
    await flushPromises();

    expect(wrapper.get('[data-testid="material-error"]').text()).toContain('创建接口暂不可用');
    expect(wrapper.find('[data-testid="resume-last-review"]').exists()).toBe(true);
    expect(JSON.parse(localStorage.getItem('tm2.materialReview.test.last')!).jobId).toBe('job-review-1');

    const runningNew: AiJobData = { ...jobData('job-running-new', []), status: 'running', progress: 0.2, result: null, candidates: [] };
    apiMocks.getAiJob.mockImplementation(async (id: string) => ({ data: id === 'job-running-new' ? runningNew : jobA, revision: 7 }));
    apiMocks.createMaterialJob.mockResolvedValueOnce({ data: { job_id: 'job-running-new', status: 'running' }, revision: 8 });
    await wrapper.get('[data-testid="material-text"]').setValue('运行中的新任务原文');
    await wrapper.get('[data-testid="material-start"]').trigger('click');
    bodyEl<HTMLButtonElement>('[data-testid="confirm-analysis"]')!.click();
    await flushPromises();
    await flushPromises();

    const lastRaw = localStorage.getItem('tm2.materialReview.test.last');
    expect(lastRaw).toBeTruthy();
    const pointer = JSON.parse(lastRaw!) as { jobId: string; updatedAt: string };
    expect(pointer.jobId).toBe('job-running-new');
    expect(pointer.updatedAt).toBeTruthy();
    expect(pointer).not.toHaveProperty('text');
    expect(localStorage.getItem('tm2.materialReview.test.job-running-new')).toBeNull();
    const oldSaved = JSON.parse(localStorage.getItem('tm2.materialReview.test.job-review-1')!);
    expect(oldSaved.decisions.c_old).toBe('accepted');
  });

  it('supports requirement status labels, full diff values and disables fieldset for applied items', async () => {
    const longAfter = `完整修改后-${'文'.repeat(1400)}-结尾完整`;
    const req = cand('req1', {
      kind: 'requirement',
      title: '需求状态测试',
      data: { title: '需求状态测试', statement: '原始陈述', status: 'review', target_requirement_id: 'REQ-1' },
    });
    const wrapper = await mountStudio(jobData('job-review-1', [req]));
    apiMocks.previewMaterialReview.mockResolvedValue({
      data: {
        job_id: 'job-review-1',
        items: [previewItem('req1', {
          kind: 'requirement',
          diff: [
            { field: 'statement', label: '需求陈述', before: '旧', after: longAfter },
            { field: 'tags', label: '标签', before: ['旧1'], after: ['甲', '乙', '丙', '丁', '戊', '己'] },
          ],
        })],
        relations: [],
      },
      revision: 7,
    });
    apiMocks.applyMaterial.mockResolvedValue({
      data: {
        job_id: 'job-review-1', applied_count: 1, failed_count: 0,
        results: [{ candidate_id: 'req1', status: 'applied', kind: 'requirement', id: 'REQ-99' }],
      },
      revision: 8,
    });
    await startSeededJob(wrapper);

    await wrapper.get('[data-cid="req1"]').get('[data-testid="card-detail"]').trigger('click');
    await flushPromises();
    bodyEl<HTMLButtonElement>('[data-read-field="status"]')!.click();
    await flushPromises();
    const statusSelect = bodyEl<HTMLSelectElement>('select[data-field="status"]')!;
    const values = Array.from(statusSelect.querySelectorAll('option')).map((o) => [o.value, o.textContent]);
    expect(values).toEqual([
      ['', '未指定'], ['review', '待评估'], ['scheduled', '已进版'], ['deferred', '暂缓'], ['discarded', '已废弃'],
    ]);
    statusSelect.value = 'deferred';
    statusSelect.dispatchEvent(new Event('change', { bubbles: true }));
    await flushPromises();

    const vm = wrapper.vm as unknown as { drafts: Record<string, { status: string }>; overridesFor: (c: never) => Record<string, unknown> };
    expect(vm.drafts.req1.status).toBe('deferred');
    expect(vm.overridesFor(req as never).status).toBe('deferred');
    const diffText = bodyEl('[data-testid="drawer-diff"]')!.textContent ?? '';
    expect(diffText).toContain('完整修改后-');
    expect(diffText).toContain('结尾完整');
    expect(diffText.length).toBeGreaterThan(1400);
    expect(diffText).toContain('己');
    expect(diffText).not.toContain('…');

    (bodyEl('[data-testid="drawer-accept"]') as HTMLButtonElement).click();
    await flushPromises();
    await wrapper.get('[data-testid="material-apply"]').trigger('click');
    await flushPromises();
    await flushPromises();
    expect(wrapper.get('[data-testid="count-applied"]').text()).toBe('1');

    await wrapper.get('[data-testid="tab-all"]').trigger('click');
    await wrapper.get('[data-cid="req1"]').get('[data-testid="revise-review"]').trigger('click');
    expect(wrapper.get('[data-testid="count-rejected"]').text()).toBe('1');
    await wrapper.get('[data-cid="req1"]').get('[data-testid="revise-review"]').trigger('click');
    expect(wrapper.get('[data-testid="material-apply"]').attributes('disabled')).toBeDefined();
    await wrapper.get('[data-cid="req1"]').get('[data-testid="card-detail"]').trigger('click');
    await flushPromises();

    const fieldset = bodyEl<HTMLFieldSetElement>('[data-testid="drawer-target-fieldset"]')!;
    expect(fieldset).toBeTruthy();
    expect(fieldset.disabled).toBe(true);
    const titleInput = bodyEl<HTMLInputElement>('input[data-field="title"]')!;
    const pickerBtn = bodyEl<HTMLButtonElement>('.req-picker button');
    expect(fieldset.contains(titleInput)).toBe(true);
    expect(pickerBtn && fieldset.contains(pickerBtn)).toBe(true);
    expect(bodyEl('[data-testid="drawer-diff"]')!.textContent).toContain('结尾完整');
    expect(bodyEl('[data-testid="drawer-pending"]')).toBeNull();
  });

  it('uses the displayed type for notebook filters, including agenda subtypes and progress', async () => {
    const list = [
      cand('t'), cand('r', { kind: 'risk' }), cand('p', { change_type: 'progress', data: { progress_note: '联调完成' } }),
      cand('q', { kind: 'requirement' }),
      ...['report', 'communicate', 'decide'].map(type => cand(type, { kind: 'agenda', data: { agenda_type: type } })),
    ];
    const wrapper = await mountStudio(jobData('job-review-1', list));
    await startSeededJob(wrapper);
    const tabs = wrapper.findAll('[data-review-type]');
    expect(tabs.map(t => t.attributes('data-review-type'))).toEqual(['全部', '工作', '风险', '汇报', '沟通', '决策', '需求', '进展']);
    for (const [i, id] of ['t', 'r', 'report', 'communicate', 'decide', 'q', 'p'].entries()) {
      await tabs[i + 1].trigger('click');
      expect(wrapper.findAll('[data-cid]').map(c => c.attributes('data-cid'))).toEqual([id]);
      expect(wrapper.find('.dc-type').exists()).toBe(false);
    }
    await tabs[0].trigger('click');
    expect(wrapper.findAll('.dc-type')).toHaveLength(7);
  });

  it('shows save failure once when localStorage rejects writes', async () => {
    const list = [cand('c1')];
    const wrapper = await mountStudio(jobData('job-review-1', list));
    await startSeededJob(wrapper);
    const spy = vi.spyOn(localStorage, 'setItem').mockImplementation(() => {
      throw new DOMException('quota full', 'QuotaExceededError');
    });
    await wrapper.get('[data-cid="c1"]').get('[data-testid="decision-accept"]').trigger('click');
    await new Promise((r) => setTimeout(r, 260));
    await flushPromises();
    expect(wrapper.findAll('[data-testid="review-save-error"]')).toHaveLength(1);
    spy.mockRestore();
  });
});
