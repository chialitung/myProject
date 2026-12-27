import { flushPromises, mount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import axe from 'axe-core';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { apiClient } from '../../../api/client';
import { useHomeBoardStore } from '../../../stores/homeBoard';
import V1RecordEditor from '../V1RecordEditor.vue';

const MdStub = {
  name: 'V1MdField',
  props: ['id', 'modelValue', 'label', 'kind'],
  emits: ['update:modelValue'],
  template: `
    <textarea v-if="kind === 'title' || kind === 'contact'" :id="id" :value="modelValue" @input="$emit('update:modelValue', $event.target.value)" />
    <div v-else :id="id" class="ProseMirror" contenteditable="true" tabindex="0">{{ modelValue }}</div>
  `,
};

function seedBoard() {
  const store = useHomeBoardStore();
  store.board = {
    today: '2026-12-24',
    modules: [{ id: 1, name: '模块一', archived: false, orderNo: 1 }],
    stages: [{ id: 10, moduleId: 1, name: '开发', stageKey: 'dev', seq: 1, archived: false }],
    tasks: [{
      id: 1, moduleId: 1, stageId: 10, title: '阅读态标题', detail: '详情正文',
      status: 'todo', owner: '张三', planStart: '2026-12-20', dueDate: '2026-12-28', progress: [],
    }],
    risks: [{
      id: 1, moduleId: 1, stageId: 10, title: '', desc: '风险描述', action: '避险举措',
      status: 'open', owner: '李四', due: '2026-12-30', progress: [],
    }],
    agenda: [{
      id: 1, moduleId: 1, stageId: 10, title: '汇报事项', detail: '事项描述', type: 'report',
      status: 'open', owner: '王五', dueDate: '2026-12-29', progress: [],
    }],
    stakeholders: [], recordLinks: [], metrics: [],
  } as never;
}

describe('V1RecordEditor 阅读/编辑双态', () => {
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

  async function mountEditor(props: Record<string, unknown>, useStub = true) {
    const w = mount(V1RecordEditor, {
      props: { active: true, kind: 'task', ...props },
      attachTo: document.body,
      global: {
        stubs: {
          ...(useStub ? { V1MdField: MdStub } : {}),
          FieldAiReviewDialog: true,
          MaterialSourcePanel: true,
        },
      },
    });
    wrappers.push(w);
    await flushPromises();
    return w;
  }

  it('已有记录默认阅读态：不挂载编辑器、工具栏与 AI 控件，点状态只进编辑不改值', async () => {
    const w = await mountEditor({ kind: 'task', recordId: 1 });
    const base = w.get('.record-base');
    expect(base.attributes('data-mode')).toBe('read');
    expect(base.findAllComponents({ name: 'V1MdField' })).toHaveLength(0);
    expect(base.find('.rich-tools').exists()).toBe(false);
    expect(base.find('[data-ai-field]').exists()).toBe(false);
    expect(base.find('.ai-disclosure-reserved').exists()).toBe(true);
    expect(base.find('.ai-disclosure-reserved').attributes('aria-hidden')).toBe('true');
    expect(base.find('b.req').exists()).toBe(false);
    expect(base.find('input, select, textarea').exists()).toBe(false);
    expect(w.get('[data-read-field="title"] .read-value').text()).toBe('阅读态标题');
    expect(w.get('[data-read-field="status"] .pill').text()).toBe('待开始');
    expect(w.find('[data-ws-edit]').exists()).toBe(true);
    expect(w.find('[data-ws-save]').exists()).toBe(false);

    await w.get('[data-read-field="status"]').trigger('click');
    await flushPromises();
    expect(w.get('.record-base').attributes('data-mode')).toBe('edit');
    expect(w.get('.seg[data-seg="tk-status"] .seg-btn.on').attributes('data-val')).toBe('todo');
    expect(document.activeElement?.getAttribute('data-val')).toBe('todo');
  });

  it('新建、看板复用 externalChrome 与显式 initialMode=edit 直接打开编辑态', async () => {
    const wNew = await mountEditor({ kind: 'task', recordId: null });
    expect(wNew.get('.record-base').attributes('data-mode')).toBe('edit');
    const wBoard = await mountEditor({ kind: 'task', recordId: null, externalChrome: true });
    expect(wBoard.get('.record-base').attributes('data-mode')).toBe('edit');
    const wExplicit = await mountEditor({ kind: 'risk', recordId: 1, initialMode: 'edit' });
    expect(wExplicit.get('.record-base').attributes('data-mode')).toBe('edit');
  });

  it('点击阅读字段进入编辑并聚焦对应输入框，键盘 Enter 同样可触发', async () => {
    const w = await mountEditor({ kind: 'task', recordId: 1 });
    await w.get('[data-read-field="owner"]').trigger('click');
    await flushPromises();
    expect(w.get('.record-base').attributes('data-mode')).toBe('edit');
    expect(document.activeElement).toBe(document.getElementById('tk-owner'));

    await w.get('[data-form-cancel]').trigger('click');
    await flushPromises();
    expect(w.get('.record-base').attributes('data-mode')).toBe('read');
    await w.get('[data-read-field="due"]').trigger('keydown', { key: 'Enter' });
    await flushPromises();
    expect(w.get('.record-base').attributes('data-mode')).toBe('edit');
    expect(document.activeElement).toBe(document.getElementById('tk-due'));
  });

  it('真实富文本编辑器在进入编辑后挂载并聚焦', async () => {
    const w = await mountEditor({ kind: 'task', recordId: 1 }, false);
    expect(w.get('.record-base').find('.ProseMirror').exists()).toBe(false);
    await w.get('[data-read-field="detail"]').trigger('click');
    await vi.waitFor(() => {
      expect(document.activeElement).toBe(document.getElementById('tk-detail'));
    }, { timeout: 5000 });
    expect(w.get('.record-base').findAll('.rich-tools').length).toBeGreaterThan(0);
  }, 15000);

  it('阅读态正文内链接点击不切换为编辑态', async () => {
    const store = useHomeBoardStore();
    (store.board!.tasks[0] as { detail: string }).detail = '详见 [说明](https://example.com)';
    const w = await mountEditor({ kind: 'task', recordId: 1 });
    const link = w.get('.read-md a');
    link.element.addEventListener('click', (e) => e.preventDefault());
    await link.trigger('click');
    await flushPromises();
    expect(w.get('.record-base').attributes('data-mode')).toBe('read');
  });

  it('编辑后取消还原草稿并回到阅读态，焦点回到编辑按钮且不触发脏标记', async () => {
    const w = await mountEditor({ kind: 'task', recordId: 1 });
    await w.get('[data-ws-edit]').trigger('click');
    await flushPromises();
    await w.get('textarea#tk-title').setValue('改过的标题');
    expect((w.vm as unknown as { isDirty: () => boolean }).isDirty()).toBe(true);

    await w.get('[data-form-cancel]').trigger('click');
    await flushPromises();
    expect(w.get('.record-base').attributes('data-mode')).toBe('read');
    expect(w.get('[data-read-field="title"] .read-value').text()).toBe('阅读态标题');
    expect((w.vm as unknown as { isDirty: () => boolean }).isDirty()).toBe(false);
    expect(document.activeElement).toBe(w.get('[data-ws-edit]').element);
  });

  it('头部无 X 关闭按钮，多个状态标签在 head 右侧纵向排列', async () => {
    const store = useHomeBoardStore();
    Object.assign(store.board!.tasks[0]!, { dueDate: '2026-12-20', planStart: '2026-12-20', needInfo: 1, owner: '', status: 'todo' });
    const w = await mountEditor({ kind: 'task', recordId: 1 });
    const head = w.get('.dr-head');
    expect(head.find('.ui-close-btn').exists()).toBe(false);
    expect(head.find('[data-form-back]').exists()).toBe(false);
    const alerts = head.get('[data-task-alerts]');
    expect(alerts.classes()).toContain('head-alerts');
    expect(head.element.lastElementChild).toBe(alerts.element);
    expect(alerts.findAll('.task-alert')).toHaveLength(3);
  });

  it('删除按钮位于底栏最左并仅发出删除请求事件，新建态不显示删除', async () => {
    const w = await mountEditor({ kind: 'task', recordId: 1 });
    const footerBtns = w.findAll('.dr-footer button');
    expect(footerBtns.map((b) => b.text())).toEqual(['删除', '关闭', '编辑']);
    expect(footerBtns[0]!.attributes('data-ws-delete')).toBeDefined();
    expect(footerBtns[0]!.classes()).toContain('danger');
    expect(w.find('.dr-head .more-menu').exists()).toBe(false);
    expect(w.find('.dr-head [data-delete-record]').exists()).toBe(false);

    await footerBtns[0]!.trigger('click');
    expect(w.emitted('delete-record')).toEqual([['task', 1, '阅读态标题']]);
    expect(w.emitted('request-close')).toBeUndefined();
    expect(w.get('.record-base').attributes('data-mode')).toBe('read');

    await w.get('[data-ws-edit]').trigger('click');
    await flushPromises();
    expect(w.findAll('.dr-footer button').map((b) => b.text())).toEqual(['删除', '取消', '保存工作项']);

    const wNew = await mountEditor({ kind: 'task', recordId: null });
    expect(wNew.find('[data-ws-delete]').exists()).toBe(false);
    expect(wNew.findAll('.dr-footer button').map((b) => b.text())).toEqual(['关闭', '创建工作项']);
  });

  it('阅读和编辑两种模式 axe 关键规则零违规', async () => {
    const w = await mountEditor({ kind: 'task', recordId: 1 });
    const rules = ['heading-order', 'aria-allowed-attr', 'nested-interactive', 'label-content-name-mismatch', 'aria-prohibited-attr'];
    const run = async () => (await axe.run(w.element as HTMLElement, { runOnly: { type: 'rule', values: rules } })).violations;
    expect(await run()).toEqual([]);
    await w.get('[data-ws-edit]').trigger('click');
    await flushPromises();
    expect(await run()).toEqual([]);
  });
});
