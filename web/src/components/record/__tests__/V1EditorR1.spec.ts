import { flushPromises, mount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError, apiClient } from '../../../api/client';
import V1RecordEditor from '../../../features/home-v1/V1RecordEditor.vue';
import { createRecord, updateRecord } from '../../../features/home-v1/boardApi';
import { useHomeBoardStore } from '../../../stores/homeBoard';

vi.mock('../../../features/home-v1/boardApi', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../../features/home-v1/boardApi')>();
  return {
    ...actual,
    createRecord: vi.fn(),
    updateRecord: vi.fn(),
    commitRelationBatch: vi.fn(async () => ({})),
  };
});

function seedBoard() {
  const store = useHomeBoardStore();
  store.board = {
    today: '2027-01-05',
    modules: [{ id: 1, name: '模块一', archived: false, orderNo: 1 }],
    stages: [{ id: 10, moduleId: 1, name: '开发', stageKey: 'dev', seq: 1, archived: false }],
    tasks: [], risks: [], agenda: [], stakeholders: [], metrics: [],
  } as never;
}

describe('V1RecordEditor R1 全控件错误关联与快照清除', () => {
  const wrappers: Array<ReturnType<typeof mount>> = [];

  beforeEach(() => {
    localStorage.clear();
    setActivePinia(createPinia());
    seedBoard();
    vi.spyOn(apiClient, 'get').mockImplementation(async () => ({
      data: { item: { progress: [] }, progress: [] }, revision: 1, etag: null,
      meta: { etag: null, revision: 1, headers: new Headers() },
    } as never));
  });

  afterEach(() => {
    while (wrappers.length) wrappers.pop()!.unmount();
    document.body.innerHTML = '';
    vi.restoreAllMocks();
  });

  async function mountEditor(props: Record<string, unknown>) {
    const w = mount(V1RecordEditor, {
      props: { active: true, kind: 'task', ...props },
      attachTo: document.body,
      global: {
        stubs: { FieldAiReviewDialog: true, MaterialSourcePanel: true },
      },
    });
    wrappers.push(w);
    await flushPromises();
    return w;
  }

  async function setMdField(w: ReturnType<typeof mount>, id: string, value: string) {
    const cmp = w.findAllComponents({ name: 'V1MdField' }).find((c) => c.props('id') === id)!;
    expect(cmp).toBeTruthy();
    cmp.vm.$emit('update:modelValue', value);
    await flushPromises();
  }

  it('风险 due_date/progress/progress_date 服务端错误均落到控件并仅本字段修改才清除', async () => {
    vi.mocked(createRecord).mockRejectedValueOnce(new ApiError(400, 'invalid', '服务端字段错误', {
      fields: [
        { field: 'due_date', message: '风险计划日期超出允许范围' },
        { field: 'progress', message: '进展内容不符合服务端规则' },
        { field: 'progress_date', message: '进展日期不在有效区间' },
      ],
    }));
    const w = await mountEditor({ kind: 'risk', recordId: null, preset: { title: '风险标题', desc: '风险描述' } });
    const saved = await (w.vm as unknown as { save: () => Promise<boolean> }).save();
    expect(saved).toBe(false);
    await flushPromises();

    const due = document.getElementById('rk-due')!;
    const progDate = document.getElementById('rk-progress-date')!;
    const progBody = await vi.waitFor(() => {
      const el = document.getElementById('rk-progress-body');
      expect(el?.getAttribute('role')).toBe('textbox');
      return el as HTMLElement;
    }, { timeout: 5000 });
    for (const el of [due, progDate, progBody]) {
      expect(el.getAttribute('aria-invalid')).toBe('true');
      const id = el.getAttribute('aria-describedby')!;
      expect(id).toBeTruthy();
      expect(document.getElementById(id)?.textContent?.trim().length).toBeGreaterThan(0);
    }
    expect(document.getElementById(progBody.getAttribute('aria-describedby')!)?.textContent).toContain('进展内容');
    expect(document.activeElement).toBe(due);

    await w.get('#rk-owner').setValue('改无关负责人');
    await flushPromises();
    expect(due.getAttribute('aria-invalid')).toBe('true');
    expect(progDate.getAttribute('aria-invalid')).toBe('true');
    expect(progBody.getAttribute('aria-invalid')).toBe('true');

    await w.get('#rk-due').setValue('2027-02-01');
    await flushPromises();
    expect(due.hasAttribute('aria-invalid')).toBe(false);
    expect(progDate.getAttribute('aria-invalid')).toBe('true');
    expect(progBody.getAttribute('aria-invalid')).toBe('true');

    await w.get('#rk-progress-date').setValue('2027-02-02');
    await flushPromises();
    expect(progDate.hasAttribute('aria-invalid')).toBe(false);
    expect(progBody.getAttribute('aria-invalid')).toBe('true');
  });

  it('事项计划完成日期服务端 due_date 关联并聚焦；本地进展日期缺失标记并聚焦日期', async () => {
    vi.mocked(createRecord).mockRejectedValueOnce(new ApiError(400, 'invalid', '服务端字段错误', {
      fields: [{ field: 'due_date', message: '事项计划日期不可早于今天' }],
    }));
    const w = await mountEditor({ kind: 'agenda', recordId: null, preset: { title: '事项标题', detail: '事项描述' } });
    expect(await (w.vm as unknown as { save: () => Promise<boolean> }).save()).toBe(false);
    await flushPromises();

    const agDue = document.getElementById('ag-due')!;
    expect(agDue.getAttribute('aria-invalid')).toBe('true');
    expect(document.getElementById(agDue.getAttribute('aria-describedby')!)?.textContent).toContain('事项计划日期');
    expect(document.activeElement).toBe(agDue);

    await w.get('#ag-due').setValue('2027-03-01');
    expect(agDue.hasAttribute('aria-invalid')).toBe(false);

    await w.get('[data-rel-add="progress"]').trigger('click');
    await setMdField(w, 'ag-progress-body', '仅有进展正文缺日期');
    await w.get('#ag-progress-date').setValue('');
    await w.get('[data-rel-form]').trigger('submit');
    await flushPromises();
    const progDate = document.getElementById('ag-progress-date') as HTMLInputElement;
    expect(progDate.getAttribute('aria-invalid')).toBe('true');
    expect(document.getElementById(progDate.getAttribute('aria-describedby')!)?.textContent).toContain('进展日期');
    expect(document.activeElement).toBe(progDate);

    await w.get('#ag-progress-date').setValue('2027-03-01');
    expect(progDate.hasAttribute('aria-invalid')).toBe(false);
    expect(vi.mocked(createRecord).mock.calls.some((c) => (c[2] as unknown[] | undefined)?.length)).toBe(false);
  });

  it('保存提交时带正文缺进展日期也标记并聚焦进展日期输入', async () => {
    const w = await mountEditor({
      kind: 'task', recordId: null,
      preset: { title: '工作项标题', moduleId: 1, stageId: 10, detail: '工作项详情', dueDate: '2027-02-01', owner: '张三' },
    });
    await w.get('#tk-due').setValue('2027-02-01');
    await w.get('[data-rel-add="progress"]').trigger('click');
    await setMdField(w, 'tk-progress-body', '保存时附带的进展正文');
    await w.get('#tk-progress-date').setValue('');
    expect(await (w.vm as unknown as { save: () => Promise<boolean> }).save()).toBe(false);
    await flushPromises();

    const progDate = document.getElementById('tk-progress-date')!;
    expect(progDate.getAttribute('aria-invalid')).toBe('true');
    expect(document.activeElement).toBe(progDate);
    expect(createRecord).not.toHaveBeenCalled();
    expect(updateRecord).not.toHaveBeenCalled();
  });
});
