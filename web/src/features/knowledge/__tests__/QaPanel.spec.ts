import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import QaPanel from '../QaPanel.vue';
import {
  askQaStream,
  getQaIndexStatus,
  getQaScope,
  syncQaIndex,
  updateQaScope,
  type QaDonePayload,
  type QaEvolutionPayload,
  type QaSourcesPayload,
  type QaStreamEvent,
} from '../../../api/qa';
import { listMaterials, revealVersion } from '../../../api/library';

vi.mock('../../../api/qa', () => ({
  askQaStream: vi.fn(),
  getQaIndexStatus: vi.fn(),
  getQaScope: vi.fn(),
  updateQaScope: vi.fn(),
  syncQaIndex: vi.fn(),
}));

vi.mock('../../../api/library', () => ({
  revealVersion: vi.fn(),
  listMaterials: vi.fn(),
}));

const sourcesPayload: QaSourcesPayload = {
  search_ms: 45,
  mode_used: 'hybrid',
  degradation_reason: null,
  items: [
    {
      ref: 'file_version:11',
      origin_kind: 'file',
      group_key: 'g1',
      doc_id: 'd1',
      title: '确认单规范',
      version_label: 'V2.0',
      version_seq: 2,
      is_final: true,
      is_latest: false,
      locator: '第 3 页',
      heading_path: '签署要求',
      snippet: '书面确认摘要',
      text: '书面确认完整原文',
      module_name: '交付模块',
      score: 0.91,
    },
  ],
};

const evolutionPayload: QaEvolutionPayload = {
  groups: [
    {
      group_key: 'g1',
      title: '确认单规范',
      axis_type: 'version',
      current_ref: 'file_version:12',
      nodes: [
        { ref: 'file_version:1', version_label: 'V1.0', version_seq: 1, date: '2026-01-01', preview_text: '初始规则文本', added: [], removed: [] },
        {
          ref: 'file_version:2',
          version_label: 'V2.0',
          version_seq: 2,
          date: '2026-06-01',
          is_final: true,
          is_latest: true,
          added: ['必须书面确认'],
          removed: ['可口头确认'],
          collapsed_count: 2,
          preview_text: '完整 V2 文本',
        },
      ],
    },
  ],
};

const doneOk: QaDonePayload = {
  ok: true,
  conclusion: '有条件可以',
  text: '需要书面确认 [ref:file_version:11]，见 <img src=x onerror=alert(1)>。',
  evolution_summary: '规则由口头确认收紧为书面确认。',
  current_basis_ref: 'file_version:11',
  refs: ['file_version:11'],
  hallucinated_refs: [],
  latency_ms: 1820,
  search_ms: 45,
};

let pushEvent: ((ev: QaStreamEvent) => void) | null = null;
let finishStream: (() => void) | null = null;
const wrappers: VueWrapper[] = [];

async function startAsk(wrapper: VueWrapper) {
  await wrapper.get('textarea#qa-question-input').setValue('书面确认规则怎么变？');
  await wrapper.get('[data-testid="qa-ask-form"]').trigger('submit');
  await flushPromises();
  expect(askQaStream).toHaveBeenCalledTimes(1);
}

beforeEach(() => {
  setActivePinia(createPinia());
  vi.mocked(getQaIndexStatus).mockResolvedValue({
    data: {
      file_docs: 12,
      entity_docs: 30,
      chunk_count: 420,
      vectorized_count: 400,
      pending_versions: 0,
      scanned_files: 2,
      index_errors: 0,
      vector_state: 'ready',
      vector_model: 'bge-m3',
      semantic_enabled: true,
      mode: 'hybrid',
      ollama_state: 'ready',
      ollama_models: ['qwen3'],
      qa_model: 'qwen3',
      degradation_reason: null,
    },
    revision: 1,
  } as never);
  vi.mocked(askQaStream).mockImplementation((_body, onEvent) => {
    pushEvent = onEvent;
    return new Promise<void>((resolve) => {
      finishStream = resolve;
    });
  });
  vi.mocked(revealVersion).mockResolvedValue({ data: { ok: true, action: 'reveal', path: '/docs' }, revision: 1 } as never);
  vi.mocked(getQaScope).mockResolvedValue({
    data: { entity_flags: { task: true, risk: true, agenda: true, requirement: true, progress: true }, enabled_materials: [], summary: { enabled_materials: 0, enabled_versions: 0 } },
    revision: 1,
  } as never);
  vi.mocked(syncQaIndex).mockResolvedValue({ data: { mode: 'async', job_id: 1, status: 'queued' }, revision: 1 } as never);
  vi.mocked(updateQaScope).mockResolvedValue({ data: {}, revision: 1 } as never);
});

