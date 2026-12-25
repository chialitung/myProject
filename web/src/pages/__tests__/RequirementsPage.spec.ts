import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import type { VueWrapper } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import type { Pinia } from 'pinia';
import RequirementsPage from '../RequirementsPage.vue';
import { useWorkspaceStore } from '../../stores/workspace';
import { useHomeBoardStore } from '../../stores/homeBoard';
import { fetchRequirements, saveRequirement } from '../../api/requirements';
import { ApiError } from '../../api/client';
import { fetchFutureModules } from '../../api/futureModules';
import { LAST_REQ_MODULE_STORAGE_KEY } from '../../features/requirements/requirementLogic';

vi.mock('vue-router', () => ({
  useRoute: () => ({ query: {} }),
}));

vi.mock('../../api/requirements', () => ({
  fetchRequirements: vi.fn(),
  saveRequirement: vi.fn(),
  deleteRequirement: vi.fn(),
}));

vi.mock('../../api/futureModules', () => ({
  fetchFutureModules: vi.fn(),
}));

vi.mock('../../api/ai', () => ({
  freshWorkspaceRevision: vi.fn().mockResolvedValue(1),
}));

vi.mock('../../features/home-v1/V1MdField.vue', () => ({
  default: {
    name: 'V1MdField',
    props: ['modelValue'],
    emits: ['update:modelValue'],
    template: '<div />',
  },
}));

vi.mock('../../features/ai/FieldAiReviewDialog.vue', () => ({
  default: { name: 'FieldAiReviewDialog', template: '<div />' },
}));

const wrappers: VueWrapper[] = [];
let pinia: Pinia;

function mockSaveSuccess() {
  vi.mocked(saveRequirement).mockImplementation(async (payload: Record<string, unknown>) => ({
    data: { item: { ...payload, progress: [] }, links: [] },
    revision: 2,
  }) as never);
}

async function mountPage(): Promise<VueWrapper> {
  const wrapper = mount(RequirementsPage, {
    global: {
      plugins: [pinia],
      stubs: {
        RouterLink: { template: '<a><slot /></a>' },
      },
    },
  });
  wrappers.push(wrapper);
  await flushPromises();
  return wrapper;
}

async function chooseFormalModule(wrapper: VueWrapper, id: number) {
  await wrapper.get('[data-testid="req-module"]').trigger('click');
  const option = document.querySelector<HTMLButtonElement>(`[data-testid="req-module-formal-option-${id}"]`);
  expect(option).toBeTruthy();
  option!.click();
  await wrapper.vm.$nextTick();
}

async function fillValidCreateForm(wrapper: VueWrapper, title: string) {
  await wrapper.get('[data-testid="req-title"]').setValue(title);
  await wrapper.get('[data-testid="req-requester"]').setValue('林工');
  const desc = wrapper.findAllComponents({ name: 'V1MdField' })[0]!;
  desc.vm.$emit('update:modelValue', '需求场景描述');
  await wrapper.vm.$nextTick();
}

beforeEach(() => {
  localStorage.clear();
  pinia = createPinia();
  setActivePinia(pinia);
  const workspace = useWorkspaceStore();
  workspace.modules = [
    { id: 1, name: '核心模块' },
    { id: 2, name: '报表模块' },
  ] as never;
  workspace.stakeholders = [
    { id: 1, name: '林工', enabled: 1 },
    { id: 2, name: '周工', enabled: true },
    { id: 3, name: '停用干系人', enabled: 0 },
  ];
  const homeBoard = useHomeBoardStore();
  vi.spyOn(homeBoard, 'load').mockResolvedValue(undefined);
  vi.mocked(fetchRequirements).mockResolvedValue({
    data: {
      items: [{
        id: 'R1', title: '已有需求', requester: '外部提出人', proposed_at: '2026-12-01',
        description: '说明', status: 'review', version: '', reason: '', module_id: 1,
      }],
      links: [],
    },
  } as never);
  vi.mocked(fetchFutureModules).mockResolvedValue({
    data: { items: [{ id: 21, name: '未来支付模块', deleted: false }] },
  } as never);
  mockSaveSuccess();
});

