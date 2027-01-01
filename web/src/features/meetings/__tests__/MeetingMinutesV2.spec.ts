import { flushPromises, mount } from '@vue/test-utils';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import MeetingMinutesV2 from '../MeetingMinutesV2.vue';
import { fromEditBuffer, splitPending, toEditBuffer, type DraftV2, type StatusV2 } from '../minutesV2';
import type { Meeting } from '../recorder';

function govDraft(id = 'd1', template: 'official' | 'quick_card' = 'quick_card', revision = 1): DraftV2 {
  return {
    id, revision, template, scenario: 'general', template_label: template === 'quick_card' ? '结构化速览卡' : '通用公文纪要',
    scenario_label: '通用会议', tier: 'normal', model: 'qwen3.5:4b', generated: '2027-01-01T01:00:00Z', updated: '2027-01-01T01:00:00Z',
    stale: false, reviewed: false,
    content: {
      topic: '周例会', time: '2027年1月1日 09:00', place: '【待核：地点】', host: '张三', attendees: ['张三'],
      topics: [{ title: '进度汇报', content: ['本周已完成开发'], refs: [1] }],
      resolutions: [{ text: '会议决定下周上线', refs: [1] }],
      todos: [{ desc: '提交上线清单', responsible: '张三', deadline: '2027-01-08', remark: '', refs: [1] }],
    },
    footer: { recorder: '', org: '', date: '' },
    quality: { verdict: 'REVIEW', issues: [], warnings: ['存在待核占位 1 处'], placeholder_count: 1, placeholders: ['【待核：地点】'] },
  };
}

function baseStatus(drafts: DraftV2[] = []): StatusV2 {
  return {
    tiers: [
      { key: 'normal', label: '普通总结', model: 'qwen3.5:4b', target: '127.0.0.1', external: false, available: true, hint: '本机' },
      { key: 'advanced', label: '高级总结', model: 'deepseek-flash', target: 'api.deepseek.com', external: true, available: true, hint: '外发' },
    ],
    templates: [
      { key: 'official', label: '通用公文纪要' }, { key: 'quick_card', label: '结构化速览卡' }, { key: 'behavior', label: '会议行为洞察报告' },
    ],
    scenarios: [
      { key: 'general', label: '通用会议' }, { key: 'assessment', label: '集团考核汇报会' }, { key: 'shareholder', label: '股东会' },
      { key: 'supervision', label: '监理例会' }, { key: 'acceptance', label: '竣工验收协调会' },
    ],
    dimensions: ['发言比', '打断', '冲突规避', '填充词', '提问比', '倾听信号', '主持控制'],
    preset: {
      template: 'official', scenario: 'supervision', reason: '会议名称含「监理例会」特征，已预选场景',
      defaults: {
        topic: '监理例会', time: '2027年1月1日 09:00', place: '', host: '', attendees: '张三',
        footer: { recorder: '', org: '', date: '' }, meeting_date: '2027-01-01', import_time_note: '',
        target_speaker: 1, speaker_labels: { '1': '张三', '2': '李四' }, min_turn: 10, filler_scope: 'both',
      },
    },
    speaker_options: [{ value: 1, label: '张三' }, { value: 2, label: '李四' }],
    drafts, active_id: drafts[0]?.id || null,
    job: { state: 'idle' },
  };
}

function meeting(): Meeting {
  return {
    id: 'm-v2-1', title: '监理例会', length: 100000, created: 0, finished: true, marks: [],
    turns: [
      { start: 0, end: 48000, speaker: 1, text: '本周已完成开发。', final: true },
      { start: 48000, end: 96000, speaker: 2, text: '下周三前上线。', final: true },
    ],
  } as Meeting;
}

function findBtn(text: string, root: ParentNode = document.body): HTMLButtonElement | undefined {
  return Array.from(root.querySelectorAll('button')).find(b => b.textContent?.trim() === text) as HTMLButtonElement | undefined;
}

describe('minutesV2 pure helpers', () => {
  it('round-trips edit buffer without losing refs or multi-line content', () => {
    const draft = govDraft();
    const buf = toEditBuffer(draft.content!);
    buf.topics[0].contentText = '第一段\n第二段';
    const out = fromEditBuffer(buf);
    expect(out.topics[0].content).toEqual(['第一段', '第二段']);
    expect(out.topics[0].refs).toEqual([1]);
    expect(splitPending('a【待核：地点】b')).toEqual([
      { text: 'a', pending: false }, { text: '【待核：地点】', pending: true }, { text: 'b', pending: false },
    ]);
  });
});

