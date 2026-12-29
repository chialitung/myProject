import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import LibraryPanel from '../LibraryPanel.vue';
import {
  deleteMaterial,
  deleteVersion,
  getMaterial,
  listCategories,
  listMaterials,
  revealVersion,
  searchLibraryFuzzy,
  updateMaterial,
  updateVersion,
  type FuzzySearchItem,
  type MaterialDetail,
  type MaterialSummary,
} from '../../../api/library';

vi.mock('../../../api/library', () => ({
  listMaterials: vi.fn(),
  getMaterial: vi.fn(),
  listCategories: vi.fn(),
  createMaterial: vi.fn(),
  updateMaterial: vi.fn(),
  deleteMaterial: vi.fn(),
  addMaterialVersion: vi.fn(),
  scanMaterialFolder: vi.fn(),
  updateVersion: vi.fn(),
  deleteVersion: vi.fn(),
  revealVersion: vi.fn(),
  searchLibraryFuzzy: vi.fn(),
  createCategory: vi.fn(),
  updateCategory: vi.fn(),
  deleteCategory: vi.fn(),
  addMaterialLink: vi.fn(),
  deleteMaterialLink: vi.fn(),
  addMaterialRelation: vi.fn(),
  deleteMaterialRelation: vi.fn(),
  browseLibrary: vi.fn(),
  listRoots: vi.fn(),
}));

function brief(id: number, label: string, seq: number, isFinal: boolean) {
  return {
    id,
    version_label: label,
    version_seq: seq,
    version_date: '2026-12-01',
    is_final: isFinal,
    file_path: `/docs/${label}.pdf`,
    byte_size: 2048,
    mtime: 0,
  };
}

const row1: MaterialSummary = {
  id: 1,
  title: '确认单规范',
  category_id: 10,
  category_name: '技术规范',
  kind: 'deliverable',
  note: '',
  qa_enabled: true,
  version_policy: 'all',
  created_at: '2026-12-01',
  updated_at: '2026-12-02',
  version_count: 2,
  final_version: brief(11, 'V2.0', 2, true),
  latest_version: brief(12, 'V3.0-draft', 3, false),
  tags: ['规范'],
};

const row2: MaterialSummary = {
  ...row1,
  id: 2,
  title: '空资料',
  qa_enabled: false,
  version_count: 0,
  final_version: null,
  latest_version: null,
};

const detail1: MaterialDetail = {
  ...row1,
  versions: [
    { ...brief(11, 'V2.0', 2, true), material_id: 1, sha256: 'a', note: '', tags: ['规范'], created_at: '', updated_at: '', index_status: 'indexed', index_error: null, chunk_count: 15 },
    { ...brief(12, 'V3.0-draft', 3, false), material_id: 1, sha256: 'b', note: '', tags: [], created_at: '', updated_at: '', index_status: 'scanned', index_error: null, chunk_count: 0 },
  ],
  biz_links: [],
  relations_out: [],
  relations_in: [],
};

function fuzzyItem(overrides: Partial<FuzzySearchItem> = {}): FuzzySearchItem {
  return {
    key: 'file_version:12',
    source: 'file',
    source_label: '资料原文',
    material_id: 1,
    version_id: 12,
    title: '确认单规范',
    version_label: 'V3.0-draft',
    is_final: false,
    is_latest: true,
    locator: '第 1 页',
    heading_path: '',
    snippet: '确认单规范片段',
    text: '确认单规范完整片段',
    file_path: '/docs/V3.0-draft.pdf',
    ref: 'file_version:12',
    module_name: null,
    status: '',
    hit_count: 1,
    match_kind: 'content',
    ...overrides,
  };
}

function fuzzyResponse(items: FuzzySearchItem[], query = '') {
  return {
    data: {
      query,
      source: 'all' as const,
      total: items.length,
      took_ms: 8,
      mode_used: 'hybrid',
      degradation_reason: null,
      items,
      keywords: ['确认单', '签署规范'],
      filter_applied: true,
      more_items: [],
      filter_note: '',
    },
    revision: 1,
  } as never;
}

const wrappers: VueWrapper[] = [];
const originalMatchMedia = window.matchMedia;
let mqlListeners: Array<(event: MediaQueryListEvent) => void> = [];

