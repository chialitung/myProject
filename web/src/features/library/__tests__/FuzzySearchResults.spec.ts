import { afterEach, describe, expect, it } from 'vitest';
import { mount, type VueWrapper } from '@vue/test-utils';
import FuzzySearchResults from '../FuzzySearchResults.vue';
import type { FuzzySearchItem } from '../../../api/library';

const wrappers: VueWrapper[] = [];

afterEach(() => {
  for (const w of wrappers.splice(0)) w.unmount();
});

function item(overrides: Partial<FuzzySearchItem> = {}): FuzzySearchItem {
  return {
    key: 'file_version:12',
    source: 'file',
    source_label: '资料原文',
    material_id: 1,
    version_id: 12,
    title: '确认单规范',
    version_label: 'V3.0',
    is_final: true,
    is_latest: true,
    locator: '第 2 页',
    heading_path: '第一章 / 范围',
    snippet: '确认单签署规范原文',
    text: '确认单签署规范原文，更长正文确认单条款',
    file_path: '/very/long/path/to/确认单.pdf',
    ref: 'file_version:12',
    module_name: null,
    status: '',
    hit_count: 2,
    match_kind: 'content',
    ...overrides,
  };
}

describe('FuzzySearchResults', () => {
  it('renders summary, keywords, filter badge, origin, expand toggle and emits actions', async () => {
    const wrapper = mount(FuzzySearchResults, {
      props: {
        items: [
          item(),
          item({ key: 'task:13', source: 'task', source_label: '工作项', material_id: null, version_id: null, version_label: '', status: '进行中', ref: 'task:13', module_name: '交付模块', locator: '2026-12-20' }),
        ],
        loading: false,
        query: '确认单',
        modeUsed: 'hybrid',
        tookMs: 12.4,
        keywords: ['确认单', '签署', '交付规范'],
        filterApplied: true,
      },
    });
    wrappers.push(wrapper);
    const rootText = wrapper.get('[data-testid="lib-fuzzy-results"]').text();
    expect(rootText).toContain('找到 2 条相关结果');
    expect(rootText).toContain('12 ms');
    expect(rootText).toContain('混合检索');
    expect(wrapper.get('[data-testid="lib-fuzzy-filter-applied"]').text()).toContain('Ollama 已筛选');
    const keywords = wrapper.get('[data-testid="lib-fuzzy-keywords"]');
    expect(keywords.text()).toContain('语义关键词');
    expect(keywords.findAll('.fuzzy-kw-chip').map((c) => c.text())).toEqual(['确认单', '签署', '交付规范']);

    const cards = wrapper.findAll('[data-testid="lib-fuzzy-item"]');
    expect(cards).toHaveLength(2);
    expect(cards[0].attributes('data-source')).toBe('file');
    expect(cards[0].get('[data-testid="lib-fuzzy-origin"]').text()).toContain('第 2 页');
    expect(cards[0].findAll('mark').some((m) => m.text() === '确认单')).toBe(true);
    expect(cards[1].get('[data-testid="lib-fuzzy-origin"]').text()).toContain('task:13');
    expect(cards[1].text()).toContain('所属模块：交付模块');
    expect(cards[1].find('[data-testid^="lib-fuzzy-reveal-"]').exists()).toBe(false);

    await wrapper.get('[data-testid="lib-fuzzy-reveal-12"]').trigger('click');
    expect(wrapper.emitted('reveal')?.[0]).toEqual([12, 'reveal']);
    await wrapper.get('[data-testid="lib-fuzzy-open-12"]').trigger('click');
    expect(wrapper.emitted('reveal')?.[1]).toEqual([12, 'open']);
    await wrapper.get('[data-testid="lib-fuzzy-goto-1"]').trigger('click');
    expect(wrapper.emitted('open-material')?.[0]).toEqual([1]);

    await wrapper.get('[data-testid="lib-fuzzy-expand-file_version:12"]').trigger('click');
    expect(wrapper.get('[data-testid="lib-fuzzy-item"] [data-testid="lib-fuzzy-snippet"]').text()).toContain('更长正文');
  });

  it('shows degraded badge with filter note and toggles more_items default-collapsed', async () => {
    const wrapper = mount(FuzzySearchResults, {
      props: {
        items: [item()],
        loading: false,
        query: '确认单',
        modeUsed: 'keyword',
        keywords: ['确认单'],
        filterApplied: false,
        filterNote: 'Ollama 响应超时，已按相关度排序',
        moreItems: [item({ key: 'file_version:13', version_id: 13, title: '候选文件' })],
      },
    });
    wrappers.push(wrapper);
    expect(wrapper.get('[data-testid="lib-fuzzy-filter-degraded"]').text()).toContain('按相关度排序');
    expect(wrapper.get('[data-testid="lib-fuzzy-filter-note"]').text()).toContain('Ollama 响应超时');
    expect(wrapper.find('[data-testid="lib-fuzzy-filter-applied"]').exists()).toBe(false);

    const toggle = wrapper.get('[data-testid="lib-fuzzy-more-toggle"]');
    expect(toggle.text()).toContain('其他检索候选（1）');
    expect(toggle.attributes('aria-expanded')).toBe('false');
    expect(wrapper.findAll('[data-testid="lib-fuzzy-item"]')).toHaveLength(1);

    await toggle.trigger('click');
    expect(wrapper.get('[data-testid="lib-fuzzy-more-toggle"]').attributes('aria-expanded')).toBe('true');
    const cards = wrapper.findAll('[data-testid="lib-fuzzy-item"]');
    expect(cards).toHaveLength(2);
    expect(cards[1].text()).toContain('候选文件');
    await wrapper.get('[data-testid="lib-fuzzy-reveal-13"]').trigger('click');
    expect(wrapper.emitted('reveal')?.[0]).toEqual([13, 'reveal']);
  });

  it('defaults more_items expanded when items is empty and updates when response changes', async () => {
    const wrapper = mount(FuzzySearchResults, {
      props: {
        items: [],
        loading: false,
        query: '确认单',
        filterApplied: true,
        moreItems: [item({ key: 'task:7', source: 'task', version_id: null, title: '候选工作项' })],
      },
    });
    wrappers.push(wrapper);
    expect(wrapper.get('[data-testid="lib-fuzzy-more-toggle"]').attributes('aria-expanded')).toBe('true');
    expect(wrapper.get('[data-testid="lib-fuzzy-more-list"]').text()).toContain('候选工作项');
    expect(wrapper.find('.ui-empty').exists()).toBe(false);

    await wrapper.setProps({ moreItems: [], filterApplied: false });
    expect(wrapper.find('[data-testid="lib-fuzzy-more-toggle"]').exists()).toBe(false);
    expect(wrapper.text()).toContain('未找到匹配的原文或出处');
    await wrapper.get('.ui-empty button').trigger('click');
    expect(wrapper.emitted('clear-search')).toHaveLength(1);
  });

  it('renders XSS strings as plain text without injected elements', async () => {
    const payload = '<img src=x onerror=alert(1)><script>window.__xss=1</script>确认单';
    const wrapper = mount(FuzzySearchResults, {
      attachTo: document.body,
      props: {
        items: [item({ snippet: payload, text: payload })],
        loading: false,
        query: '确认单 img',
      },
    });
    wrappers.push(wrapper);
    const root = wrapper.get('[data-testid="lib-fuzzy-results"]').element as HTMLElement;
    expect(root.querySelector('img')).toBeNull();
    expect(root.querySelector('script')).toBeNull();
    expect(root.querySelectorAll('[onerror]').length).toBe(0);
    expect(wrapper.get('[data-testid="lib-fuzzy-snippet"]').text()).toContain('<img src=x onerror=alert(1)>');
    expect((window as unknown as Record<string, unknown>).__xss).toBeUndefined();
  });

  it('shows loading status and error retry without stale badges', async () => {
    const wrapper = mount(FuzzySearchResults, {
      props: { items: [], loading: true, query: 'abc', keywords: ['abc'], filterApplied: true },
    });
    wrappers.push(wrapper);
    expect(wrapper.get('[data-testid="lib-fuzzy-loading"]').text()).toContain('正在做语义检索与筛选…');
    expect(wrapper.find('[data-testid="lib-fuzzy-keywords"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="lib-fuzzy-filter-applied"]').exists()).toBe(false);
    await wrapper.setProps({ loading: false, error: '接口异常' });
    expect(wrapper.get('[role="alert"]').text()).toContain('接口异常');
    const retryBtn = wrapper.findAll('button').find((b) => b.text() === '重试')!;
    await retryBtn.trigger('click');
    expect(wrapper.emitted('retry')).toHaveLength(1);
  });
});
