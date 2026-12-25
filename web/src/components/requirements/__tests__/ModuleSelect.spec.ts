import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { DOMWrapper, flushPromises, mount } from '@vue/test-utils';
import type { VueWrapper } from '@vue/test-utils';
import ModuleSelect from '../ModuleSelect.vue';
import type { FutureModule } from '../../../api/futureModules';
import { createFutureModule, deleteFutureModule, renameFutureModule } from '../../../api/futureModules';

vi.mock('../../../api/futureModules', () => ({
  fetchFutureModules: vi.fn(),
  createFutureModule: vi.fn(),
  renameFutureModule: vi.fn(),
  deleteFutureModule: vi.fn(),
}));

const formalModules = [
  { id: 1, name: '核心模块' },
  { id: 2, name: '报表模块' },
];
const futureModules: FutureModule[] = [
  { id: 11, name: '智能助手', deleted: false },
  { id: 12, name: '旧未来模块', deleted: true },
  { id: 13, name: '数据看板', deleted: false },
];

const wrappers: VueWrapper[] = [];

function apiOk<T>(data: T) {
  return { data, revision: 20, etag: null, meta: { etag: null, revision: 20, headers: new Headers() } };
}

function mountSelect(props: Record<string, unknown> = {}) {
  const wrapper = mount(ModuleSelect, {
    attachTo: document.body,
    props: { modelValue: null, formalModules, futureModules, ...props },
  });
  wrappers.push(wrapper);
  return wrapper;
}

function bodyQuery<T extends Element = HTMLElement>(testid: string): DOMWrapper<T> {
  const el = document.body.querySelector<T>(`[data-testid="${testid}"]`);
  expect(el, `missing testid ${testid}`).toBeTruthy();
  return new DOMWrapper(el!);
}

function menuExists(): boolean {
  return document.body.querySelector('.module-select-menu') !== null;
}

beforeEach(() => {
  vi.mocked(createFutureModule).mockReset();
  vi.mocked(renameFutureModule).mockReset();
  vi.mocked(deleteFutureModule).mockReset();
});

afterEach(() => {
  while (wrappers.length) wrappers.pop()!.unmount();
  document.body.innerHTML = '';
});