function mockViewport(wide: boolean) {
  mqlListeners = [];
  window.matchMedia = vi.fn((query: string) => ({
    matches: query === '(min-width: 1200px)' ? wide : false,
    media: query,
    onchange: null,
    addListener() {},
    removeListener() {},
    addEventListener(_type: string, cb: (event: MediaQueryListEvent) => void) {
      if (query === '(min-width: 1200px)') mqlListeners.push(cb);
    },
    removeEventListener(_type: string, cb: (event: MediaQueryListEvent) => void) {
      mqlListeners = mqlListeners.filter((fn) => fn !== cb);
    },
    dispatchEvent: () => false,
  })) as unknown as typeof window.matchMedia;
}

async function mountPanel(props: { initialSearch?: string } = {}) {
  const wrapper = mount(LibraryPanel, {
    props,
    attachTo: document.body,
    global: {
      plugins: [createPinia()],
      stubs: {
        FileBrowser: { template: '<div class="fb-stub" />' },
      },
    },
  });
  wrappers.push(wrapper);
  await flushPromises();
  return wrapper;
}

async function openVersionMore(id: number) {
  const root = document.querySelector(`[data-testid="lib-version-more-${id}"]`) as HTMLElement | null;
  expect(root, `version more root ${id}`).toBeTruthy();
  (root!.querySelector('button') as HTMLButtonElement).click();
  await flushPromises();
}

async function chooseMenuItem(label: string) {
  await flushPromises();
  const items = Array.from(document.querySelectorAll<HTMLButtonElement>('.ui-menu-item'));
  const target = items.find((el) => el.textContent?.trim() === label);
  expect(target, `menu item ${label}`).toBeTruthy();
  target!.click();
  await flushPromises();
}

beforeEach(() => {
  setActivePinia(createPinia());
  mockViewport(true);
  vi.clearAllMocks();
  vi.mocked(listMaterials).mockImplementation(async () => {
    return { data: { items: [row1, row2], total: 2 }, revision: 1 } as never;
  });
  vi.mocked(listCategories).mockResolvedValue({
    data: { items: [{ id: 10, parent_id: null, name: '技术规范', sort_order: 1, material_count: 1 }] },
    revision: 1,
  } as never);
  vi.mocked(getMaterial).mockResolvedValue({ data: detail1, revision: 1 } as never);
  vi.mocked(updateMaterial).mockImplementation(async (_id, body) => ({
    data: { ...detail1, ...body },
    revision: 2,
  }) as never);
  vi.mocked(updateVersion).mockResolvedValue({
    data: { ...detail1, versions: detail1.versions.map((v) => (v.id === 12 ? { ...v, is_final: true } : v)) },
    revision: 3,
  } as never);
  vi.mocked(deleteVersion).mockResolvedValue({ data: detail1, revision: 4 } as never);
  vi.mocked(revealVersion).mockResolvedValue({ data: { ok: true, action: 'reveal', path: '/docs' }, revision: 1 } as never);
  vi.mocked(deleteMaterial).mockResolvedValue({ data: { id: 1, deleted: true }, revision: 2 } as never);
  vi.mocked(searchLibraryFuzzy).mockImplementation(async (params) => fuzzyResponse([fuzzyItem()], params.q));
});

afterEach(() => {
  vi.useRealTimers();
  for (const w of wrappers.splice(0)) w.unmount();
  window.matchMedia = originalMatchMedia;
});