describe('MeetingMinutesV2 component', () => {
  let status: StatusV2;
  let posts: Array<{ url: string; body: Record<string, unknown> }>;

  beforeEach(() => {
    document.cookie = 'tm2_csrf=test-csrf';
    const t = document.createElement('div');
    t.id = 'meeting-analysis-tools';
    document.body.appendChild(t);
    posts = [];
    status = baseStatus();
  });

  afterEach(() => {
    vi.restoreAllMocks();
    document.body.innerHTML = '';
  });

  function mockFetch(opts?: { onPost?: (url: string, body: Record<string, unknown>) => unknown }) {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = String(input);
      if ((init?.method || 'GET') === 'POST') {
        const body = JSON.parse(String(init?.body || '{}'));
        posts.push({ url, body });
        const custom = opts?.onPost?.(url, body);
        return { ok: true, json: async () => custom ?? { state: 'running', part: 1, total: 1 } } as Response;
      }
      return { ok: true, json: async () => JSON.parse(JSON.stringify(status)) } as Response;
    });
  }

  it('applies auto preset and posts generation with selected scenario', async () => {
    mockFetch();
    const wrapper = mount(MeetingMinutesV2, {
      props: { meeting: meeting(), section: 'minutes', locked: false, label: (n: number) => `说话人${n}` },
      attachTo: document.body,
    });
    await flushPromises();
    expect(wrapper.text()).toContain('会议名称含「监理例会」特征');
    const railBtn = document.querySelector('#meeting-analysis-tools button');
    expect(railBtn?.textContent?.trim()).toBe('会议纪要');
    await wrapper.get('[data-testid="mv2-generate-btn"]').trigger('click');
    await flushPromises();
    expect(posts.length).toBe(1);
    expect(posts[0].body).toMatchObject({
      template: 'official', scenario: 'supervision', tier: 'normal', allow_external: false,
    });
    expect((posts[0].body.overrides as Record<string, string>).topic).toBe('监理例会');
    wrapper.unmount();
  });

  it('requires explicit consent click for external tier', async () => {
    mockFetch();
    const wrapper = mount(MeetingMinutesV2, {
      props: { meeting: meeting(), section: 'minutes', locked: false, label: (n: number) => `说话人${n}` },
      attachTo: document.body,
    });
    await flushPromises();
    // Switch tier select via vm binding by finding UiSelect component with label 模型档位
    const selects = wrapper.findAllComponents({ name: 'UiSelect' });
    const tierSelect = selects.find(s => s.props('label') === '模型档位')!;
    await tierSelect.setValue('advanced');
    await wrapper.get('[data-testid="mv2-external-btn"]').trigger('click');
    await flushPromises();
    expect(posts.length).toBe(0); // no request before modal confirm
    const confirmBtn = document.querySelector<HTMLButtonElement>('[data-testid="mv2-confirm-external"]');
    expect(confirmBtn).toBeTruthy();
    confirmBtn!.click();
    await flushPromises();
    expect(posts[0].body.tier).toBe('advanced');
    expect(posts[0].body.allow_external).toBe(true);
    wrapper.unmount();
  });

  it('behavior template blocks generation until speaker mapping confirmed', async () => {
    mockFetch();
    const wrapper = mount(MeetingMinutesV2, {
      props: { meeting: meeting(), section: 'minutes', locked: false, label: (n: number) => `说话人${n}` },
      attachTo: document.body,
    });
    await flushPromises();
    const templateSelect = wrapper.findAllComponents({ name: 'UiSelect' }).find(s => s.props('label') === '纪要范本')!;
    await templateSelect.setValue('behavior');
    await flushPromises();
    const btn = wrapper.get('[data-testid="mv2-generate-btn"]');
    expect(btn.attributes('disabled')).toBeDefined();
    await wrapper.get('[data-testid="mv2-confirm-mapping"]').setValue(true);
    expect(wrapper.get('[data-testid="mv2-generate-btn"]').attributes('disabled')).toBeUndefined();
    await wrapper.get('[data-testid="mv2-generate-btn"]').trigger('click');
    await flushPromises();
    expect(posts[0].body.template).toBe('behavior');
    expect((posts[0].body.behavior as Record<string, unknown>).confirmed_mapping).toBe(true);
    wrapper.unmount();
  });

  it('derives official from quick card and renders gov preview', async () => {
    status = baseStatus([govDraft('qc1', 'quick_card', 2)]);
    const derived = govDraft('of1', 'official', 1);
    mockFetch({
      onPost: (url) => {
        if (url.endsWith('/derive')) {
          status.drafts = [derived, ...status.drafts];
          status.active_id = derived.id;
          return { draft: derived };
        }
        return { ok: true };
      },
    });
    const wrapper = mount(MeetingMinutesV2, {
      props: { meeting: meeting(), section: 'minutes', locked: false, label: (n: number) => `说话人${n}` },
      attachTo: document.body,
    });
    await flushPromises();
    expect(wrapper.get('[data-testid="mv2-quick-preview"]').text()).toContain('进度汇报');
    // Derive via button
    await wrapper.get('[data-testid="mv2-derive-btn"]').trigger('click');
    await flushPromises();
    const derivePosts = posts.filter(p => p.url.endsWith('/derive'));
    expect(derivePosts.length).toBe(1);
    expect(wrapper.get('[data-testid="mv2-official-preview"]').text()).toContain('一、会议议题');
    wrapper.unmount();
  });
});
