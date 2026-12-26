import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import { nextTick, unref } from 'vue';
import { createMemoryHistory, createRouter } from 'vue-router';
import { createPinia } from 'pinia';
import TableView from './TableView.vue';
import { UiToast } from '../../components/ui';
import { runCommands } from '../../api/modules';
import { useToast } from '../../composables/useToast';

vi.mock('@tanstack/vue-virtual', () => ({
  useVirtualizer: (opts: unknown) => ({
    get value() {
      const o = unref(opts as never) as { count: number };
      return {
        getVirtualItems: () => Array.from({ length: o.count }, (_, i) => ({ index: i, start: i * 40, key: i })),
        getTotalSize: () => o.count * 40,
      };
    },
  }),
}));

const fetchRecordsMock = vi.hoisted(() => vi.fn());

vi.mock('../../api/modules', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../api/modules')>();
  return {
    ...actual,
    fetchRecords: fetchRecordsMock,
    runCommands: vi.fn(),
  };
});

const mockedRunCommands = vi.mocked(runCommands);

const ROWS = [
  { id: 11, kind: 'task', title: '任务甲', status: 'todo', owner: '张三', revision: 1 },
  { id: 12, kind: 'task', title: '任务乙', status: 'todo', owner: '李四', revision: 1 },
  { id: 13, kind: 'task', title: '任务丙', status: 'todo', owner: '王五', revision: 1 },
];

const Host = {
  components: { TableView, UiToast },
  template: '<div><TableView /><UiToast /></div>',
};

async function mountTable() {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/table', component: { template: '<div />' } }],
  });
  await router.push('/table');
  await router.isReady();
  const pinia = createPinia();
  const wrapper = mount(Host, { attachTo: document.body, global: { plugins: [router, pinia] } });
  await flushPromises();
  await nextTick();
  return wrapper;
}

function findToastByText(text: string): HTMLElement | undefined {
  return Array.from(document.body.querySelectorAll<HTMLElement>('.ui-toast')).find((el) =>
    (el.textContent || '').includes(text),
  );
}

async function selectRowByTitle(title: string, checked: boolean) {
  const cb = document.body.querySelector<HTMLInputElement>(`input[aria-label="选择 ${title}"]`);
  expect(cb, `checkbox for ${title} exists`).not.toBeNull();
  cb!.checked = checked;
  cb!.dispatchEvent(new Event('change', { bubbles: true }));
  await nextTick();
}