describe('LibraryPanel', () => {
  it('renders compact list rows with inline version summary and clean surfaces', async () => {
    const wrapper = await mountPanel();
    const list = wrapper.get('[data-testid="lib-list"]');
    expect(list.element.tagName).toBe('UL');
    const rows = wrapper.findAll('[data-testid="lib-row"]');
    expect(rows).toHaveLength(2);
    expect(rows[0].get('.lib-title-btn').text()).toBe('确认单规范');
    expect(rows[0].get('.lib-title-btn').element.tagName).toBe('BUTTON');
    expect(rows[0].find('.lib-kind-badge').exists()).toBe(true);
    expect(rows[0].get('[data-testid="lib-ver-summary-1"]').text()).toContain('最新 V3.0-draft');
    expect(rows[0].get('[data-testid="lib-ver-summary-1"]').text()).toContain('最终版 V2.0');
    expect(rows[0].get('.lib-final-badge span').attributes('data-version')).toBe('V2.0');
    expect(rows[0].find('.lib-row-vers').exists()).toBe(false);
    expect(wrapper.find('input[type="checkbox"]').exists()).toBe(false);
    expect(wrapper.find('select').exists()).toBe(false);
    expect(wrapper.find('[data-testid^="lib-qa-switch-"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="lib-qa-count"]').exists()).toBe(false);
    expect(wrapper.find('#lib-search-input').exists()).toBe(false);
    expect(wrapper.text()).not.toContain('纳入问答');
    expect(wrapper.findAll('input[type="search"]')).toHaveLength(1);
    expect(vi.mocked(listMaterials).mock.calls.every(([p]) => !p?.qa_enabled)).toBe(true);
    expect(rows[0].find('[data-testid="lib-row-reveal-1"]').exists()).toBe(true);
    expect(wrapper.get('[data-testid="lib-fuzzy-input"]').element.tagName).toBe('DIV');
    const fuzzyInput = wrapper.get('input#lib-fuzzy-input');
    expect(fuzzyInput.attributes('type')).toBe('search');
    expect(fuzzyInput.attributes('placeholder')).toBe('搜索原文、文件名称或项目记录');
    expect(wrapper.get('[data-testid="lib-fuzzy-bar"]').text()).toContain('原文与出处搜索');
    expect(wrapper.findAll('.lib-fuzzy-chip')).toHaveLength(7);
    expect(wrapper.get('[data-testid="lib-fuzzy-source-all"]').attributes('aria-pressed')).toBe('true');
  });

  it('lays out desktop filter, list and detail as three sibling columns and removes detail from inline column', async () => {
    const wrapper = await mountPanel();
    const grid = wrapper.get('.lib-grid');
    expect(grid.classes()).toContain('is-wide');
    const cols = Array.from(grid.element.children);
    expect(cols[0].classList.contains('lib-sidebar')).toBe(true);
    expect(cols[1].classList.contains('lib-list-pane')).toBe(true);
    expect(cols[2].classList.contains('lib-detail-pane')).toBe(true);

    await wrapper.get('[data-testid="lib-open-1"]').trigger('click');
    await flushPromises();
    expect(wrapper.get('.lib-detail-pane').find('[data-testid="lib-detail"]').exists()).toBe(true);
    expect(document.querySelectorAll('[data-testid="lib-detail"]').length).toBe(1);
    expect(document.querySelectorAll('input#lib-edit-title').length).toBe(1);
    expect(document.querySelector('.ui-drawer-panel')).toBeNull();
  });

  it('changes version_policy with one PUT per selection and no QA controls', async () => {
    const wrapper = await mountPanel();
    await wrapper.get('[data-testid="lib-open-1"]').trigger('click');
    await flushPromises();
    expect(wrapper.find('[data-testid="lib-detail-qa-switch"]').exists()).toBe(false);
    expect(wrapper.get('[data-testid="lib-detail"]').text()).not.toContain('纳入问答');

    await wrapper.get('#lib-detail-policy').trigger('click');
    await flushPromises();
    const options = Array.from(document.querySelectorAll<HTMLElement>('.ui-select-option'));
    const finalOpt = options.find((el) => el.textContent?.trim() === '仅最终版');
    expect(finalOpt).toBeTruthy();
    finalOpt!.click();
    await flushPromises();
    expect(updateMaterial).toHaveBeenCalledTimes(1);
    expect(updateMaterial).toHaveBeenCalledWith(1, { version_policy: 'final' });
  });

  it('opens folder reveal from detail inline buttons and from list row', async () => {
    const wrapper = await mountPanel();
    await wrapper.get('[data-testid="lib-open-1"]').trigger('click');
    await flushPromises();
    expect(wrapper.get('[data-testid="lib-detail"]').text()).toContain('V3.0-draft');
    expect(wrapper.get('[data-testid="lib-versions"]').text()).toContain('扫描件未向量化');
    expect(wrapper.find('[data-testid^="lib-version-tags-"]').exists()).toBe(false);

    await wrapper.get('[data-testid="lib-version-reveal-11"]').trigger('click');
    await flushPromises();
    expect(revealVersion).toHaveBeenCalledWith(11, 'reveal');

    await wrapper.get('[data-testid="lib-version-open-12"]').trigger('click');
    await flushPromises();
    expect(revealVersion).toHaveBeenCalledWith(12, 'open');

    await wrapper.get('[data-testid="lib-row-reveal-1"]').trigger('click');
    await flushPromises();
    expect(revealVersion).toHaveBeenCalledWith(12, 'reveal');
  });

  it('runs set final, edit version and delete version from the version More dropdown menu', async () => {
    const wrapper = await mountPanel();
    await wrapper.get('[data-testid="lib-open-1"]').trigger('click');
    await flushPromises();

    await openVersionMore(12);
    await chooseMenuItem('设为最终版');
    expect(updateVersion).toHaveBeenCalledWith(12, { is_final: true });

    await openVersionMore(11);
    await chooseMenuItem('编辑');
    const labelInput = document.getElementById('lib-ev-label') as HTMLInputElement | null;
    expect(labelInput?.value).toBe('V2.0');
    const tagsInput = document.getElementById('lib-ev-tags') as HTMLInputElement | null;
    expect(tagsInput?.value).toBe('规范');
    const cancelBtn = Array.from(document.querySelectorAll<HTMLButtonElement>('.ui-dialog-footer button')).find((b) => b.textContent?.trim() === '取消');
    cancelBtn?.click();
    await flushPromises();

    await openVersionMore(11);
    await chooseMenuItem('删除');
    const confirmDelete = document.querySelector('[data-testid="lib-confirm-delete-version"]') as HTMLButtonElement | null;
    expect(confirmDelete).toBeTruthy();
    confirmDelete!.click();
    await flushPromises();
    expect(deleteVersion).toHaveBeenCalledWith(11);
  });

  it('shows non-deleting-file warning in delete material alert and deletes on confirm', async () => {
    const wrapper = await mountPanel();
    await wrapper.get('[data-testid="lib-open-1"]').trigger('click');
    await flushPromises();
    await wrapper.get('[data-testid="lib-delete-material"]').trigger('click');
    await flushPromises();

    const alerts = Array.from(document.querySelectorAll('[role="alertdialog"]'));
    expect(alerts.length).toBe(1);
    expect(alerts[0].textContent).toContain('不删除磁盘原文件');
    (document.querySelector('[data-testid="lib-confirm-delete-material"]') as HTMLButtonElement).click();
    await flushPromises();
    expect(deleteMaterial).toHaveBeenCalledWith(1);
  });

  it('uses collapsible filter and detail UiDrawer on narrow screens with a single detail form', async () => {
    mockViewport(false);
    const wrapper = await mountPanel();
    expect(wrapper.find('.lib-grid').classes()).not.toContain('is-wide');
    expect(wrapper.find('.lib-sidebar').exists()).toBe(false);
    expect(wrapper.find('[data-testid="lib-filter-inline"]').exists()).toBe(false);

    const filterBtn = wrapper.get('[data-testid="lib-filter-toggle"]');
    expect(filterBtn.attributes('aria-expanded')).toBe('false');
    await filterBtn.trigger('click');
    expect(wrapper.get('[data-testid="lib-filter-toggle"]').attributes('aria-expanded')).toBe('true');
    expect(wrapper.find('[data-testid="lib-filter-inline"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="lib-filter-inline"] .ui-field').exists()).toBe(true);

    await wrapper.get('input#lib-tag-input').setValue('规范');
    await wrapper.vm.$nextTick();
    expect(wrapper.get('[data-testid="lib-filter-toggle"]').text()).toBe('筛选(1)');

    await wrapper.get('[data-testid="lib-open-1"]').trigger('click');
    await flushPromises();
    const drawer = document.querySelector('.ui-drawer-panel') as HTMLElement | null;
    expect(drawer).toBeTruthy();
    expect(drawer!.textContent).toContain('确认单规范');
    expect(document.querySelectorAll('[data-testid="lib-detail"]').length).toBe(1);
    expect(document.querySelectorAll('input#lib-edit-title').length).toBe(1);
    expect(wrapper.find('[data-testid="lib-detail-inline"]').exists()).toBe(false);

    (document.querySelector('.ui-drawer-close') as HTMLButtonElement).click();
    await flushPromises();
    expect(document.querySelector('.ui-drawer-panel')).toBeNull();

    await wrapper.get('[data-testid="lib-open-1"]').trigger('click');
    await flushPromises();
    expect(document.querySelector('.ui-drawer-panel')).toBeTruthy();
    expect(document.querySelectorAll('input#lib-edit-title').length).toBe(1);

    await openVersionMore(11);
    await chooseMenuItem('编辑');
    expect(document.getElementById('lib-ev-label')).toBeTruthy();
    expect(document.querySelector('.ui-drawer-panel')).toBeNull();
  });

  it('switches between inline detail and drawer when viewport crosses 1200px', async () => {
    const wrapper = await mountPanel();
    await wrapper.get('[data-testid="lib-open-1"]').trigger('click');
    await flushPromises();
    expect(wrapper.find('[data-testid="lib-detail-inline"]').exists()).toBe(true);

    for (const cb of mqlListeners) cb({ matches: false } as MediaQueryListEvent);
    await flushPromises();
    expect(wrapper.find('[data-testid="lib-detail-inline"]').exists()).toBe(false);

    for (const cb of mqlListeners) cb({ matches: true } as MediaQueryListEvent);
    await flushPromises();
    expect(wrapper.find('.lib-sidebar').exists()).toBe(true);
    expect(wrapper.find('[data-testid="lib-detail-inline"]').exists()).toBe(true);
    expect(document.querySelector('.ui-drawer-panel')).toBeNull();
  });

  it('debounces fuzzy search 300ms, filters by source immediately and clears back to browse', async () => {
    const wrapper = await mountPanel();
    expect(wrapper.find('.lib-grid').exists()).toBe(true);
    vi.useFakeTimers();
    const input = wrapper.get('input#lib-fuzzy-input');
    await input.setValue(' 确认单 ');
    await input.setValue('确认单');
    await wrapper.vm.$nextTick();
    expect(searchLibraryFuzzy).not.toHaveBeenCalled();
    expect(wrapper.find('.lib-grid').exists()).toBe(false);

    await vi.advanceTimersByTimeAsync(299);
    expect(searchLibraryFuzzy).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    await flushPromises();
    expect(searchLibraryFuzzy).toHaveBeenCalledTimes(1);
    expect(searchLibraryFuzzy).toHaveBeenLastCalledWith(
      { q: '确认单', source: 'all', limit: 60 },
      expect.any(AbortSignal),
    );
    expect(wrapper.get('[data-testid="lib-fuzzy-results"]').text()).toContain('找到 1 条相关结果');
    expect(wrapper.get('[data-testid="lib-fuzzy-keywords"]').text()).toContain('语义关键词');
    expect(wrapper.get('[data-testid="lib-fuzzy-keywords"]').text()).toContain('签署规范');
    expect(wrapper.find('[data-testid="lib-list"]').exists()).toBe(false);

    await wrapper.get('[data-testid="lib-fuzzy-source-risk"]').trigger('click');
    await flushPromises();
    expect(wrapper.get('[data-testid="lib-fuzzy-source-risk"]').attributes('aria-pressed')).toBe('true');
    expect(searchLibraryFuzzy).toHaveBeenLastCalledWith(
      { q: '确认单', source: 'risk', limit: 60 },
      expect.any(AbortSignal),
    );

    await wrapper.get('[data-testid="lib-fuzzy-clear"]').trigger('click');
    await flushPromises();
    expect(wrapper.get('input#lib-fuzzy-input').element).toHaveProperty('value', '');
    expect(wrapper.find('.lib-grid').exists()).toBe(true);
    expect(wrapper.find('[data-testid="lib-fuzzy-results"]').exists()).toBe(false);

    await input.setValue('进展');
    await vi.advanceTimersByTimeAsync(500);
    await flushPromises();
    expect(searchLibraryFuzzy).toHaveBeenCalledTimes(3);
    await input.setValue('   ');
    await flushPromises();
    expect(wrapper.find('.lib-grid').exists()).toBe(true);
    await vi.advanceTimersByTimeAsync(500);
    expect(searchLibraryFuzzy).toHaveBeenCalledTimes(3);
  });

  it('searches immediately on submit and Enter, cancelling pending debounce', async () => {
    const wrapper = await mountPanel();
    vi.useFakeTimers();
    const input = wrapper.get('input#lib-fuzzy-input');
    await input.setValue('规范');
    await wrapper.get('[data-testid="lib-fuzzy-submit"]').trigger('click');
    await flushPromises();
    expect(searchLibraryFuzzy).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(500);
    expect(searchLibraryFuzzy).toHaveBeenCalledTimes(1);

    await input.setValue('需求变更');
    await input.trigger('keyup', { key: 'Enter' });
    await flushPromises();
    expect(searchLibraryFuzzy).toHaveBeenCalledTimes(2);
    expect(searchLibraryFuzzy).toHaveBeenLastCalledWith(
      { q: '需求变更', source: 'all', limit: 60 },
      expect.any(AbortSignal),
    );
    await vi.advanceTimersByTimeAsync(500);
    expect(searchLibraryFuzzy).toHaveBeenCalledTimes(2);
  });

  it('ignores stale out-of-order fuzzy responses', async () => {
    const wrapper = await mountPanel();
    let resolveFirst!: (value: unknown) => void;
    vi.mocked(searchLibraryFuzzy)
      .mockImplementationOnce(() => new Promise((resolve) => { resolveFirst = resolve; }) as never)
      .mockImplementationOnce(async () => fuzzyResponse([fuzzyItem({ key: 'task:9', source: 'task', source_label: '工作项', title: '新结果', version_id: null })], '新'));

    vi.useFakeTimers();
    const input = wrapper.get('input#lib-fuzzy-input');
    await input.setValue('旧');
    await vi.advanceTimersByTimeAsync(300);
    await input.setValue('新');
    await vi.advanceTimersByTimeAsync(300);
    await flushPromises();
    expect(wrapper.get('[data-testid="lib-fuzzy-results"]').text()).toContain('新结果');
    resolveFirst(fuzzyResponse([fuzzyItem({ title: '旧结果' })], '旧'));
    await flushPromises();
    expect(wrapper.get('[data-testid="lib-fuzzy-results"]').text()).toContain('新结果');
    expect(wrapper.get('[data-testid="lib-fuzzy-results"]').text()).not.toContain('旧结果');
  });

  it('reveals file location and returns to browse with material detail on 查看资料', async () => {
    const wrapper = await mountPanel({ initialSearch: '确认单' });
    expect(wrapper.find('.lib-grid').exists()).toBe(false);
    await flushPromises();
    expect(searchLibraryFuzzy).toHaveBeenCalledWith(
      { q: '确认单', source: 'all', limit: 60 },
      expect.any(AbortSignal),
    );

    await wrapper.get('[data-testid="lib-fuzzy-reveal-12"]').trigger('click');
    await flushPromises();
    expect(revealVersion).toHaveBeenCalledWith(12, 'reveal');
    expect(wrapper.get('[data-testid="lib-fuzzy-status"]').text()).toContain('已打开所在文件夹');

    await wrapper.get('[data-testid="lib-fuzzy-goto-1"]').trigger('click');
    await flushPromises();
    expect(wrapper.find('.lib-grid').exists()).toBe(true);
    expect(wrapper.find('[data-testid="lib-fuzzy-results"]').exists()).toBe(false);
    expect(getMaterial).toHaveBeenCalledWith(1);
    expect(wrapper.get('[data-testid="lib-detail-inline"]').text()).toContain('确认单规范');
  });

  it('keeps clear button clickable during loading, aborts request and ignores late response', async () => {
    let capturedSignal: AbortSignal | undefined;
    let resolveLate!: (value: unknown) => void;
    vi.mocked(searchLibraryFuzzy).mockImplementationOnce((_params, signal) => {
      capturedSignal = signal;
      return new Promise((resolve) => { resolveLate = resolve; }) as never;
    });
    const wrapper = await mountPanel();
    vi.useFakeTimers();
    await wrapper.get('input#lib-fuzzy-input').setValue('慢查询');
    await vi.advanceTimersByTimeAsync(300);
    await flushPromises();

    expect(searchLibraryFuzzy).toHaveBeenCalledTimes(1);
    expect(wrapper.get('[data-testid="lib-fuzzy-loading"]').text()).toContain('正在做语义检索与筛选…');
    const clearBtn = wrapper.get('[data-testid="lib-fuzzy-clear"]');
    expect(clearBtn.attributes('disabled')).toBeUndefined();
    await clearBtn.trigger('click');
    await flushPromises();

    expect(capturedSignal?.aborted).toBe(true);
    expect(wrapper.find('.lib-grid').exists()).toBe(true);
    expect(wrapper.find('[data-testid="lib-fuzzy-results"]').exists()).toBe(false);

    resolveLate(fuzzyResponse([fuzzyItem({ title: '迟到结果' })], '慢查询'));
    await flushPromises();
    expect(wrapper.find('[data-testid="lib-fuzzy-results"]').exists()).toBe(false);
    expect(wrapper.text()).not.toContain('迟到结果');
  });

  it('opens drawer detail on narrow viewport from fuzzy result 查看资料', async () => {
    mockViewport(false);
    const wrapper = await mountPanel({ initialSearch: '确认单' });
    await flushPromises();
    await wrapper.get('[data-testid="lib-fuzzy-goto-1"]').trigger('click');
    await flushPromises();
    expect(wrapper.find('.lib-grid').exists()).toBe(true);
    expect(getMaterial).toHaveBeenCalledWith(1);
    expect(document.querySelector('.ui-drawer-panel')?.textContent).toContain('确认单规范');
  });
});
