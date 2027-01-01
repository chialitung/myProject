import { flushPromises, mount } from '@vue/test-utils';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import MeetingInsights from '../MeetingInsights.vue';
import type { SummaryTierOption } from '../MeetingAnalysisConfirm.vue';
import type { Meeting, Turn } from '../recorder';

const tiers: SummaryTierOption[] = [
  { key: 'normal', label: '普通总结', model: 'qwen3.5:4b', target: '127.0.0.1', external: false, available: true, hint: '本机运行' },
  { key: 'advanced', label: '高级总结', model: 'deepseek-flash', target: 'api.deepseek.com', external: true, available: true, hint: '外发计费' },
];

function makeMeeting(): Meeting {
  const turns = [{ start: 0, end: 2000, speaker: 1, text: '我周四前交报告。', final: true } as Turn];
  return { id: 'm-strain-1', title: '吃力信号会议', turns, length: 2000, finished: true, marks: [] } as unknown as Meeting;
}

function normalResult(generated = '2027-01-01T01:00:00Z') {
  return {
    items: [{ category: '行动项', speaker: 0, kind: '明确表达', text: '我周四前交报告。', reason: '', refs: [1] }],
    model: 'qwen3.5:4b', generated, rejected: 2, parts: 1, tier: 'normal',
  };
}

function advancedResult() {
  return {
    items: [{ category: '行动项', speaker: 0, kind: '明确表达', text: '说话人1周四前提交压测报告', reason: '', refs: [1] }],
    model: 'deepseek-flash', generated: '2027-01-01T01:05:00Z', rejected: 0, parts: 1, tier: 'advanced',
  };
}

function findButton(text: string, root: ParentNode = document.body): HTMLButtonElement | undefined {
  return Array.from(root.querySelectorAll('button')).find(b => b.textContent?.trim() === text) as HTMLButtonElement | undefined;
}

const sleep = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));

describe('MeetingInsights strain auto-suggestion', () => {
  let currentStatus: Record<string, unknown>;
  let postBodies: Array<Record<string, unknown>>;

  beforeEach(() => {
    window.sessionStorage.clear();
    document.cookie = 'tm2_csrf=test-csrf';
    const target = document.createElement('div');
    target.id = 'meeting-analysis-tools';
    document.body.appendChild(target);
    const t2 = document.createElement('div');
    t2.id = 'meeting-tier-tools';
    document.body.appendChild(t2);
    postBodies = [];
    currentStatus = {
      model: 'deepseek-flash', target: 'api.deepseek.com', external: true,
      state: 'idle', result: null, strain: { triggered: false, reasons: [] }, tiers,
    };
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (_input, init) => {
      const method = init?.method || 'GET';
      if (method === 'POST') {
        const body = JSON.parse(String(init?.body || '{}'));
        postBodies.push(body);
        currentStatus = { ...currentStatus, state: 'running', part: 1, total: 3, error: '' };
        return { ok: true, json: async () => ({ state: 'running', part: 1, total: 3 }) } as Response;
      }
      return { ok: true, json: async () => JSON.parse(JSON.stringify(currentStatus)) } as Response;
    });
  });

  afterEach(() => {
    vi.restoreAllMocks();
    document.body.innerHTML = '';
  });

  async function mountAndStartNormal(section = 'minutes') {
    const meeting = makeMeeting();
    const wrapper = mount(MeetingInsights, {
      props: { meeting, section, locked: false, label: (n: number) => `说话人${n}` },
      attachTo: document.body,
    });
    await flushPromises();
    document.querySelector<HTMLDivElement>('#meeting-analysis-tools button')?.click();
    await flushPromises();
    const confirm = findButton('确认生成');
    expect(confirm).toBeTruthy();
    confirm!.click();
    await flushPromises();
    expect(postBodies.length).toBe(1);
    expect(postBodies[0].tier).toBe('normal');
    return wrapper;
  }

  it('pops up on normal strain and runs advanced to completion with one consent click', async () => {
    const wrapper = await mountAndStartNormal('minutes');

    currentStatus = {
      ...currentStatus, state: 'idle', result: normalResult(),
      strain: { triggered: true, reasons: ['2 条结果未通过原文引用或说话人归属校验，已被剔除'] },
    };
    await sleep(1750);
    await flushPromises();

    const dialog = document.querySelector('[data-testid="meeting-strain-dialog"]');
    expect(dialog).toBeTruthy();
    const summaryText = dialog!.querySelector('[data-testid="meeting-strain-summary"]')?.textContent?.trim() || '';
    expect(summaryText).toBe('普通总结可能有偏差');
    expect(summaryText.length).toBeLessThanOrEqual(15);
    expect(dialog!.querySelectorAll('ul li').length).toBe(0);

    findButton('同意外发用高级总结')!.click();
    await flushPromises();
    expect(postBodies.length).toBe(2);
    expect(postBodies[1]).toEqual({
      allow_external: true, model: 'deepseek-flash', target: 'api.deepseek.com', tier: 'advanced',
    });
    expect(document.querySelector('[data-testid="meeting-strain-dialog"]')).toBeNull();

    currentStatus = {
      ...currentStatus, state: 'idle', result: advancedResult(),
      strain: { triggered: false, reasons: [] },
    };
    await sleep(1750);
    await flushPromises();

    expect(wrapper.text()).toContain('高级总结');
    expect(wrapper.text()).toContain('说话人1周四前提交压测报告');
    expect(document.querySelector('[data-testid="meeting-strain-dialog"]')).toBeNull();
    wrapper.unmount();
  }, 10000);

  it('dismiss button cancels without extra POST and does not re-open on poll', async () => {
    const wrapper = await mountAndStartNormal('minutes');
    currentStatus = {
      ...currentStatus, state: 'idle', result: normalResult(),
      strain: { triggered: true, reasons: ['2 条结果未通过原文引用或说话人归属校验，已被剔除'] },
    };
    await sleep(1750);
    await flushPromises();
    expect(document.querySelector('[data-testid="meeting-strain-dialog"]')).toBeTruthy();

    findButton('暂不升级')!.click();
    await flushPromises();
    expect(document.querySelector('[data-testid="meeting-strain-dialog"]')).toBeNull();
    expect(postBodies.length).toBe(1);

    await sleep(1750);
    await flushPromises();
    expect(document.querySelector('[data-testid="meeting-strain-dialog"]')).toBeNull();
    expect(document.querySelector('[data-testid="meeting-strain-notice"]')).toBeTruthy();
    wrapper.unmount();
  }, 10000);

  it('falls back to inline notice without modal when advanced tier is unavailable', async () => {
    const unavailableTiers = tiers.map(t => t.key === 'advanced' ? { ...t, available: false, hint: 'DeepSeek V4.1 Flash（未配置密钥或 AI 已停用）' } : t);
    currentStatus = { ...currentStatus, tiers: unavailableTiers };
    const wrapper = await mountAndStartNormal('minutes');

    currentStatus = {
      ...currentStatus, state: 'idle', result: normalResult(), tiers: unavailableTiers,
      strain: { triggered: true, reasons: ['2 条结果未通过原文引用或说话人归属校验，已被剔除'] },
    };
    await sleep(1750);
    await flushPromises();

    expect(document.querySelector('[data-testid="meeting-strain-dialog"]')).toBeNull();
    const notice = document.querySelector('[data-testid="meeting-strain-notice"]');
    expect(notice).toBeTruthy();
    expect(notice!.textContent).toContain('未配置密钥');
    wrapper.unmount();
  }, 10000);
});
