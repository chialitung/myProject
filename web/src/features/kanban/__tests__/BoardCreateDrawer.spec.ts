import { flushPromises, mount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { defineComponent, h, nextTick } from 'vue';
import BoardCreateDrawer from '../BoardCreateDrawer.vue';
import { useHomeBoardStore } from '../../../stores/homeBoard';

const saveMock = vi.fn(async () => true);
let dirtyMock = false;

const V1RecordEditorStub = defineComponent({
  name: 'V1RecordEditor',
  props: { kind: String, externalChrome: Boolean },
  emits: ['request-close', 'saved', 'open-record', 'toast', 'need-conflict'],
  setup(_, { expose }) {
    expose({ isDirty: () => dirtyMock, save: saveMock });
    return () => h('div', { class: 'stub-v1-editor' });
  },
});

describe('BoardCreateDrawer 共享抽屉结构', () => {
  let pinia: ReturnType<typeof createPinia>;

  beforeEach(() => {
    saveMock.mockClear();
    dirtyMock = false;
    pinia = createPinia();
    setActivePinia(pinia);
    vi.spyOn(useHomeBoardStore(pinia), 'load').mockImplementation(async () => undefined as never);
  });

  afterEach(() => {
    document.body.innerHTML = '';
    vi.restoreAllMocks();
  });

  async function mountDrawer(kind: 'task' | 'risk' | 'agenda' = 'task') {
    const wrapper = mount(BoardCreateDrawer, {
      props: { open: true, kind, nonce: 1 },
      attachTo: document.body,
      global: {
        plugins: [pinia],
        stubs: { V1RecordEditor: V1RecordEditorStub },
      },
    });
    await flushPromises();
    await nextTick();
    return wrapper;
  }

  it('左上关闭→标题、正文与固定底栏分离，主操作保留 #tk-save / data-ws-save / form-save-btn 并调用编辑器保存', async () => {
    const wrapper = await mountDrawer('task');
    try {
      const root = document.querySelector<HTMLElement>('[data-testid="v1-workspace"]')!;
      expect(root.classList.contains('board-create-drawer')).toBe(true);
      expect(root.hasAttribute('hidden')).toBe(false);
      expect(root.getAttribute('aria-labelledby')).toBe('ws-title');

      const header = root.querySelector<HTMLElement>('.ui-drawer-header')!;
      const closeBtn = header.querySelector<HTMLButtonElement>('.ui-close-btn')!;
      expect(header.firstElementChild).toBe(closeBtn);
      expect(closeBtn.getAttribute('aria-label')).toBe('关闭');
      const title = header.querySelector<HTMLElement>('h2#ws-title')!;
      expect(title.textContent).toBe('新建工作项');
      expect(closeBtn.compareDocumentPosition(title) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

      expect(wrapper.findComponent(V1RecordEditorStub).props('externalChrome')).toBe(true);
      expect(root.querySelector('.record-editor > .dr-head')).toBeNull();

      const body = root.querySelector<HTMLElement>('.board-create-body')!;
      const footer = root.querySelector<HTMLElement>('.board-create-footer')!;
      expect(footer.parentElement).toBe(root);
      expect(body.contains(footer)).toBe(false);

      const saveBtn = footer.querySelector<HTMLButtonElement>('[data-ws-save]')!;
      expect(saveBtn.id).toBe('tk-save');
      expect(saveBtn.getAttribute('data-testid')).toBe('form-save-btn');
      expect(footer.lastElementChild).toBe(saveBtn);
      expect(saveBtn.previousElementSibling?.textContent).toBe('取消');

      saveBtn.click();
      await flushPromises();
      expect(saveMock).toHaveBeenCalledTimes(1);

      closeBtn.click();
      await flushPromises();
      expect(wrapper.emitted('update:open')?.at(-1)).toEqual([false]);
    } finally {
      wrapper.unmount();
    }
  });

  it('风险与事项类型保留各自保存按钮 ID 与标题', async () => {
    const riskWrapper = await mountDrawer('risk');
    try {
      expect(document.querySelector('#rk-save')).toBeTruthy();
      expect(document.querySelector('#ws-title')?.textContent).toBe('新建风险项');
    } finally {
      riskWrapper.unmount();
    }

    const agendaWrapper = await mountDrawer('agenda');
    try {
      expect(document.querySelector('#ag-save')).toBeTruthy();
      expect(document.querySelector('#ws-title')?.textContent).toBe('新建事项');
    } finally {
      agendaWrapper.unmount();
    }
  });
});
