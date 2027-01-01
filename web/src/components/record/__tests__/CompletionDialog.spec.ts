import { nextTick, ref } from 'vue';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import CompletionDialog from '../../../features/records/CompletionDialog.vue';
import { updateRecord } from '../../../api/modules';
import { aiFieldReview } from '../../../api/ai';
import type { RecordDetail } from '../../../api/types';
import { useCompletionDialog } from '../../../features/records/useCompletionDialog';
import { toastItems } from '../../../composables/useToast';
import { localToday } from '../../../features/records/format';

vi.mock('../../../api/modules', () => ({
  updateRecord: vi.fn(),
}));

vi.mock('../../../features/home-v1/V1MdField.vue', () => ({
  default: {
    name: 'V1MdField',
    inheritAttrs: false,
    props: ['modelValue', 'label', 'ai', 'canRestore', 'error', 'id'],
    emits: ['update:modelValue', 'aiClick', 'restore'],
    template: `
      <div class="md-stub" :data-testid="$attrs['data-testid']" :data-ai="ai" :data-error="error">
        <textarea :value="modelValue" @input="$emit('update:modelValue', $event.target.value)" />
        <button type="button" class="stub-ai" @click="$emit('aiClick', ai)">AI</button>
        <button v-if="canRestore" type="button" class="stub-restore" @click="$emit('restore')">恢复</button>
      </div>
    `,
  },
}));

vi.mock('../../../api/ai', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../../api/ai')>()),
  aiFieldReview: vi.fn(),
}));

const wrappers: VueWrapper[] = [];

type SubmitFn = (
  fields: Record<string, unknown>,
  acknowledgements: Array<{ type: string; id: number }>,
) => Promise<RecordDetail | void>;

function mountDialog(item: Record<string, unknown>, onSubmit: SubmitFn = vi.fn(async () => undefined)) {
  const wrapper = mount({
    components: { CompletionDialog },
    setup() {
      const open = ref(true);
      return { open, item: { kind: 'task', id: 1, title: '目标记录', ...item }, onSubmit };
    },
    template: '<CompletionDialog :open="open" :item="item" :on-submit="onSubmit" @update:open="(v) => { open = v; }" />',
  }, {
    global: { plugins: [createPinia()], directives: { 'safe-html': { mounted() {}, updated() {} } } },
    attachTo: document.body,
  });
  wrappers.push(wrapper);
  return { wrapper, onSubmit };
}

async function click(selector: string) {
  const el = document.querySelector<HTMLElement>(selector);
  expect(el, `missing ${selector}`).toBeTruthy();
  el!.click();
  await flushPromises();
}

async function fill(selector: string, value: string) {
  const el = document.querySelector<HTMLTextAreaElement>(selector);
  expect(el, `missing ${selector}`).toBeTruthy();
  el!.value = value;
  el!.dispatchEvent(new Event('input', { bubbles: true }));
  await flushPromises();
}

beforeEach(() => {
  setActivePinia(createPinia());
  vi.mocked(updateRecord).mockReset();
  vi.mocked(aiFieldReview).mockReset();
  vi.mocked(aiFieldReview).mockResolvedValue({
    data: { items: [{ issue: '措辞', quote: '完成', replacement: '优化完成', reason: '表达更自然' }], model: 'unit-mock', cached: false },
  } as never);
});

afterEach(() => {
  for (const wrapper of wrappers.splice(0)) wrapper.unmount();
  document.body.innerHTML = '';
});