afterEach(() => {
  while (wrappers.length) wrappers.pop()!.unmount();
});

describe('RequirementsPage 提出人下拉选项', () => {
  it('提出人为原生 select，包含启用干系人与历史提出人、排除停用干系人并可直接选择', async () => {
    const wrapper = await mountPage();
    await wrapper.get('[data-testid="req-new-btn"]').trigger('click');
    const select = wrapper.get('[data-testid="req-requester"]');
    expect(select.element.tagName).toBe('SELECT');
    expect(select.attributes('list')).toBeUndefined();
    expect(select.attributes('required')).toBeDefined();
    expect(wrapper.find('#req-people').exists()).toBe(false);

    const values = select.findAll('option')
      .map((o) => (o.element as HTMLOptionElement).value);
    expect(values[0]).toBe('');
    expect(select.find('option[value=""]').text()).toBe('请选择干系人');
    expect(values).toContain('林工');
    expect(values).toContain('周工');
    expect(values).toContain('外部提出人');
    expect(values).not.toContain('停用干系人');
    expect(values.filter((v) => v === '林工')).toHaveLength(1);

    await select.setValue('周工');
    expect((select.element as HTMLSelectElement).value).toBe('周工');
  });

  it('编辑旧需求时保留非干系人的历史提出人值', async () => {
    const wrapper = await mountPage();
    await wrapper.get('tr.req-item .req-title-btn').trigger('click');
    const select = wrapper.get('[data-testid="req-requester"]');
    expect((select.element as HTMLSelectElement).value).toBe('外部提出人');
  });
});