describe('ModuleSelect', () => {
  it('渲染正式/未来两组，正式项无改名删除，未来项可选中且过滤软删除', async () => {
    const wrapper = mountSelect({ modelValue: 11 });
    expect(wrapper.find('[role="combobox"]').text()).toContain('智能助手');
    await wrapper.find('[role="combobox"]').trigger('click');

    const groups = document.body.querySelectorAll('[role="group"]');
    expect([...groups].map((g) => g.getAttribute('aria-label'))).toEqual(['正式模块', '未来模块']);
    expect(document.body.textContent).toContain('正式模块');
    expect(document.body.textContent).toContain('未来模块');

    const formalGroup = groups[0]!;
    expect(formalGroup.querySelectorAll('[role="option"]').length).toBe(2);
    expect(formalGroup.querySelector('button[aria-label*="重命名"]')).toBeNull();
    expect(formalGroup.querySelector('button[aria-label*="删除"]')).toBeNull();

    expect(document.body.querySelector('[data-testid="req-module-select-future-option-11"]')).toBeTruthy();
    expect(document.body.querySelector('[data-testid="req-module-select-future-option-13"]')).toBeTruthy();
    expect(document.body.querySelector('[data-testid="req-module-select-future-option-12"]')).toBeNull();

    await bodyQuery('req-module-select-future-option-13').trigger('click');
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual([13]);
    expect(menuExists()).toBe(false);
    expect(document.activeElement).toBe(wrapper.find('[role="combobox"]').element);
  });

  it('已软删除未来模块不在选项中但可回显名称，modelLabel 可兜底', async () => {
    const wrapper = mountSelect({ modelValue: 12 });
    expect(wrapper.find('[role="combobox"]').text()).toContain('旧未来模块');
    await wrapper.setProps({ modelValue: 99, modelLabel: '历史已删模块' });
    expect(wrapper.find('[role="combobox"]').text()).toContain('历史已删模块');
  });

  it('下拉内新增成功后调用 API、清空输入、选中并关闭菜单', async () => {
    vi.mocked(createFutureModule).mockResolvedValue(apiOk({ id: 30, name: '新未来', deleted: false }));
    const wrapper = mountSelect();
    await wrapper.find('[role="combobox"]').trigger('click');
    await bodyQuery('req-module-select-future-new-input').setValue('  新未来  ');
    await bodyQuery('req-module-select-future-new-input').trigger('keydown', { key: 'Enter' });
    await flushPromises();

    expect(createFutureModule).toHaveBeenCalledWith('新未来');
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual([30]);
    expect(wrapper.emitted('changed')).toHaveLength(1);
    expect(menuExists()).toBe(false);

    await wrapper.find('[role="combobox"]').trigger('click');
    expect((bodyQuery('req-module-select-future-new-input').element as HTMLInputElement).value).toBe('');
  });

  it('改名原地编辑保存，菜单保持打开且不触发选中', async () => {
    vi.mocked(renameFutureModule).mockResolvedValue(apiOk({ id: 11, name: '智能助手 Pro', deleted: false }));
    const wrapper = mountSelect({ modelValue: 11 });
    await wrapper.find('[role="combobox"]').trigger('click');
    await bodyQuery('req-module-select-future-rename-btn-11').trigger('click');

    const input = bodyQuery<HTMLInputElement>('req-module-select-future-rename-input-11');
    expect((input.element as HTMLInputElement).value).toBe('智能助手');
    await input.setValue('智能助手 Pro');
    await bodyQuery('req-module-select-future-rename-save-11').trigger('click');
    await flushPromises();

    expect(renameFutureModule).toHaveBeenCalledWith(11, '智能助手 Pro');
    expect(wrapper.emitted('changed')).toHaveLength(1);
    expect(wrapper.emitted('update:modelValue')).toBeUndefined();
    expect(menuExists()).toBe(true);
    expect(document.body.querySelector('[data-testid="req-module-select-future-option-11"]')).toBeTruthy();
  });

  it('删除需二次确认，取消不调用 API，删除当前选中项后清空 modelValue 并 emit changed', async () => {
    vi.mocked(deleteFutureModule).mockResolvedValue(apiOk({ id: 11, deleted: true }));
    const wrapper = mountSelect({ modelValue: 11 });
    await wrapper.find('[role="combobox"]').trigger('click');

    await bodyQuery('req-module-select-future-delete-btn-11').trigger('click');
    expect(document.body.querySelector('[data-testid="req-module-select-future-delete-confirm-11"]')).toBeTruthy();
    expect(deleteFutureModule).not.toHaveBeenCalled();

    await bodyQuery('req-module-select-future-delete-cancel-11').trigger('click');
    expect(document.body.querySelector('[data-testid="req-module-select-future-option-11"]')).toBeTruthy();

    await bodyQuery('req-module-select-future-delete-btn-11').trigger('click');
    await bodyQuery('req-module-select-future-delete-confirm-11').trigger('click');
    await flushPromises();

    expect(deleteFutureModule).toHaveBeenCalledWith(11);
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual([null]);
    expect(wrapper.emitted('changed')).toHaveLength(1);
    expect(menuExists()).toBe(true);
  });

  it('API 失败时保留新增输入并在菜单内显示错误', async () => {
    vi.mocked(createFutureModule).mockRejectedValue(new Error('名称已存在'));
    const wrapper = mountSelect();
    await wrapper.find('[role="combobox"]').trigger('click');
    await bodyQuery('req-module-select-future-new-input').setValue('重复模块');
    await bodyQuery('req-module-select-future-new-btn').trigger('click');
    await flushPromises();

    const alert = document.body.querySelector('.module-select-menu [role="alert"]');
    expect(alert?.textContent).toContain('名称已存在');
    expect((bodyQuery<HTMLInputElement>('req-module-select-future-new-input').element as HTMLInputElement).value).toBe('重复模块');
    expect(wrapper.emitted('changed')).toBeUndefined();
    expect(menuExists()).toBe(true);
  });

  it('点击外部关闭，Escape 只关闭下拉并拦截抽屉/弹窗的全局 Escape 监听', async () => {
    const windowEsc = vi.fn();
    window.addEventListener('keydown', windowEsc);
    try {
      const wrapper = mountSelect();
      await wrapper.find('[role="combobox"]').trigger('click');
      expect(menuExists()).toBe(true);
      document.body.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true }));
      await wrapper.vm.$nextTick();
      expect(menuExists()).toBe(false);

      await wrapper.find('[role="combobox"]').trigger('click');
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
      await wrapper.vm.$nextTick();
      expect(menuExists()).toBe(false);
      expect(windowEsc).not.toHaveBeenCalled();
      expect(document.activeElement).toBe(wrapper.find('[role="combobox"]').element);
    } finally {
      window.removeEventListener('keydown', windowEsc);
    }
  });
});
