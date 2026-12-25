import { flushPromises, mount } from '@vue/test-utils';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import AiSettingsTab from './AiSettingsTab.vue';
import DataSettingsTab from './DataSettingsTab.vue';
import SystemSettingsTab from './SystemSettingsTab.vue';

const mocks = vi.hoisted(() => ({
  getAiSettings: vi.fn(),
  saveAiSettings: vi.fn(),
  freshWorkspaceRevision: vi.fn(),
  fetchAiModels: vi.fn(),
  clearAiApiKey: vi.fn(),
  getAiUsageStats: vi.fn(),
  previewImport: vi.fn(),
  applyImport: vi.fn(),
  getAutostartSettings: vi.fn(),
  putAutostartSettings: vi.fn(),
}));

vi.mock('../../api/ai', () => ({
  getAiSettings: mocks.getAiSettings,
  saveAiSettings: mocks.saveAiSettings,
  freshWorkspaceRevision: mocks.freshWorkspaceRevision,
}));

vi.mock('../../api/settings', () => ({
  getDiagnostics: vi.fn().mockResolvedValue({ data: { posix_permissions_effective: true, database: {} } }),
  listBackups: vi.fn().mockResolvedValue({ data: { items: [] } }),
  previewImport: mocks.previewImport,
  applyImport: mocks.applyImport,
  applyImportStatus: vi.fn(),
  createBackup: vi.fn(),
  createExport: vi.fn(),
  backupDownloadUrl: (name: string) => `/api/v2/backups/${name}/download`,
  restoreCheckBackup: vi.fn(),
  getAutostartSettings: mocks.getAutostartSettings,
  putAutostartSettings: mocks.putAutostartSettings,
}));

vi.mock('./aiExtrasApi', () => ({
  fetchAiModels: mocks.fetchAiModels,
  clearAiApiKey: mocks.clearAiApiKey,
  getAiUsageStats: mocks.getAiUsageStats,
}));

vi.mock('./EnvironmentSwitchCard.vue', () => ({
  default: { name: 'EnvironmentSwitchCard', template: '<div />' },
}));

const usageFixture = {
  today: {
    date: '2026-12-23', calls: 2, prompt_tokens: 150, completion_tokens: 30, total_tokens: 180,
    estimated_cost_yuan: 0.003, actual_cost_yuan: 0.002,
  },
  daily: [{
    date: '2026-12-23', calls: 2, prompt_tokens: 150, completion_tokens: 30, total_tokens: 180,
    estimated_cost_yuan: 0.003, actual_cost_yuan: 0.002, peak_calls: 1, offpeak_calls: 1,
  }],
};

