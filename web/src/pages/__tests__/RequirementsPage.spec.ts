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
    props: ['modelValue', 'id', 'error', 'label'],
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

async function mountPage(attachToBody = false): Promise<VueWrapper> {
  const wrapper = mount(RequirementsPage, {
    ...(attachToBody ? { attachTo: document.body } : {}),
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

async function chooseChildModuleAndDesc(wrapper: VueWrapper) {
  const futs = wrapper.findAllComponents({ name: 'V1MdField' });
  const childDesc = futs.find((c) => c.props('id') === 'req-link-child-desc')!;
  childDesc.vm.$emit('update:modelValue', '子需求描述正文');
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

describe('RequirementsPage 页头与标签操作区', () => {
  it('玻璃壳主行仅图标、H1 与返回，#add 与 AI资料录入位于标签栏右侧且不在主行', async () => {
    const wrapper = await mountPage();
    const shell = wrapper.get('header.ui-page-header-shell');
    expect(shell.find('.ui-page-header-icon').attributes('aria-hidden')).toBe('true');
    expect(shell.find('.ui-page-header-icon svg').exists()).toBe(true);
    const main = shell.get('.ui-page-header-main');
    expect(main.findAll('h1')).toHaveLength(1);
    expect(main.get('h1').text()).toBe('需求管理');
    expect(main.find('#count').exists()).toBe(false);
    expect(wrapper.find('#count').exists()).toBe(false);
    expect(main.find('#add').exists()).toBe(false);
    const kids = Array.from(main.element.children);
    expect(kids[0].classList.contains('ui-page-header-icon')).toBe(true);
    expect(kids[1].tagName).toBe('H1');
    expect(kids[kids.length - 1].classList.contains('ui-back-link')).toBe(true);

    const tabsBar = wrapper.get('.req-tabs-bar');
    expect(tabsBar.find('nav#tabs').exists()).toBe(true);
    const actions = tabsBar.get('.req-header-actions');
    expect(actions.get('#add').attributes('data-testid')).toBe('req-new-btn');
    expect(actions.get('.req-ai-link').text()).toContain('AI资料录入');
    expect(Array.from(tabsBar.element.children)[0].tagName).toBe('NAV');

    await actions.get('#add').trigger('click');
    expect(wrapper.find('[data-testid="req-drawer"]').exists()).toBe(true);
  });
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

describe('需求抽屉共享结构', () => {
  it('使用共享尺寸与左上关闭、标题紧随、固定底栏保存且正文为唯一滚动区', async () => {
    const wrapper = await mountPage();
    await wrapper.get('[data-testid="req-new-btn"]').trigger('click');

    const drawer = wrapper.get('[data-testid="req-drawer"]');
    expect(drawer.element.tagName).toBe('DIV');
    expect(drawer.classes()).toContain('ui-drawer-panel');
    expect(drawer.classes()).toContain('ui-drawer-panel--lg');
    expect(wrapper.findAll('h1')).toHaveLength(1);

    const header = drawer.find('.ui-drawer-header');
    const closeBtn = header.find('[data-testid="req-drawer-close"]');
    expect(closeBtn.classes()).toContain('ui-close-btn');
    expect(closeBtn.attributes('aria-label')).toBe('关闭详情');
    expect(header.element.firstElementChild).toBe(closeBtn.element);
    expect(closeBtn.element.compareDocumentPosition(header.get('h2#dt').element) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    const form = drawer.get('form#edit');
    const scroll = form.find('.scroll');
    const footer = form.find('footer.ui-drawer-footer');
    expect(scroll.element.contains(footer.element)).toBe(false);
    expect(scroll.classes()).toContain('ui-drawer-body');
    const saveBtn = footer.get('[data-testid="req-save-btn"]');
    expect(footer.element.lastElementChild).toBe(saveBtn.element);
    expect(saveBtn.attributes('type')).toBe('submit');
    expect(saveBtn.element.previousElementSibling?.textContent).toBe('取消');
    expect(footer.find('[data-testid="req-delete-btn"]').exists()).toBe(false);

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    await flushPromises();
    expect(wrapper.find('[data-testid="req-drawer"]').exists()).toBe(false);
    wrapper.unmount();
  });
});

describe('S-04b 与 S-08c 字段级错误、脏守卫与焦点回退', () => {
  it('主表单空提交时标题、提出人、描述具备字段错误关联并聚焦标题，输入修正后移除 aria-invalid', async () => {
    const wrapper = await mountPage(true);
    await wrapper.get('[data-testid="req-new-btn"]').trigger('click');
    await wrapper.get('#edit').trigger('submit');
    await flushPromises();
    await wrapper.vm.$nextTick();

    const title = document.getElementById('title') as HTMLInputElement;
    expect(title.getAttribute('aria-invalid')).toBe('true');
    const titleDesc = title.getAttribute('aria-describedby')!;
    expect(document.getElementById(titleDesc)?.textContent).toContain('请填写需求标题');
    expect(document.activeElement).toBe(title);

    const requester = document.querySelector<HTMLSelectElement>('[data-testid="req-requester"]')!;
    expect(requester.getAttribute('aria-invalid')).toBe('true');
    expect(document.getElementById(requester.getAttribute('aria-describedby')!)?.textContent).toContain('请填写提出人');

    const desc = document.querySelector<HTMLElement>('#req-description.ProseMirror');
    if (desc) {
      expect(desc.getAttribute('aria-invalid')).toBe('true');
      expect(document.getElementById(desc.getAttribute('aria-describedby')!)?.textContent).toContain('请填写需求描述');
    }

    await wrapper.get('[data-testid="req-title"]').setValue('修正后的需求标题');
    await wrapper.get('[data-testid="req-requester"]').setValue('林工');
    await flushPromises();
    expect(title.hasAttribute('aria-invalid')).toBe(false);
    expect(title.hasAttribute('aria-describedby')).toBe(false);
    expect(requester.hasAttribute('aria-invalid')).toBe(false);
  });

  it('新建关联子需求改为当前抽屉内联区：单层无叠模态、字段错误关联完整并焦点返回触发按钮', async () => {
    const wrapper = await mountPage(true);
    await wrapper.get('[data-testid="req-new-btn"]').trigger('click');
    const trigger = wrapper.get('[data-testid="req-link-new-open"]');
    (trigger.element as HTMLElement).focus();
    await trigger.trigger('click');
    await flushPromises();
    await wrapper.vm.$nextTick();

    const inline = document.querySelector<HTMLElement>('[data-testid="req-link-new-inline"]')!;
    expect(inline).toBeTruthy();
    expect(inline.getAttribute('role')).toBe('region');
    expect(inline.hasAttribute('aria-modal')).toBe(false);
    expect(inline.closest('#edit')).toBeTruthy();
    expect(inline.closest('.ui-dialog-panel')).toBeNull();
    expect(document.querySelectorAll('[aria-modal="true"]').length).toBe(1);
    expect(document.querySelectorAll('dialog[open]').length).toBe(0);
    expect(document.querySelectorAll('.ui-overlay').length).toBe(0);

    document.querySelector<HTMLButtonElement>('[data-testid="req-link-new-confirm"]')!.click();
    await flushPromises();
    await wrapper.vm.$nextTick();

    const title = document.querySelector<HTMLInputElement>('[data-testid="req-new-link-title"]')!;
    expect(title.getAttribute('aria-invalid')).toBe('true');
    expect(document.getElementById(title.getAttribute('aria-describedby')!)?.textContent).toContain('请填写需求标题');
    expect(document.activeElement).toBe(title);

    const descCmp = wrapper.findAllComponents({ name: 'V1MdField' }).find((c) => c.props('id') === 'req-link-child-desc')!;
    expect(descCmp.props('error')).toContain('请填写需求描述');

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    await flushPromises();
    expect(document.querySelector('[data-testid="req-link-new-inline"]')).toBeNull();
    expect(wrapper.find('[data-testid="req-drawer"]').exists()).toBe(true);
    await wrapper.vm.$nextTick();
    expect(document.activeElement).toBe(trigger.element);

    await trigger.trigger('click');
    await flushPromises();
    expect(document.querySelector('[data-testid="req-link-new-inline"]')).not.toBeNull();
    document.querySelector<HTMLButtonElement>('[data-testid="req-link-new-cancel"]')!.click();
    await flushPromises();
    await wrapper.vm.$nextTick();
    expect(document.querySelector('[data-testid="req-link-new-inline"]')).toBeNull();
    expect(document.activeElement).toBe(trigger.element);

    await trigger.trigger('click');
    await flushPromises();
    await wrapper.get('[data-testid="req-new-link-title"]').setValue('内联子需求标题');
    await wrapper.get('[data-testid="req-new-link-requester"]').setValue('林工');
    await wrapper.get('[data-testid="req-new-link-date"]').setValue('2027-01-05');
    await chooseChildModuleAndDesc(wrapper);
    await flushPromises();
    document.querySelector<HTMLButtonElement>('[data-testid="req-link-new-confirm"]')!.click();
    await flushPromises();
    await wrapper.vm.$nextTick();
    expect(document.querySelector('[data-testid="req-link-new-inline"]')).toBeNull();
    expect(document.activeElement).toBe(trigger.element);
    expect(document.querySelectorAll('[aria-modal="true"]').length).toBe(1);
  });

  it('服务端字段错误修改无关字段不清除，仅修改对应字段才逐项移除', async () => {
    vi.mocked(saveRequirement).mockRejectedValueOnce(
      new ApiError(400, 'invalid', '服务端校验失败', {
        fields: [
          { field: 'requester', message: '提出人不在服务端白名单' },
          { field: 'title', message: '标题命中服务端禁用词' },
        ],
      }),
    );
    const wrapper = await mountPage(true);
    await wrapper.get('tr.req-item .req-title-btn').trigger('click');
    await wrapper.get('[data-testid="req-title"]').setValue('业务草稿标题');
    await wrapper.get('#edit').trigger('submit');
    await flushPromises();

    const title = wrapper.get('[data-testid="req-title"]').element as HTMLInputElement;
    const requester = wrapper.get('[data-testid="req-requester"]').element as HTMLSelectElement;
    expect(title.getAttribute('aria-invalid')).toBe('true');
    expect(requester.getAttribute('aria-invalid')).toBe('true');
    const titleErrId = title.getAttribute('aria-describedby')!;
    expect(document.getElementById(titleErrId)?.textContent).toContain('标题命中服务端禁用词');

    await wrapper.get('[data-testid="req-proposed-at"]').setValue('2027-02-02');
    await flushPromises();
    expect(title.getAttribute('aria-invalid')).toBe('true');
    expect(requester.getAttribute('aria-invalid')).toBe('true');
    expect(document.getElementById(titleErrId)).not.toBeNull();

    await wrapper.get('[data-testid="req-requester"]').setValue('林工');
    await flushPromises();
    expect(requester.hasAttribute('aria-invalid')).toBe(false);
    expect(title.getAttribute('aria-invalid')).toBe('true');

    await wrapper.get('[data-testid="req-title"]').setValue('修正后的业务标题');
    await flushPromises();
    expect(title.hasAttribute('aria-invalid')).toBe(false);
    expect(document.getElementById(titleErrId)).toBeNull();
  });

  it('脏数据关闭先弹确认：继续编辑保留输入，Escape 再触发后放弃修改才关闭并焦点返回新建按钮', async () => {
    const wrapper = await mountPage(true);
    const newBtn = wrapper.get('[data-testid="req-new-btn"]');
    (newBtn.element as HTMLElement).focus();
    await newBtn.trigger('click');
    await wrapper.get('[data-testid="req-title"]').setValue('未保存的需求草稿');
    await flushPromises();

    await wrapper.get('[data-testid="req-drawer-close"]').trigger('click');
    await flushPromises();
    expect(wrapper.find('[data-testid="req-drawer"]').exists()).toBe(true);
    expect(document.querySelector('[role="alertdialog"]')).toBeTruthy();

    document.querySelector<HTMLButtonElement>('[data-testid="req-dirty-stay"]')!.click();
    await flushPromises();
    expect(document.querySelector('[role="alertdialog"]')).toBeNull();
    expect((wrapper.get('[data-testid="req-title"]').element as HTMLInputElement).value).toBe('未保存的需求草稿');

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    await flushPromises();
    expect(wrapper.find('[data-testid="req-drawer"]').exists()).toBe(true);
    expect(document.querySelector('[role="alertdialog"]')).toBeTruthy();

    document.querySelector<HTMLButtonElement>('[data-testid="req-dirty-discard"]')!.click();
    await flushPromises();
    await wrapper.vm.$nextTick();
    expect(wrapper.find('[data-testid="req-drawer"]').exists()).toBe(false);
    expect(document.activeElement).toBe(newBtn.element);
  });

  it('保存 500 后草稿保留、不显示成功反馈，按 Escape 触发未保存确认而非丢弃', async () => {
    vi.mocked(saveRequirement).mockRejectedValueOnce(new ApiError(500, 'server_error', '服务器内部错误'));
    const wrapper = await mountPage(true);
    await wrapper.get('[data-testid="req-new-btn"]').trigger('click');
    await fillValidCreateForm(wrapper, '500 保护的需求草稿');
    await wrapper.get('#edit').trigger('submit');
    await flushPromises();

    expect(wrapper.find('[data-testid="req-drawer"]').exists()).toBe(true);
    expect((wrapper.get('[data-testid="req-title"]').element as HTMLInputElement).value).toBe('500 保护的需求草稿');
    expect(wrapper.get('[data-testid="req-error"]').text()).toContain('服务器内部错误');
    expect(wrapper.find('[data-testid="req-saved-notice"]').exists()).toBe(false);

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    await flushPromises();
    expect(wrapper.find('[data-testid="req-drawer"]').exists()).toBe(true);
    expect(document.querySelector('[role="alertdialog"]')).toBeTruthy();
    expect((wrapper.get('[data-testid="req-title"]').element as HTMLInputElement).value).toBe('500 保护的需求草稿');
  });


  it('内联子需求未确认草稿纳入主抽屉守卫：叉号与 Escape 拦截且继续编辑保留子草稿', async () => {
    const wrapper = await mountPage(true);
    await wrapper.get('[data-testid="req-new-btn"]').trigger('click');
    await flushPromises();
    await wrapper.get('[data-testid="req-link-new-open"]').trigger('click');
    await wrapper.get('[data-testid="req-new-link-title"]').setValue('未确认的子需求草稿标题');
    await wrapper.get('[data-testid="req-new-link-requester"]').setValue('子需求草稿提出人');
    await flushPromises();

    await wrapper.get('[data-testid="req-drawer-close"]').trigger('click');
    await flushPromises();
    expect(document.querySelector('[role="alertdialog"]')).toBeTruthy();
    expect(document.querySelector('[data-testid="req-drawer"]')).not.toBeNull();
    expect(document.querySelector('[data-testid="req-link-new-inline"]')).not.toBeNull();
    expect(document.querySelector('[data-testid="req-dirty-save"]')).toBeNull();
    expect(document.querySelector<HTMLInputElement>('[data-testid="req-new-link-title"]')!.value).toBe('未确认的子需求草稿标题');

    document.querySelector<HTMLButtonElement>('[data-testid="req-dirty-stay"]')!.click();
    await flushPromises();
    expect(document.querySelector('[role="alertdialog"]')).toBeNull();
    expect(document.querySelector('[data-testid="req-link-new-inline"]')).not.toBeNull();
    expect(document.querySelector<HTMLInputElement>('[data-testid="req-new-link-title"]')!.value).toBe('未确认的子需求草稿标题');

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    await flushPromises();
    expect(document.querySelector('[role="alertdialog"]')).toBeTruthy();
    expect(document.querySelector('[data-testid="req-link-new-inline"]')).not.toBeNull();
    expect(document.querySelector<HTMLInputElement>('[data-testid="req-new-link-title"]')!.value).toBe('未确认的子需求草稿标题');

    document.querySelector<HTMLButtonElement>('[data-testid="req-dirty-stay"]')!.click();
    await flushPromises();
    expect(document.querySelector<HTMLInputElement>('[data-testid="req-new-link-requester"]')!.value).toBe('子需求草稿提出人');

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    await flushPromises();
    document.querySelector<HTMLButtonElement>('[data-testid="req-dirty-discard"]')!.click();
    await flushPromises();
    await wrapper.vm.$nextTick();
    expect(document.querySelector('[data-testid="req-drawer"]')).toBeNull();
    expect(document.querySelector('[data-testid="req-link-new-inline"]')).toBeNull();
  });
});
