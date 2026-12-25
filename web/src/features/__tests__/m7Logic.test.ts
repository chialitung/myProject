import { describe, expect, it } from 'vitest';
import type { ActionPlanItem, MaterialCandidate } from '../../api/ai';
import { defaultActionPlanSelection, buildPlanOverrides, actionKindLabel, precheckStatusLabel } from '../ai/actionPlanLogic';
import { buildHighlightSegments, mergeMaterialCandidates, resolveEvidenceRange } from '../ai/materialLogic';
import { reasonLabel } from '../ai/reasonLabels';
import {
  applyRequirementStatusChange,
  buildRequesterOptions,
  buildRequirementSavePayload,
  generateRequirementId,
  LAST_REQ_MODULE_STORAGE_KEY,
  readLastCreatedModuleId,
  requirementFieldRules,
  resolveNewRequirementModuleId,
  validateRequirementForm,
  writeLastCreatedModuleId,
} from '../requirements/requirementLogic';

describe('material evidence & merge logic', () => {
  const text = '会议开始。张三务必在 2026-12-25 前完成联调，共 3 个子系统。\n李四跟进供应链风险。';

  it('uses exact offset when slice matches quote', () => {
    const quote = '张三务必在 2026-12-25 前完成联调';
    const start = text.indexOf(quote);
    const r = resolveEvidenceRange(text, quote, start, start + quote.length);
    expect(r).toEqual({ start, end: start + quote.length, quote });
  });

  it('falls back to indexOf when backend offset is wrong or relative to chunk', () => {
    const quote = '张三务必在 2026-12-25 前完成联调';
    const expectedStart = text.indexOf(quote);
    const r = resolveEvidenceRange(text, quote, 2, 2 + quote.length);
    expect(r?.start).toBe(expectedStart);
    expect(text.slice(r!.start, r!.end)).toBe(quote);
  });

  it('locates quote across folded whitespace', () => {
    const quote = '张三务必 在 2026-12-25 前完成联调';
    const r = resolveEvidenceRange(text, quote, null, null);
    expect(r).not.toBeNull();
    expect(text.slice(r!.start, r!.end).replace(/\s+/g, '')).toBe(quote.replace(/\s+/g, ''));
  });

  it('builds non-overlapping highlight segments with active mark text preserved', () => {
    const segs = buildHighlightSegments('abcdefgh', [{ start: 1, end: 3, active: true }, { start: 5, end: 7, active: false }]);
    expect(segs.map((s) => s.text).join('')).toBe('abcdefgh');
    expect(segs.find((s) => s.active)?.text).toBe('bc');
  });

  it('merges cluster candidates into primary overrides only', () => {
    const cands: MaterialCandidate[] = [
      { candidate_id: 'c1', status: 'accepted', kind: 'task', title: '联调', evidence_quote: 'q1', data: { title: '联调', detail: 'A' } },
      { candidate_id: 'c2', status: 'accepted', kind: 'task', title: '联调', evidence_quote: 'q2', data: { title: '联调', detail: 'B' } },
    ];
    const merged = mergeMaterialCandidates(cands, 'c1', ['c1', 'c2']);
    expect(merged.removedIds).toEqual(['c2']);
    expect(String(merged.overrides.detail)).toContain('A');
    expect(String(merged.overrides.detail)).toContain('B');
  });
});

describe('reason label dictionary', () => {
  it('maps known codes to concise Chinese phrases', () => {
    expect(reasonLabel('numeric_mismatch')).toBe('数字与原文不一致');
    expect(reasonLabel('deadline_weakened')).toBe('原句时限词未保留');
    expect(reasonLabel('invalid_reference_id')).toBe('引用编号不在现有列表');
    expect(reasonLabel('unknown_custom_code', '后端消息')).toBe('后端消息');
  });
});

