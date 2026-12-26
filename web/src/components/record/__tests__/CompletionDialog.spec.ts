import { nextTick, ref } from 'vue';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import CompletionDialog from '../CompletionDialog.vue';
import { UiDialog } from '../../ui';
import { updateRecord } from '../../../api/modules';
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

vi.mock('../../../features/ai/FieldAiReviewDialog.vue', () => ({
  default: {
    name: 'FieldAiReviewDialog',
    props: ['open', 'text', 'label'],
    emits: ['update:open', 'apply'],
    template: `
      <div v-if="open" data-testid="mock-ai-dialog">
        <span class="ai-source">{{ text }}</span>
        <button type="button" data-testid="mock-ai-apply" @click="$emit('apply', text + '（优化）'); $emit('update:open', false)">采纳</button>
      </div>
    `,
  },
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
    global: { plugins: [createPinia()] },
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
    expect(document.querySelector('[data-testid="mock-ai-dialog"]')).toBeNull();
    expect(toastItems.some((t) => t.message.includes('请先填写完成结果'))).toBe(true);

    await fill('[data-testid="completion-result"] textarea', '完成联调与验收');
    await click('[data-testid="completion-result"] .stub-ai');
    expect(document.querySelector('[data-testid="mock-ai-dialog"]')).not.toBeNull();
    await click('[data-testid="mock-ai-apply"]');
    expect((document.querySelector('[data-testid="completion-result"] textarea') as HTMLTextAreaElement).value).toBe('完成联调与验收（优化）');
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

  it('closes only the top overlay on Escape and restores focus to the trigger inside parent dialog', async () => {
    const host = mount({
      components: { UiDialog },
      setup() {
        const parentOpen = ref<boolean>(true);
        const childOpen = ref<boolean>(false);
        return { parentOpen, childOpen };
      },
      template: `
        <button type="button" class="outer-btn">外层触发</button>
        <UiDialog :open="parentOpen" title="底层弹窗" @update:open="(v) => { parentOpen = v; }">
          <button type="button" class="inner-btn">内部按钮</button>
        </UiDialog>
        <UiDialog :open="childOpen" title="上层弹窗" @update:open="(v) => { childOpen = v; }">
          <p>AI 审查内容</p>
        </UiDialog>
      `,
    }, { attachTo: document.body });
    wrappers.push(host);
    await nextTick();
    const innerBtn = document.querySelector<HTMLButtonElement>('.inner-btn')!;
    innerBtn.focus();
    const state = host.vm as unknown as { parentOpen: boolean; childOpen: boolean };
    state.childOpen = true;
    await nextTick();
    await nextTick();

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    await flushPromises();
    expect(state.childOpen).toBe(false);
    expect(state.parentOpen).toBe(true);
    expect(document.querySelectorAll('.ui-dialog-panel').length).toBe(1);
    expect(document.activeElement).toBe(innerBtn);

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    await flushPromises();
    expect(state.parentOpen).toBe(false);
    expect(document.querySelectorAll('.ui-dialog-panel').length).toBe(0);
  });
});