describe('settings extras components', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.getAiSettings.mockResolvedValue({
      data: {
        provider: 'deepseek', model: 'deepseek-chat', base_url: 'https://api.deepseek.com',
        enabled: true, has_api_key: true, key_source: 'config_file', allowed_hosts: ['api.deepseek.com'],
      },
      revision: 1,
    });
    mocks.freshWorkspaceRevision.mockResolvedValue(1);
    mocks.getAiUsageStats.mockResolvedValue({ data: usageFixture, revision: 1 });
    mocks.fetchAiModels.mockResolvedValue({
      data: { ok: true, models: ['deepseek-chat', 'deepseek-reasoner'], message: '获取到 2 个可用模型' },
      revision: 1,
    });
    mocks.clearAiApiKey.mockResolvedValue({ data: { has_api_key: false, key_source: 'none' }, revision: 2 });
    mocks.getAutostartSettings.mockResolvedValue({
      data: { enabled: false, supported: true, platform: 'linux', method: 'systemd' },
    });
    mocks.putAutostartSettings.mockImplementation(async (enabled: boolean) => ({
      data: { enabled, supported: true, platform: 'linux', method: 'systemd' },
    }));
  });

  it('AiSettingsTab fetches models, selects model, clears key and renders usage', async () => {
    const wrapper = mount(AiSettingsTab, { global: { stubs: { Teleport: true } } });
    await flushPromises();

    await wrapper.get('[data-testid="ai-test-btn"]').trigger('click');
    await flushPromises();
    expect(mocks.fetchAiModels).toHaveBeenCalledTimes(1);
    expect(wrapper.get('[data-testid="ai-test-result"]').text()).toContain('获取到 2 个可用模型');
    expect(wrapper.get('[data-testid="ai-models-result"]').text()).toContain('2');

    await wrapper.get('[data-testid="ai-model-select"]').setValue('deepseek-reasoner');
    expect((wrapper.get('[data-testid="ai-model"]').element as HTMLInputElement).value).toBe('deepseek-reasoner');

    expect(wrapper.get('[data-testid="ai-usage-card"]').isVisible()).toBe(true);
    expect(wrapper.get('[data-testid="ai-usage-today"]').text()).toContain('0.0030');
    expect(wrapper.findAll('[data-testid="ai-usage-table"] tbody tr')).toHaveLength(1);

    await wrapper.get('[data-testid="ai-clear-key"]').trigger('click');
    await wrapper.get('[data-testid="ai-clear-key-confirm"]').trigger('click');
    await flushPromises();
    expect(mocks.clearAiApiKey).toHaveBeenCalledWith(1);
    expect(wrapper.get('[data-testid="ai-settings-saved"]').text()).toBe('密钥已清除');
  });

  it('AiSettingsTab silently degrades when usage load fails', async () => {
    mocks.getAiUsageStats.mockRejectedValue(new Error('network down'));
    const wrapper = mount(AiSettingsTab, { global: { stubs: { Teleport: true } } });
    await flushPromises();
    expect(wrapper.get('[data-testid="ai-usage-today"]').text()).toContain('0');
    expect(wrapper.find('[data-testid="ai-settings-error"]').exists()).toBe(false);
  });

  it('DataSettingsTab renders import field diff and empty state', async () => {
    mocks.previewImport.mockResolvedValueOnce({
      data: {
        summary: { modules: 1, stages: 0, tasks: 1, risks: 0, agendas: 0, links: 0, requirements: 0 },
        diff_preview: [{
          entity: 'task', action: 'update', id: 7, title: '联调任务',
          changes: [{ field: 'detail', before: '旧内容', after: '新内容' }, { field: 'note', before: '', after: '补充' }],
        }],
      },
      revision: 1,
    });
    const wrapper = mount(DataSettingsTab, { global: { stubs: { Teleport: true } } });
    await flushPromises();

    const file = new File([JSON.stringify({ modules: [], tasks: [{ title: '联调任务' }] })], 'in.json', { type: 'application/json' });
    const input = wrapper.get('[data-testid="import-file"]').element as HTMLInputElement;
    Object.defineProperty(input, 'files', { value: [file], configurable: true });
    await wrapper.get('[data-testid="import-file"]').trigger('change');
    await new Promise((resolve) => setTimeout(resolve, 30));
    await wrapper.get('[data-testid="import-preview-btn"]').trigger('click');
    await flushPromises();

    const panel = wrapper.get('[data-testid="import-diff-panel"]');
    expect(panel.text()).toContain('更新');
    expect(panel.text()).toContain('联调任务');
    expect(panel.text()).toContain('detail：旧内容 → 新内容');
    expect(panel.text()).toContain('note：— → 补充');
    expect(wrapper.find('[data-testid="import-diff-empty"]').exists()).toBe(false);

    mocks.previewImport.mockResolvedValueOnce({
      data: {
        summary: { modules: 0, stages: 0, tasks: 0, risks: 0, agendas: 0, links: 0, requirements: 0 },
        diff_preview: [],
      },
      revision: 1,
    });
    await wrapper.get('[data-testid="import-preview-btn"]').trigger('click');
    await flushPromises();
    expect(wrapper.get('[data-testid="import-diff-empty"]').text()).toContain('0');
    expect(wrapper.find('[data-testid="import-diff-panel"]').exists()).toBe(false);
  });

  it('SystemSettingsTab loads, toggles autostart without revision and keeps state on failure', async () => {
    const wrapper = mount(SystemSettingsTab);
    await flushPromises();

    const sw = wrapper.get('[data-testid="autostart-switch"]');
    expect(sw.attributes('aria-checked')).toBe('false');
    expect(wrapper.text()).toContain('开机自启动');

    await sw.trigger('click');
    await flushPromises();
    expect(mocks.putAutostartSettings).toHaveBeenCalledWith(true);
    expect(wrapper.get('[data-testid="autostart-switch"]').attributes('aria-checked')).toBe('true');

    mocks.putAutostartSettings.mockRejectedValueOnce(new Error('启用失败：systemd 不可用'));
    await wrapper.get('[data-testid="autostart-switch"]').trigger('click');
    await flushPromises();
    expect(wrapper.get('[data-testid="system-settings-error"]').text()).toContain('systemd 不可用');
    expect(wrapper.get('[data-testid="autostart-switch"]').attributes('aria-checked')).toBe('true');
  });

  it('SystemSettingsTab handles load failure retry and unsupported platform', async () => {
    mocks.getAutostartSettings.mockRejectedValueOnce(new Error('读取失败'));
    const wrapper = mount(SystemSettingsTab);
    await flushPromises();
    expect(wrapper.get('[data-testid="system-settings-error"]').text()).toContain('读取失败');

    await wrapper.get('[data-testid="system-settings-retry"]').trigger('click');
    await flushPromises();
    expect(wrapper.find('[data-testid="system-settings-error"]').exists()).toBe(false);
    expect(wrapper.get('[data-testid="autostart-switch"]').attributes('aria-checked')).toBe('false');

    mocks.getAutostartSettings.mockResolvedValueOnce({
      data: { enabled: false, supported: false, platform: 'darwin', method: 'unsupported' },
    });
    await wrapper.get('[data-testid="system-settings-refresh"]').trigger('click');
    await flushPromises();
    expect((wrapper.get('[data-testid="autostart-switch"]').element as HTMLButtonElement).disabled).toBe(true);
  });
});
