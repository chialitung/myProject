import { flushPromises, mount } from '@vue/test-utils';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import StakeholdersTab from '../StakeholdersTab.vue';

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  patch: vi.fn(),
  put: vi.fn(),
  freshWorkspaceRevision: vi.fn(),
  applyRevision: vi.fn(),
}));

vi.mock('../../../api/client', () => ({
  apiClient: { get: mocks.get, post: mocks.post, patch: mocks.patch, put: mocks.put },
}));
vi.mock('../../../api/ai', () => ({ freshWorkspaceRevision: mocks.freshWorkspaceRevision }));
vi.mock('../../../stores/workspace', () => ({
  useWorkspaceStore: () => ({ applyRevision: mocks.applyRevision }),
}));

const roster = [
  {
    id: 1,
    name: '张三',
    role: '研发负责人与跨部门项目协调人（超长角色描述用于验证折行显示）',
    email: 'zhangsan.long.address@example.com',
    note: '负责每周进度汇总与风险同步，备注内容需要完整展示且不能截断。',
    enabled: true,
  },
  {
    id: 2,
    name: '李四',
    role: '产品经理',
    email: 'lisi@example.com',
    note: '',
    enabled: false,
  },
];

let stakeholderData = roster;

async function mountTab() {
  const wrapper = mount(StakeholdersTab, { global: { stubs: { Teleport: true } } });
  await flushPromises();
  return wrapper;
}

describe('StakeholdersTab roster UX', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    stakeholderData = roster.map((r) => ({ ...r }));
    mocks.get.mockImplementation(async (url: string) => {
      if (url === '/stakeholders') return { data: stakeholderData.map((r) => ({ ...r })), revision: 1 };
      if (url === '/settings/board-preferences') return { data: { reporter_stakeholder_id: 1, revision: 4 }, revision: 4 };
      return { data: {} };
    });
    mocks.freshWorkspaceRevision.mockResolvedValue(5);
    mocks.applyRevision.mockResolvedValue(undefined);
    mocks.patch.mockResolvedValue({ data: {}, revision: 5 });
  });

  it('renders full read-only info and cancelling edit leaves row unchanged', async () => {
    const wrapper = await mountTab();

    expect(wrapper.text()).toContain(roster[0].role);
    expect(wrapper.text()).toContain(roster[0].email);
    expect(wrapper.text()).toContain(roster[0].note);
    expect(wrapper.find('input[aria-label="姓名"]').exists()).toBe(false);

    const items = wrapper.findAll('.st-row');
    expect(items[0].get('[data-testid="stakeholder-reporter-badge-1"]').text()).toBe('每周汇报人');
    expect(items[0].get('[data-testid="stakeholder-set-reporter-1"]').text()).toBe('取消汇报人');
    expect(items[1].text()).toContain('已停用');
    expect(items[1].find('[data-testid="stakeholder-reporter-badge-2"]').exists()).toBe(false);

    const disabledNotDesignatedToggle = items[1].get('[data-testid="stakeholder-set-reporter-2"]');
    expect(disabledNotDesignatedToggle.attributes('disabled')).toBeDefined();

    await items[0].get('[data-testid="stakeholder-edit-btn"]').trigger('click');
    const nameInput = wrapper.get('input[aria-label="姓名"]');
    expect((nameInput.element as HTMLInputElement).value).toBe('张三');
    await nameInput.setValue('张三改');
    await wrapper.get('textarea[aria-label="备注"]').setValue('临时草稿备注');

    await wrapper.get('[data-testid="stakeholder-cancel-btn"]').trigger('click');
    expect(wrapper.find('input[aria-label="姓名"]').exists()).toBe(false);
    expect(wrapper.text()).toContain('张三');
    expect(wrapper.text()).not.toContain('张三改');
    expect(wrapper.text()).not.toContain('临时草稿备注');
    expect(wrapper.text()).toContain(roster[0].note);
    expect(mocks.patch).not.toHaveBeenCalled();
  });

  it('keeps draft on failed save and saves with PATCH If-Match on retry', async () => {
    mocks.patch.mockRejectedValueOnce(new Error('网络错误'));
    const wrapper = await mountTab();

    await wrapper.findAll('.st-row')[0].get('[data-testid="stakeholder-edit-btn"]').trigger('click');
    await wrapper.get('input[aria-label="姓名"]').setValue('张三新名');
    await wrapper.get('[data-testid="stakeholder-save-btn"]').trigger('click');
    await flushPromises();

    expect(wrapper.get('[role="alert"]').text()).toContain('网络错误');
    expect((wrapper.get('input[aria-label="姓名"]').element as HTMLInputElement).value).toBe('张三新名');
    expect(mocks.patch).toHaveBeenCalledWith(
      '/stakeholders/1',
      expect.objectContaining({ name: '张三新名' }),
      { ifMatch: 5 },
    );
  });

  it('clears search on add, shows inline editor, and removes blank row on cancel', async () => {
    const wrapper = await mountTab();
    const searchInput = wrapper.get('[data-testid="stakeholder-search"]');
    await searchInput.setValue('李四');
    expect(wrapper.findAll('.st-row')).toHaveLength(1);

    await wrapper.get('[data-testid="stakeholder-add-btn"]').trigger('click');
    expect((searchInput.element as HTMLInputElement).value).toBe('');
    expect(wrapper.findAll('.st-row')).toHaveLength(3);
    expect((wrapper.get('input[aria-label="姓名"]').element as HTMLInputElement).value).toBe('');
    expect(wrapper.findAll('input[aria-label="姓名"]')).toHaveLength(1);

    await wrapper.get('[data-testid="stakeholder-cancel-btn"]').trigger('click');
    expect(wrapper.findAll('.st-row')).toHaveLength(2);
    expect(wrapper.find('input[aria-label="姓名"]').exists()).toBe(false);
    expect(mocks.post).not.toHaveBeenCalled();
  });

  it('shows clearable empty state when search matches nothing', async () => {
    const wrapper = await mountTab();
    const searchInput = wrapper.get('[data-testid="stakeholder-search"]');
    await searchInput.setValue('不存在的姓名xyz');

    expect(wrapper.find('[data-testid="stakeholder-set-reporter-1"]').exists()).toBe(false);
    const empty = wrapper.get('[data-testid="stakeholder-search-empty"]');
    expect(empty.text()).toContain('没有匹配的干系人');

    const clearBtn = empty.findAll('button').find((b) => b.text() === '清除搜索');
    expect(clearBtn).toBeDefined();
    await clearBtn!.trigger('click');

    expect((searchInput.element as HTMLInputElement).value).toBe('');
    expect(wrapper.findAll('.st-row')).toHaveLength(2);
  });
});