afterEach(() => {
  finishStream?.();
  for (const w of wrappers.splice(0)) w.unmount();
  pushEvent = null;
  finishStream = null;
  vi.mocked(listMaterials).mockReset();
});

describe('QaPanel shared controls', () => {
  it('submits once with Ctrl+Enter inside UiTextarea and keeps native inputs out', async () => {
    const wrapper = mount(QaPanel, { attachTo: document.body, global: { plugins: [createPinia()] } });
    wrappers.push(wrapper);
    await flushPromises();
    expect(wrapper.find('textarea').exists()).toBe(true);
    expect(wrapper.find('input[type="checkbox"]').exists()).toBe(false);
    expect(wrapper.find('select').exists()).toBe(false);
    const ta = wrapper.get('textarea#qa-question-input');
    expect(wrapper.get('[data-testid="qa-question-input"]').element.tagName).toBe('DIV');
    await ta.setValue('Ctrl 提交测试');
    await ta.trigger('keydown', { key: 'Enter', ctrlKey: true });
    await flushPromises();
    expect(askQaStream).toHaveBeenCalledTimes(1);
    expect(askQaStream).toHaveBeenCalledWith(
      expect.objectContaining({ question: 'Ctrl 提交测试' }),
      expect.any(Function),
      expect.any(AbortSignal),
    );
  });

  it('passes selected UiSelect module id to ask context', async () => {
    const pinia = createPinia();
    setActivePinia(pinia);
    const { useWorkspaceStore } = await import('../../../stores/workspace');
    const ws = useWorkspaceStore(pinia);
    ws.modules = [{ id: 3, name: '交付模块', stages: [] }] as never;

    const wrapper = mount(QaPanel, { attachTo: document.body, global: { plugins: [pinia] } });
    wrappers.push(wrapper);
    await flushPromises();

    (document.getElementById('qa-module-select') as HTMLButtonElement).click();
    await flushPromises();
    const opt = Array.from(document.querySelectorAll<HTMLElement>('.ui-select-option')).find((el) => el.textContent?.trim() === '交付模块');
    expect(opt).toBeTruthy();
    opt!.click();
    await flushPromises();

    await wrapper.get('textarea#qa-question-input').setValue('模块问题');
    await wrapper.get('[data-testid="qa-ask-form"]').trigger('submit');
    await flushPromises();
    expect(askQaStream).toHaveBeenCalledWith(
      expect.objectContaining({ context: { module_id: 3 } }),
      expect.any(Function),
      expect.any(AbortSignal),
    );
  });

  it('uses UiSwitch and UiSelect in scope dialog without duplicate update calls', async () => {
    vi.mocked(listMaterials).mockResolvedValue({
      data: { items: [{ id: 7, title: '范围资料' }], total: 1 },
      revision: 1,
    } as never);
    const wrapper = mount(QaPanel, { attachTo: document.body, global: { plugins: [createPinia()] } });
    wrappers.push(wrapper);
    await flushPromises();
    await wrapper.get('[data-testid="qa-scope-btn"]').trigger('click');
    await flushPromises();

    const flagSwitch = document.querySelector('[data-testid="qa-scope-flag-task"]') as HTMLButtonElement;
    expect(flagSwitch?.getAttribute('role')).toBe('switch');
    expect(flagSwitch.getAttribute('aria-checked')).toBe('true');
    flagSwitch.click();
    await flushPromises();
    expect(flagSwitch.getAttribute('aria-checked')).toBe('false');

    const matSwitch = document.querySelector('[data-testid="qa-scope-material-7"]') as HTMLButtonElement;
    expect(matSwitch?.getAttribute('role')).toBe('switch');
    matSwitch.click();
    await flushPromises();
    expect(matSwitch.getAttribute('aria-checked')).toBe('true');

    const policyTrigger = document.getElementById('qa-scope-policy') as HTMLButtonElement;
    expect(policyTrigger).toBeTruthy();
    policyTrigger.click();
    await flushPromises();
    const opt = Array.from(document.querySelectorAll<HTMLElement>('.ui-select-option')).find((el) => el.textContent?.trim() === '全部版本');
    expect(opt).toBeTruthy();
    opt!.click();
    await flushPromises();

    (document.querySelector('[data-testid="qa-scope-save"]') as HTMLButtonElement).click();
    await flushPromises();
    expect(updateQaScope).toHaveBeenCalledWith(expect.objectContaining({
      version_policy: 'all',
      entity_flags: expect.objectContaining({ task: false }),
    }));
    expect(updateQaScope).toHaveBeenCalledWith({ material_ids: [7], material_enabled: true });
  });
});