describe('TableView batch retry target isolation', () => {
  beforeEach(() => {
    useToast().clear();
    fetchRecordsMock.mockReset();
    mockedRunCommands.mockReset();
    fetchRecordsMock.mockResolvedValue({
      data: { items: ROWS.map((r) => ({ ...r })), page: { next_cursor: null, has_more: false } },
      revision: 7,
    } as never);
  });

  afterEach(() => {
    useToast().clear();
  });

  it('batch update toast retry re-sends captured original ops even after selection changes', async () => {
    const wrapper = await mountTable();
    await selectRowByTitle('任务甲', true);
    await selectRowByTitle('任务乙', true);

    const ownerInput = document.body.querySelector<HTMLInputElement>('input[aria-label="批量负责人"]')!;
    ownerInput.value = '新负责人';
    ownerInput.dispatchEvent(new Event('input', { bubbles: true }));
    await nextTick();

    mockedRunCommands.mockRejectedValueOnce(new Error('批量更新模拟失败'));
    (document.querySelector('[data-testid="batch-apply-owner"]') as HTMLButtonElement).click();
    await flushPromises();

    const toast = findToastByText('批量修改失败');
    expect(toast, 'batch failure toast shown').toBeDefined();
    const retry = toast!.querySelector<HTMLButtonElement>('.ui-toast-retry');
    expect(retry, 'retryable update toast has retry button').not.toBeNull();
    expect(mockedRunCommands).toHaveBeenCalledTimes(1);
    const firstOps = mockedRunCommands.mock.calls[0][0];
    expect(firstOps.map((o) => o.id)).toEqual([11, 12]);

    // Change selection to row 13 only while old toast stays visible
    await selectRowByTitle('任务甲', false);
    await selectRowByTitle('任务乙', false);
    await selectRowByTitle('任务丙', true);

    const resultsForOriginal = {
      data: { results: [11, 12].map((id) => ({ result: { item: { ...ROWS.find((r) => r.id === id), owner: '新负责人' } } })) },
      revision: 8,
    };
    mockedRunCommands.mockResolvedValueOnce(resultsForOriginal as never);
    retry!.click();
    await flushPromises();

    expect(mockedRunCommands).toHaveBeenCalledTimes(2);
    const retryOps = mockedRunCommands.mock.calls[1][0];
    expect(retryOps.map((o) => o.id)).toEqual([11, 12]);
    expect(retryOps.every((o) => (o.data as { owner?: string })?.owner === '新负责人')).toBe(true);
    expect(retryOps.some((o) => o.id === 13)).toBe(false);
    wrapper.unmount();
  });

  it('batch delete failure has no toast retry and retries original targets from confirm layer', async () => {
    const wrapper = await mountTable();
    await selectRowByTitle('任务甲', true);
    await selectRowByTitle('任务乙', true);

    (document.querySelector('[data-testid="batch-delete-btn"]') as HTMLButtonElement).click();
    await nextTick();
    mockedRunCommands.mockRejectedValueOnce(new Error('批量删除模拟失败'));
    (document.querySelector('[data-testid="batch-delete-confirm"]') as HTMLButtonElement).click();
    await flushPromises();

    const toast = findToastByText('批量删除模拟失败');
    expect(toast, 'delete failure toast shown').toBeDefined();
    expect(toast!.getAttribute('role')).toBe('alert');
    expect(toast!.querySelector('.ui-toast-retry'), 'destructive delete toast must not render retry').toBeNull();

    const inlineError = document.querySelector('[data-testid="batch-delete-error"]');
    expect(inlineError).not.toBeNull();
    expect(inlineError!.textContent).toContain('批量删除模拟失败');

    mockedRunCommands.mockResolvedValueOnce({
      data: { results: [11, 12].map((id) => ({ result: { item: { id } } })) },
      revision: 9,
    } as never);
    (document.querySelector('[data-testid="batch-delete-confirm"]') as HTMLButtonElement).click();
    await flushPromises();
    expect(mockedRunCommands).toHaveBeenCalledTimes(2);
    expect(mockedRunCommands.mock.calls[1][0].map((o) => o.id)).toEqual([11, 12]);
    expect(mockedRunCommands.mock.calls[1][0].every((o) => o.op === 'delete')).toBe(true);
    wrapper.unmount();
  });

  it('after delete failure cancelling confirm and changing selection never deletes new selection', async () => {
    const wrapper = await mountTable();
    await selectRowByTitle('任务甲', true);
    await selectRowByTitle('任务乙', true);

    (document.querySelector('[data-testid="batch-delete-btn"]') as HTMLButtonElement).click();
    await nextTick();
    mockedRunCommands.mockRejectedValueOnce(new Error('取消前删除失败'));
    (document.querySelector('[data-testid="batch-delete-confirm"]') as HTMLButtonElement).click();
    await flushPromises();
    const toast = findToastByText('取消前删除失败');
    expect(toast).toBeDefined();
    expect(mockedRunCommands).toHaveBeenCalledTimes(1);

    const cancelBtn = Array.from(document.querySelectorAll<HTMLButtonElement>('.mini-confirm button')).find(
      (b) => b.textContent?.trim() === '取消',
    )!;
    cancelBtn.click();
    await nextTick();
    await selectRowByTitle('任务甲', false);
    await selectRowByTitle('任务乙', false);
    await selectRowByTitle('任务丙', true);

    toast!.querySelectorAll('button:not(.ui-close-btn)').forEach((b) => (b as HTMLButtonElement).click());
    await flushPromises();
    expect(mockedRunCommands).toHaveBeenCalledTimes(1);
    expect(mockedRunCommands.mock.calls[0][0].map((o) => o.id)).toEqual([11, 12]);
    wrapper.unmount();
  });
});