describe('CompletionDialog', () => {
  it('uses the large adaptive dialog and requires an explicit risk resolved/ignored choice', async () => {
    const saved = { id: 7, kind: 'risk', title: 'R', status: 'resolved', revision: 2 };
    const onSubmit = vi.fn(async () => saved as never);
    mountDialog({ kind: 'risk', id: 7, status: 'open', title: '供应风险' }, onSubmit);
    await flushPromises();

    const panel = document.querySelector<HTMLElement>('.ui-dialog-panel')!;
    expect(panel.classList.contains('ui-dialog-panel--lg')).toBe(true);
    expect(document.querySelector('[data-testid="completion-body"]')?.getAttribute('data-kind')).toBe('risk');
    expect(document.querySelector('[data-testid="completion-note"]')?.getAttribute('data-ai')).toBe('note');
    const radios = Array.from(document.querySelectorAll<HTMLButtonElement>('[role="radio"]'));
    expect(radios.map((el) => el.getAttribute('aria-checked'))).toEqual(['false', 'false']);

    await click('[data-testid="completion-submit"]');
    expect(onSubmit).not.toHaveBeenCalled();
    expect(document.body.textContent).toContain('请选择已解决或已忽略');

    await click('[data-testid="completion-risk-resolved"]');
    await fill('[data-testid="completion-note"] textarea', '已同步备选供应商');
    await click('[data-testid="completion-submit"]');
    expect(onSubmit).toHaveBeenCalledWith(
      { status: 'resolved', resolved_at: localToday(), note: '已同步备选供应商' },
      [],
    );

    const onSubmitIgnored = vi.fn(async () => ({ id: 8, kind: 'risk', status: 'ignored', revision: 3 }) as never);
    wrappers.pop()!.unmount();
    mountDialog({ kind: 'risk', id: 8, status: 'doing', title: '延期风险' }, onSubmitIgnored);
    await flushPromises();
    await click('[data-testid="completion-risk-ignored"]');
    expect(document.body.textContent).toContain('判定日期');
    await fill('[data-testid="completion-note"] textarea', '影响已消除');
    await click('[data-testid="completion-submit"]');
    expect(onSubmitIgnored).toHaveBeenCalledWith(
      { status: 'ignored', resolved_at: localToday(), note: '影响已消除' },
      [],
    );
  });

  it('renders V1MdField for task/agenda and validates required completion fields', async () => {
    const onSubmitTask = vi.fn(async () => undefined);
    mountDialog({ kind: 'task', id: 2, result: '' }, onSubmitTask);
    await flushPromises();
    expect(document.querySelector('[data-testid="completion-result"]')?.getAttribute('data-ai')).toBe('result');
    await click('[data-testid="completion-submit"]');
    expect(onSubmitTask).not.toHaveBeenCalled();
    await fill('[data-testid="completion-result"] textarea', '交付 v2 版本');
    await click('[data-testid="completion-submit"]');
    expect(onSubmitTask).toHaveBeenCalledWith(
      expect.objectContaining({ result: '交付 v2 版本', actual_date: expect.any(String) }),
      [],
    );

    wrappers.pop()!.unmount();
    const onSubmitAgenda = vi.fn(async () => undefined);
    mountDialog({ kind: 'agenda', id: 3, conclusion: '' }, onSubmitAgenda);
    await flushPromises();
    expect(document.querySelector('[data-testid="completion-conclusion"]')?.getAttribute('data-ai')).toBe('conclusion');
    await click('[data-testid="completion-submit"]');
    expect(onSubmitAgenda).not.toHaveBeenCalled();
    await fill('[data-testid="completion-conclusion"] textarea', '已确认排期');
    await click('[data-testid="completion-submit"]');
    expect(onSubmitAgenda).toHaveBeenCalledWith(
      expect.objectContaining({ conclusion: '已确认排期', status: 'done' }),
      [],
    );
  });

  it('blocks AI on blank text, supports review apply and restore, and keeps inputs on failure', async () => {
    const onSubmit = vi.fn()
      .mockRejectedValueOnce(new Error('保存服务暂不可用'))
      .mockResolvedValueOnce({ id: 4, kind: 'task', status: 'done', revision: 2 });
    mountDialog({ kind: 'task', id: 4, result: '' }, onSubmit);
    await flushPromises();

    await click('[data-testid="completion-result"] .stub-ai');
    expect(document.querySelector('[data-testid="field-ai-dialog"]')).toBeNull();
    expect(toastItems.some((t) => t.message.includes('请先填写完成结果'))).toBe(true);

    await fill('[data-testid="completion-result"] textarea', '完成联调与验收');
    await click('[data-testid="completion-result"] .stub-ai');
    expect(document.querySelector('[data-testid="field-ai-dialog"]')).not.toBeNull();
    expect(document.querySelectorAll('.ui-dialog-panel')).toHaveLength(1);
    expect(document.querySelectorAll('[aria-modal="true"]')).toHaveLength(1);
    expect(document.querySelector('.ui-dialog-body [data-testid="field-ai-dialog"]')).toBeTruthy();
    await click('[data-testid="field-ai-apply"]');
    expect((document.querySelector('[data-testid="completion-result"] textarea') as HTMLTextAreaElement).value).toBe('优化完成联调与验收');
    expect(document.querySelector('[data-testid="completion-result"] .stub-restore')).not.toBeNull();
    await click('[data-testid="completion-result"] .stub-restore');
    expect((document.querySelector('[data-testid="completion-result"] textarea') as HTMLTextAreaElement).value).toBe('完成联调与验收');

    await click('[data-testid="completion-submit"]');
    expect(onSubmit).toHaveBeenCalledTimes(1);
    expect(document.body.textContent).toContain('保存服务暂不可用');
    expect(document.querySelector('[data-testid="completion-body"]')).not.toBeNull();
    expect((document.querySelector('[data-testid="completion-result"] textarea') as HTMLTextAreaElement).value).toBe('完成联调与验收');

    await click('[data-testid="completion-submit"]');
    expect(onSubmit).toHaveBeenNthCalledWith(2, expect.objectContaining({ result: '完成联调与验收' }), []);
    expect(document.querySelector('[data-testid="completion-body"]')).toBeNull();
  });

  it('keeps dependency 409 confirmation flow and useCompletionDialog never sends risk done', async () => {
    const onSubmit = vi.fn(async (_fields: Record<string, unknown>, acks: Array<{ type: string; id: number }>) => {
      if (!acks.length) {
        throw { status: 409, code: 'unfinished_dependencies', details: { pending: ['task:99'] } };
      }
      return { id: 5, kind: 'task', status: 'done', revision: 3 } as never;
    });
    mountDialog({ kind: 'task', id: 5 }, onSubmit);
    await flushPromises();
    await fill('[data-testid="completion-result"] textarea', '确认收尾');
    await click('[data-testid="completion-submit"]');
    expect(document.querySelector('[data-testid="unfinished-dep-list"]')?.textContent).toContain('task:99');
    await click('[data-testid="completion-ack-deps"]');
    expect(onSubmit).toHaveBeenLastCalledWith(
      expect.objectContaining({ result: '确认收尾' }),
      [{ type: 'dependencies', id: 5 }],
    );

    vi.mocked(updateRecord).mockResolvedValue({ data: { item: { id: 11, kind: 'risk', status: 'ignored', revision: 4 } }, revision: 4 } as never);
    const hook = useCompletionDialog();
    hook.requestCompletion({ kind: 'risk', id: 11, title: '风险' });
    await expect(hook.submitCompletion({ note: '缺少状态' }, [])).rejects.toThrow('已解决或已忽略');
    expect(updateRecord).not.toHaveBeenCalled();
    await hook.submitCompletion({ status: 'ignored', note: '确认忽略' }, []);
    expect(updateRecord).toHaveBeenCalledWith('risk', 11, expect.objectContaining({ status: 'ignored' }), expect.any(Object));
  });

  it('runs AI review inline in a single modal layer with Escape returning to preserved form before closing dialog', async () => {
    const { wrapper } = mountDialog({ kind: 'task', id: 9, result: '' });
    await flushPromises();
    const state = wrapper.vm as unknown as { open: boolean };
    await fill('[data-testid="completion-result"] textarea', '完成阶段验收');
    const aiBtn = document.querySelector<HTMLButtonElement>('[data-testid="completion-result"] .stub-ai')!;
    aiBtn.focus();
    await click('[data-testid="completion-result"] .stub-ai');

    expect(state.open).toBe(true);
    expect(document.querySelector('[data-testid="field-ai-dialog"]')).not.toBeNull();
    expect(document.querySelectorAll('.ui-dialog-panel')).toHaveLength(1);
    expect(document.querySelectorAll('[aria-modal="true"]')).toHaveLength(1);

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
    await flushPromises();
    expect(document.querySelector('[data-testid="field-ai-dialog"]')).toBeNull();
    expect(state.open).toBe(true);
    expect((document.querySelector('[data-testid="completion-result"] textarea') as HTMLTextAreaElement).value).toBe('完成阶段验收');
    await nextTick();
    expect(document.activeElement?.closest('.ui-dialog-panel')).not.toBeNull();

    aiBtn.focus();
    await click('[data-testid="completion-result"] .stub-ai');
    expect(document.querySelector('[data-testid="field-ai-dialog"]')).not.toBeNull();
    await click('[data-testid="field-ai-cancel"]');
    expect(document.querySelector('[data-testid="field-ai-dialog"]')).toBeNull();
    expect(state.open).toBe(true);
    expect((document.querySelector('[data-testid="completion-result"] textarea') as HTMLTextAreaElement).value).toBe('完成阶段验收');

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
    await flushPromises();
    expect(state.open).toBe(false);
    expect(document.querySelector('.ui-dialog-panel')).toBeNull();
  });
});