describe('QaPanel SSE flow', () => {
  it('renders sources first, then evolution timeline, then conclusion safely', async () => {
    const wrapper = mount(QaPanel, { global: { plugins: [createPinia()] } });
    wrappers.push(wrapper);
    await flushPromises();
    const ollamaBadge = wrapper.get('[data-testid="qa-ollama-state"]');
    expect(ollamaBadge.text()).toBe('Ollama · qwen3');
    expect(ollamaBadge.classes()).toContain('ui-badge--ok');
    const vectorBadge = wrapper.get('[data-testid="qa-vector-state"]');
    expect(vectorBadge.text()).toBe('向量模型：bge-m3');
    expect(vectorBadge.classes()).toContain('ui-badge--ok');

    await startAsk(wrapper);
    expect(wrapper.find('[data-testid="qa-conclusion"]').exists()).toBe(false);

    pushEvent?.({ event: 'sources', data: sourcesPayload });
    await flushPromises();
    expect(wrapper.findAll('[data-testid="qa-source-card"]')).toHaveLength(1);
    expect(wrapper.get('[data-testid="qa-sources-generating"]').text()).toContain('AI 正在依据这些材料生成答案');
    expect(wrapper.find('[data-testid="qa-evolution"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="qa-conclusion"]').exists()).toBe(false);

    pushEvent?.({ event: 'evolution', data: evolutionPayload });
    await flushPromises();
    expect(wrapper.findAll('[data-testid="qa-evo-group"]')).toHaveLength(1);
    expect(wrapper.get('[data-testid="qa-evolution"]').text()).toContain('版本轴');
    expect(wrapper.get('[data-testid="qa-evolution"]').text()).toContain('+ 必须书面确认');
    expect(wrapper.get('[data-testid="qa-evolution"]').text()).toContain('− 可口头确认');
    expect(wrapper.get('[data-testid="qa-evolution"]').text()).toContain('初始规则文本');
    expect(wrapper.get('[data-testid="qa-evolution"]').text()).toContain('含 2 个未变化版本');
    expect(wrapper.get('[data-testid="qa-evo-summary"]').text()).toContain('正在归纳…');
    expect(wrapper.get('[data-testid="qa-source-card"]').text()).toContain('书面确认摘要');

    pushEvent?.({ event: 'done', data: doneOk });
    finishStream?.();
    await flushPromises();

    expect(wrapper.get('[data-testid="qa-conclusion-badge"]').text()).toContain('有条件可以');
    expect(wrapper.get('[data-testid="qa-basis-badge"]').text()).toContain('V2.0');
    expect(wrapper.get('[data-testid="qa-conclusion-text"]').text()).toContain('[ref:file_version:11]');
    expect(wrapper.findAll('.ref-highlight')).toHaveLength(1);
    expect(wrapper.find('img').exists()).toBe(false);
    expect(wrapper.get('[data-testid="qa-conclusion-text"]').text()).toContain('<img src=x onerror=alert(1)>');
    expect(wrapper.get('[data-testid="qa-evo-summary"]').text()).toContain('规则由口头确认收紧为书面确认');
    expect(wrapper.get('[data-testid="qa-latency"]').text()).toContain('1.8 s');
    expect(wrapper.find('[data-testid="qa-generating"]').exists()).toBe(false);

    await wrapper.get(`[data-testid="qa-reveal-file_version:11"]`).trigger('click');
    await flushPromises();
    expect(revealVersion).toHaveBeenCalledWith(11, 'reveal');
  });

  it('keeps sources and evolution and shows alert when done.ok is false', async () => {
    const wrapper = mount(QaPanel, { global: { plugins: [createPinia()] } });
    wrappers.push(wrapper);
    await flushPromises();
    await startAsk(wrapper);

    pushEvent?.({ event: 'sources', data: sourcesPayload });
    pushEvent?.({ event: 'evolution', data: evolutionPayload });
    pushEvent?.({
      event: 'done',
      data: { ...doneOk, ok: false, conclusion: '', text: '', evolution_summary: '', message: '本地 Ollama 连接超时' } satisfies QaDonePayload,
    });
    finishStream?.();
    await flushPromises();

    expect(wrapper.findAll('[data-testid="qa-source-card"]')).toHaveLength(1);
    expect(wrapper.find('[data-testid="qa-evolution"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="qa-evo-summary"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="qa-conclusion"]').exists()).toBe(false);
    const failure = wrapper.get('[data-testid="qa-failure"]');
    expect(failure.attributes('role')).toBe('alert');
    expect(failure.text()).toContain('本地 Ollama 连接超时');
  });

  it('warns when Ollama is online but qa_model is not pulled, and when Ollama is unreachable', async () => {
    vi.mocked(getQaIndexStatus).mockResolvedValue({
      data: {
        file_docs: 1, entity_docs: 2, chunk_count: 3, vectorized_count: 3, pending_versions: 0,
        scanned_files: 0, index_errors: 0, vector_state: 'ready', vector_model: 'BAAI/bge-small-zh-v1.5',
        semantic_enabled: true, mode: 'hybrid', ollama_state: 'ready', ollama_models: ['qwen3:latest'],
        qa_model: 'qwen2.5:7b-instruct-q4_k_m', degradation_reason: null,
      },
      revision: 1,
    } as never);
    const wrapper = mount(QaPanel, { global: { plugins: [createPinia()] } });
    wrappers.push(wrapper);
    await flushPromises();
    const missingBadge = wrapper.get('[data-testid="qa-ollama-state"]');
    expect(missingBadge.text()).toBe('Ollama 在线 · 模型未就绪');
    expect(missingBadge.classes()).toContain('ui-badge--warn');
    expect(wrapper.get('[data-testid="qa-vector-state"]').text()).toBe('向量模型：BAAI/bge-small-zh-v1.5');

    wrapper.unmount();
    vi.mocked(getQaIndexStatus).mockResolvedValueOnce({
      data: { ollama_state: 'unreachable', ollama_models: [], qa_model: 'qwen3', vector_state: 'ready', vector_model: 'bge' },
      revision: 1,
    } as never);
    const wrapper2 = mount(QaPanel, { global: { plugins: [createPinia()] } });
    wrappers.push(wrapper2);
    await flushPromises();
    const downBadge = wrapper2.get('[data-testid="qa-ollama-state"]');
    expect(downBadge.text()).toBe('Ollama 未连接');
    expect(downBadge.classes()).toContain('ui-badge--warn');
  });

  it('shows version badges only on file source cards and hides summary block when empty after done', async () => {
    const wrapper = mount(QaPanel, { global: { plugins: [createPinia()] } });
    wrappers.push(wrapper);
    await flushPromises();
    await startAsk(wrapper);

    const mixedSources: QaSourcesPayload = {
      ...sourcesPayload,
      items: [
        { ...sourcesPayload.items[0], is_latest: true },
        {
          ...sourcesPayload.items[0],
          ref: 'progress:77',
          origin_kind: 'progress',
          title: '需求管理模块进展',
          version_label: 'V9',
          is_latest: true,
          is_final: true,
          locator: '进展 2025-08-10',
        },
      ],
    };
    pushEvent?.({ event: 'sources', data: mixedSources });
    pushEvent?.({ event: 'evolution', data: evolutionPayload });
    await flushPromises();

    const cards = wrapper.findAll('[data-testid="qa-source-card"]');
    expect(cards).toHaveLength(2);
    expect(cards[0].text()).toContain('最新版');
    expect(cards[1].text()).not.toContain('最新版');
    expect(cards[1].text()).not.toContain('最终版');
    expect(cards[1].text()).not.toContain('V9');
    expect(cards[1].text()).toContain('进展 2025-08-10');
    expect(cards[1].find(`[data-testid="qa-reveal-progress:77"]`).exists()).toBe(false);

    pushEvent?.({
      event: 'done',
      data: { ...doneOk, ok: true, evolution_summary: '' } satisfies QaDonePayload,
    });
    finishStream?.();
    await flushPromises();
    expect(wrapper.find('[data-testid="qa-evolution"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="qa-evo-summary"]').exists()).toBe(false);
  });
});