describe('RequirementsPage 新建保存关闭与模块记忆', () => {
  it('新建保存成功自动关闭抽屉并记忆模块，再次新建与刷新后默认该模块', async () => {
    const wrapper = await mountPage();
    await wrapper.get('[data-testid="req-new-btn"]').trigger('click');
    expect(wrapper.get('[data-testid="req-module"]').text()).toContain('核心模块');

    await chooseFormalModule(wrapper, 2);
    await fillValidCreateForm(wrapper, '第一条需求');
    await wrapper.get('#edit').trigger('submit');
    await flushPromises();

    expect(saveRequirement).toHaveBeenCalledTimes(1);
    expect(wrapper.find('[data-testid="req-drawer"]').exists()).toBe(false);
    expect(localStorage.getItem(LAST_REQ_MODULE_STORAGE_KEY)).toBe('2');

    await wrapper.get('[data-testid="req-new-btn"]').trigger('click');
    expect(wrapper.get('[data-testid="req-module"]').text()).toContain('报表模块');
    wrapper.unmount();

    const remounted = await mountPage();
    await remounted.get('[data-testid="req-new-btn"]').trigger('click');
    expect(remounted.get('[data-testid="req-module"]').text()).toContain('报表模块');
  });

  it('兼容记忆未来模块；模块删除或失效时回退到首个正式模块', async () => {
    localStorage.setItem(LAST_REQ_MODULE_STORAGE_KEY, '21');
    const wrapper = await mountPage();
    await wrapper.get('[data-testid="req-new-btn"]').trigger('click');
    expect(wrapper.get('[data-testid="req-module"]').text()).toContain('未来支付模块');
    await wrapper.get('[data-testid="req-drawer-close"]').trigger('click');

    vi.mocked(fetchFutureModules).mockResolvedValue({
      data: { items: [{ id: 21, name: '未来支付模块', deleted: true }] },
    } as never);
    wrapper.unmount();
    const remounted = await mountPage();
    await remounted.get('[data-testid="req-new-btn"]').trigger('click');
    expect(remounted.get('[data-testid="req-module"]').text()).toContain('核心模块');

    localStorage.setItem(LAST_REQ_MODULE_STORAGE_KEY, '99999');
    await remounted.get('[data-testid="req-drawer-close"]').trigger('click');
    await remounted.get('[data-testid="req-new-btn"]').trigger('click');
    expect(remounted.get('[data-testid="req-module"]').text()).toContain('核心模块');
  });

  it('本地校验失败保持抽屉打开且不调用保存接口', async () => {
    const wrapper = await mountPage();
    await wrapper.get('[data-testid="req-new-btn"]').trigger('click');
    await wrapper.get('#edit').trigger('submit');
    await flushPromises();

    expect(wrapper.find('[data-testid="req-drawer"]').exists()).toBe(true);
    expect(wrapper.get('[data-testid="req-error"]').text()).toContain('请填写需求标题');
    expect(saveRequirement).not.toHaveBeenCalled();
    expect(localStorage.getItem(LAST_REQ_MODULE_STORAGE_KEY)).toBeNull();
  });

  it('接口失败保持抽屉打开、显示错误且不写入模块记忆', async () => {
    vi.mocked(saveRequirement).mockRejectedValue(new Error('网络异常测试'));
    const wrapper = await mountPage();
    await wrapper.get('[data-testid="req-new-btn"]').trigger('click');
    await chooseFormalModule(wrapper, 2);
    await fillValidCreateForm(wrapper, '会失败的草稿');
    await wrapper.get('#edit').trigger('submit');
    await flushPromises();

    expect(wrapper.find('[data-testid="req-drawer"]').exists()).toBe(true);
    expect(wrapper.get('[data-testid="req-error"]').text()).toContain('网络异常测试');
    expect((wrapper.get('[data-testid="req-title"]').element as HTMLInputElement).value).toBe('会失败的草稿');
    expect(localStorage.getItem(LAST_REQ_MODULE_STORAGE_KEY)).toBeNull();
  });

  it('编辑已有需求保存成功后关闭抽屉且不覆盖新建模块记忆', async () => {
    localStorage.setItem(LAST_REQ_MODULE_STORAGE_KEY, '2');
    const wrapper = await mountPage();
    await wrapper.get('tr.req-item .req-title-btn').trigger('click');
    expect(wrapper.get('[data-testid="req-title"]').element).toHaveProperty('value', '已有需求');
    await wrapper.get('[data-testid="req-title"]').setValue('已修改的需求标题');

    await wrapper.get('#edit').trigger('submit');
    await flushPromises();

    expect(saveRequirement).toHaveBeenCalledTimes(1);
    expect(wrapper.find('[data-testid="req-drawer"]').exists()).toBe(false);
    expect(localStorage.getItem(LAST_REQ_MODULE_STORAGE_KEY)).toBe('2');
  });

  it('编辑本地校验失败保持抽屉打开、保留输入且不调用保存接口', async () => {
    const wrapper = await mountPage();
    await wrapper.get('tr.req-item .req-title-btn').trigger('click');
    await wrapper.get('[data-testid="req-title"]').setValue('');

    await wrapper.get('#edit').trigger('submit');
    await flushPromises();

    expect(saveRequirement).not.toHaveBeenCalled();
    expect(wrapper.find('[data-testid="req-drawer"]').exists()).toBe(true);
    expect(wrapper.get('[data-testid="req-error"]').text()).toContain('请填写需求标题');
  });

  it('编辑接口返回 412 冲突保持抽屉打开并保留输入', async () => {
    vi.mocked(saveRequirement).mockRejectedValueOnce(
      new ApiError(412, 'revision_conflict', '数据版本冲突，请刷新后重试'),
    );
    const wrapper = await mountPage();
    await wrapper.get('tr.req-item .req-title-btn').trigger('click');
    await wrapper.get('[data-testid="req-title"]').setValue('冲突时保留的标题草稿');

    await wrapper.get('#edit').trigger('submit');
    await flushPromises();

    expect(saveRequirement).toHaveBeenCalledTimes(1);
    expect(wrapper.find('[data-testid="req-drawer"]').exists()).toBe(true);
    expect(wrapper.get('[data-testid="req-error"]').text()).toContain('数据版本冲突');
    expect((wrapper.get('[data-testid="req-title"]').element as HTMLInputElement).value).toBe('冲突时保留的标题草稿');
  });
});