describe('ActionPlan selection & overrides', () => {
  const items: ActionPlanItem[] = [
    { plan_item_id: 'P1', description: '一', action_kind: 'polish_only', command: {}, precheck_status: 'ready', diff: [] },
    { plan_item_id: 'P2', description: '二', action_kind: 'schedule_change', command: {}, precheck_status: 'conflict', diff: [] },
    { plan_item_id: 'P3', description: '三', action_kind: 'status_change', command: {}, precheck_status: 'ready', diff: [] },
  ];

  it('defaults to ready items only', () => {
    expect(defaultActionPlanSelection(items)).toEqual(['P1', 'P3']);
  });

  it('builds per-item field overrides excluding id and empty strings', () => {
    expect(buildPlanOverrides({ P1: { title: '新标题', id: '9', detail: '' } })).toEqual({ P1: { title: '新标题' } });
  });

  it('has labels for action kinds and statuses', () => {
    expect(actionKindLabel('polish_only')).toBe('纯润色');
    expect(precheckStatusLabel('conflict')).toBe('冲突');
  });
});

describe('requirement mutual exclusion & validation', () => {
  const base = {
    id: 'R-1', title: '支持导出', requester: '王工', proposed_at: '2026-12-22',
    description: '导出需求说明', status: 'scheduled', version: 'V2', reason: '', module_id: 1,
  };

  it('clears version when leaving scheduled and shows version rule only for scheduled', () => {
    const next = applyRequirementStatusChange(base, 'review');
    expect(next.version).toBe('');
    expect(requirementFieldRules('scheduled').showVersion).toBe(true);
    expect(requirementFieldRules('review').showVersion).toBe(false);
    expect(requirementFieldRules('discarded').showReason).toBe(true);
  });

  it('enforces version for scheduled and reason for discarded', () => {
    expect(validateRequirementForm({ ...base, version: '' }).version).toBe('请填写目标版本');
    const discarded = { ...base, status: 'discarded', version: '', reason: '' };
    expect(validateRequirementForm(discarded).reason).toBe('请填写废弃原因');
    expect(Object.keys(validateRequirementForm({ ...discarded, reason: '暂缓投入' }))).toHaveLength(0);
  });

  it('builds strict 10-field payload and auto id without progress on create', () => {
    const payload = buildRequirementSavePayload({ ...base, status: 'review', version: 'V2' });
    expect('progress' in payload).toBe(false);
    expect(payload.version).toBe('');
    expect(generateRequirementId(1700000000000)).toMatch(/^[A-Za-z0-9_-]{1,64}$/);
  });

  it('merges enabled stakeholders with existing requesters without duplicates', () => {
    const options = buildRequesterOptions(
      [
        { name: ' 张三 ', enabled: 1 },
        { name: '王工', enabled: true },
        { name: '停用人员', enabled: 0 },
        { name: '', enabled: 1 },
      ],
      ['王工', '产品部'],
    );
    expect(options).toEqual([...new Set(['张三', '王工', '产品部'])].sort((a, b) => a.localeCompare(b, 'zh-CN')));
  });

  it('persists and resolves last created module with safe fallback', () => {
    const data = new Map<string, string>();
    const storage = {
      getItem: (k: string) => data.get(k) ?? null,
      setItem: (k: string, v: string) => { data.set(k, v); },
    };
    expect(readLastCreatedModuleId(storage)).toBeNull();
    writeLastCreatedModuleId(21, storage);
    expect(data.get(LAST_REQ_MODULE_STORAGE_KEY)).toBe('21');
    expect(readLastCreatedModuleId(storage)).toBe(21);
    writeLastCreatedModuleId(-1, storage);
    expect(readLastCreatedModuleId(storage)).toBe(21);

    const formal = [{ id: 1 }, { id: 2 }];
    const future = [{ id: 21, deleted: false }];
    expect(resolveNewRequirementModuleId(readLastCreatedModuleId(storage), formal, future)).toBe(21);
    expect(resolveNewRequirementModuleId(2, formal, future)).toBe(2);
    expect(resolveNewRequirementModuleId(21, formal, [{ id: 21, deleted: true }])).toBe(1);
    expect(resolveNewRequirementModuleId(999, formal, future)).toBe(1);
    expect(resolveNewRequirementModuleId(999, [], future)).toBeNull();

    data.set(LAST_REQ_MODULE_STORAGE_KEY, 'abc');
    expect(readLastCreatedModuleId(storage)).toBeNull();
    const broken = { getItem: () => { throw new Error('denied'); }, setItem: () => { throw new Error('denied'); } };
    expect(readLastCreatedModuleId(broken)).toBeNull();
    expect(() => writeLastCreatedModuleId(2, broken)).not.toThrow();
  });
});
