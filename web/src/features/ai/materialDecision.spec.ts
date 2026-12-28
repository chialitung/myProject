import { describe, expect, it, vi } from 'vitest';
import type {
  MaterialApplyResponse,
  MaterialCandidate,
  MaterialReviewItem,
} from '../../api/ai';
import {
  acceptedIdsFromDecisions,
  aiAdviceBadge,
  reviewType,
  compactSummaryLines,
  draftDiffersFromCandidate,
  filterReviewCandidates,
  formatFullReviewValue,
  formatReviewValue,
  groupReviewCandidatesByOperation,
  initialReviewDecisions,
  loadLastMaterialReview,
  loadMaterialReviewState,
  materialReviewJobKey,
  materialReviewStoragePrefix,
  mergeApplyResponses,
  saveMaterialReviewPointer,
  restoreMaterialDraft,
  restoreReviewDecisions,
  saveMaterialReviewState,
  unappliedAcceptedIds,
  withBatchDecision,
} from './materialDecision';
import type { MaterialReviewStoredState } from './materialDecision';
import { createMaterialDraft } from './materialLogic';

function memStorage(initial: Record<string, string> = {}) {
  const map = new Map<string, string>(Object.entries(initial));
  return {
    map,
    getItem: (k: string) => (map.has(k) ? map.get(k)! : null),
    setItem: (k: string, v: string) => { map.set(k, String(v)); },
    removeItem: (k: string) => { map.delete(k); },
  };
}

function cand(id: string, patch: Partial<MaterialCandidate> = {}): MaterialCandidate {
  return {
    candidate_id: id,
    status: 'accepted',
    kind: 'task',
    title: `标题-${id}`,
    data: { title: `标题-${id}`, detail: `描述-${id}` },
    evidence_quote: `证据-${id}`,
    ...patch,
  };
}

function preview(id: string, patch: Partial<MaterialReviewItem> = {}): MaterialReviewItem {
  return {
    candidate_id: id,
    kind: 'task',
    operation: 'create',
    target: null,
    before: {},
    after: {},
    diff: [],
    existing_relations: [],
    issues: [],
    duplicates: [],
    can_apply: true,
    ...patch,
  };
}

describe('reviewType', () => {
  it('distinguishes agenda types, live edits and progress from the source kind', () => {
    expect(reviewType(cand('a'))).toBe('工作');
    expect(reviewType(cand('a', { kind: 'risk' }))).toBe('风险');
    expect(reviewType(cand('a', { kind: 'requirement' }))).toBe('需求');
    const agenda = cand('a', { kind: 'agenda', data: { agenda_type: 'report' } });
    expect(reviewType(agenda)).toBe('汇报');
    expect(reviewType(agenda, { ...createMaterialDraft(agenda), agenda_type: 'decide' })).toBe('决策');
    expect(reviewType(cand('a', { kind: 'agenda', data: { type: 'communicate' } }))).toBe('沟通');
    expect(reviewType(cand('a', { change_type: 'progress' }))).toBe('进展');
    expect(reviewType(cand('a', { kind: 'agenda', data: {} }))).toBe('事项');
  });
});

describe('material human review decisions', () => {
  it('initializes every candidate as pending regardless of AI status', () => {
    const list = [
      cand('a', { status: 'accepted' }),
      cand('b', { status: 'needs_review' }),
      cand('c', { status: 'rejected' }),
    ];
    expect(initialReviewDecisions(list)).toEqual({ a: 'pending', b: 'pending', c: 'pending' });
    const restored = restoreReviewDecisions(list, { a: 'accepted', b: 'rejected', ghost: 'accepted', c: 'bogus' as never });
    expect(restored).toEqual({ a: 'accepted', b: 'rejected', c: 'pending' });
    expect(acceptedIdsFromDecisions(restored)).toEqual(['a']);
  });

  it('keeps failed accepted ids retryable while excluding applied ids from the next apply batch', () => {
    let decisions = withBatchDecision(initialReviewDecisions([cand('a'), cand('b'), cand('c')]), ['a', 'b', 'c'], 'accepted');
    expect(acceptedIdsFromDecisions(decisions)).toEqual(['a', 'b', 'c']);
    expect(unappliedAcceptedIds(decisions, ['a'])).toEqual(['b', 'c']);
    decisions = withBatchDecision(decisions, ['b'], 'rejected');
    expect(decisions.b).toBe('rejected');
    expect(unappliedAcceptedIds(decisions, ['a'])).toEqual(['c']);
  });

  it('groups by operation and filters by human decision and search', () => {
    const list = [
      cand('t1', { title: '支付联调' }),
      cand('r1', { kind: 'risk', title: '延期风险', operation: 'update' }),
      cand('q1', { kind: 'requirement', title: '导出报表', operation: 'link' }),
    ];
    const pmap = {
      t1: preview('t1'),
      r1: preview('r1', { operation: 'update' }),
      q1: preview('q1', { operation: 'link' }),
    };
    const groups = groupReviewCandidatesByOperation(list, pmap);
    expect(groups.map((g) => [g.key, g.label])).toEqual([['create', '新建'], ['update', '完善已有记录'], ['link', '关联']]);
    const decisions = { t1: 'accepted', r1: 'rejected', q1: 'pending' } as const;
    expect(filterReviewCandidates({
      candidates: list, decisions, decisionFilter: 'rejected', query: '', drafts: {}, previewMap: pmap,
    }).map((c) => c.candidate_id)).toEqual(['r1']);
    expect(filterReviewCandidates({
      candidates: list, decisions, decisionFilter: 'all', query: '导出', drafts: {}, previewMap: pmap,
    }).map((c) => c.candidate_id)).toEqual(['q1']);
  });

  it('uses text badges for AI advice and at most two compact summary lines', () => {
    expect(aiAdviceBadge(cand('a')).label).toBe('AI 建议');
    expect(aiAdviceBadge(cand('b', { status: 'rejected' })).label).toBe('AI 隔离');
    expect(aiAdviceBadge(cand('c', { status: 'needs_review' })).label).toBe('需复核');
    expect(aiAdviceBadge(cand('d'), preview('d', { can_apply: false })).label).toBe('需复核');
    expect(compactSummaryLines(cand('a', { data: {} }), undefined)).toEqual([]);
    const lines = compactSummaryLines(cand('a'), undefined, preview('a', {
      operation: 'update',
      diff: [
        { field: 'owner', label: '负责人', before: '张三', after: '李四' },
        { field: 'due', label: '截止', before: null, after: '2027-01-01' },
        { field: 'x', label: '第三项', before: 1, after: 2 },
      ],
    }));
    expect(lines).toHaveLength(2);
    expect(lines[0]).toMatchObject({ label: '负责人', before: '张三', after: '李四' });
  });
});

describe('material review persistence', () => {
  function sampleState(jobId = 'job-1'): MaterialReviewStoredState {
    const c = cand('c1');
    return {
      jobId,
      decisions: { c1: 'accepted' },
      drafts: { c1: { ...createMaterialDraft(c), owner: '王五' } },
      checkedIds: ['c1'],
      selectedRelationIndices: [2],
      mergedAwayIds: ['m1'],
      mergedLabels: { c1: '已合并 2 项' },
      mergedEvidences: { c1: [{ quote: '合并证据' }] },
      mergedConflicts: { c1: [{ field: 'owner', values: ['张三', '李四'] }] },
      appliedIds: ['c0'],
      applyResult: { job_id: jobId, applied_count: 1, failed_count: 0, results: [{ candidate_id: 'c0', status: 'applied' }] },
      updatedAt: '2026-12-24T10:00:00.000Z',
    };
  }

  it('separates prod and test prefixes via tm2.activeEnvironment', () => {
    const prod = memStorage();
    const test = memStorage({ 'tm2.activeEnvironment': 'test' });
    expect(materialReviewStoragePrefix(prod)).toBe('tm2.materialReview.');
    expect(materialReviewStoragePrefix(test)).toBe('tm2.materialReview.test.');
    expect(materialReviewJobKey('j1', test)).toBe('tm2.materialReview.test.j1');
  });


  it('writes lightweight last pointer without touching per-job state or source text', () => {
    const storage = memStorage({ 'tm2.activeEnvironment': 'test', 'tm2.materialReview.test.old': '{"keep":1}' });
    const ptr = saveMaterialReviewPointer('running-job', '2026-12-24T11:00:00.000Z', storage);
    expect(ptr).toEqual({ jobId: 'running-job', updatedAt: '2026-12-24T11:00:00.000Z' });
    expect(storage.map.get('tm2.materialReview.test.last')).toBe(JSON.stringify(ptr));
    expect(storage.map.has('tm2.materialReview.test.running-job')).toBe(false);
    expect(storage.map.get('tm2.materialReview.test.old')).toBe('{"keep":1}');
  });

  it('formats full diff values without truncating long strings, arrays or pretty JSON', () => {
    const longText = `完整开头-${'长文本'.repeat(800)}-完整结尾`;
    const arr = ['甲', '乙', '丙', '丁', '戊', '己'];
    const fullStr = formatFullReviewValue(longText);
    expect(fullStr.length).toBe(longText.length);
    expect(fullStr.endsWith('完整结尾')).toBe(true);
    const fullArr = formatFullReviewValue(arr);
    for (const item of arr) expect(fullArr).toContain(item);
    const pretty = formatFullReviewValue({ title: '标题', tags: ['a', 'b'], nested: { owner: '张三' } });
    expect(pretty).toContain('\n  "title": "标题"');
    expect(pretty).toContain('"张三"');
    expect(formatReviewValue(arr)).not.toContain('戊');
  });
  it('roundtrips review state, writes last pointer and never persists source text', () => {
    const storage = memStorage({ 'tm2.activeEnvironment': 'test' });
    const state = { ...sampleState(), text: '很长的原文不应落盘' } as MaterialReviewStoredState;
    saveMaterialReviewState(state, storage);
    expect(storage.map.has('tm2.materialReview.test.text')).toBe(false);
    expect([...storage.map.keys()]).not.toContain('tm2.materialReview.');
    const raw = storage.map.get('tm2.materialReview.test.job-1')!;
    expect(raw).not.toContain('很长的原文');
    const loaded = loadMaterialReviewState('job-1', storage)!;
    expect(loaded.decisions.c1).toBe('accepted');
    expect(loaded.drafts.c1.owner).toBe('王五');
    expect(loaded.checkedIds).toEqual(['c1']);
    expect(loaded.selectedRelationIndices).toEqual([2]);
    expect(loaded.mergedAwayIds).toEqual(['m1']);
    expect(loaded.mergedLabels.c1).toBe('已合并 2 项');
    expect(loaded.mergedEvidences.c1[0].quote).toBe('合并证据');
    expect(loaded.mergedConflicts.c1[0].field).toBe('owner');
    expect(loaded.appliedIds).toEqual(['c0']);
    expect(loaded.applyResult?.applied_count).toBe(1);
    expect(loadLastMaterialReview(storage)).toEqual({ jobId: 'job-1', updatedAt: state.updatedAt });
  });

  it('handles corrupt JSON, foreign job ids and quota errors safely', () => {
    const storage = memStorage({ 'tm2.materialReview.bad': '{not json' });
    expect(loadMaterialReviewState('bad', storage)).toBeNull();
    saveMaterialReviewState(sampleState('other'), storage);
    expect(loadMaterialReviewState('job-1', storage)).toBeNull();
    expect(loadLastMaterialReview(storage)?.jobId).toBe('other');
    const broken = { getItem: () => null, setItem: vi.fn(() => { throw new Error('QuotaExceeded'); }) };
    expect(() => saveMaterialReviewState(sampleState(), broken)).toThrow('QuotaExceeded');
  });

  it('restores saved drafts without losing fields added by createMaterialDraft', () => {
    const c = cand('c9', { kind: 'risk', data: { title: '风险标题', desc: '风险描述' } });
    const restored = restoreMaterialDraft(c, { ...createMaterialDraft(c), owner: '改后负责人', event: '延期' });
    expect(restored.owner).toBe('改后负责人');
    expect(restored.event).toBe('延期');
    expect(restored.description).toBe('风险描述');
  });
});

describe('mergeApplyResponses', () => {
  it('accumulates receipt rows and replaces failed items once retry succeeds', () => {
    const first: MaterialApplyResponse = {
      job_id: 'j1', applied_count: 1, failed_count: 1,
      results: [
        { candidate_id: 'a', status: 'applied', kind: 'task', id: 11 },
        { candidate_id: 'b', status: 'failed', kind: 'task', error: '负责人为空' },
      ],
    };
    const second: MaterialApplyResponse = {
      job_id: 'j1', applied_count: 1, failed_count: 0,
      results: [{ candidate_id: 'b', status: 'applied', kind: 'task', id: 12 }],
      relation_results: [{ status: 'applied', src: 'task:11', dst: 'task:12', type: 'depends_on' }],
    };
    const merged = mergeApplyResponses(first, second);
    expect(merged.applied_count).toBe(2);
    expect(merged.failed_count).toBe(0);
    expect(merged.results).toHaveLength(2);
    expect(merged.results.find((r) => r.candidate_id === 'b')?.id).toBe(12);
  });
});

it('保留模型给出的进展发生日，人工改日后才标为已修改', () => {
  const candidate: MaterialCandidate = {
    candidate_id: 'ev_x', kind: 'task', status: 'needs_review', title: '回归',
    change_type: 'progress', operation: 'update', evidence_quote: '昨天通过两项',
    data: { target_id: 17, progress_date: '2026-12-23', progress_note: '通过两项' },
  };
  const draft = restoreMaterialDraft(candidate);
  expect(draft.extra).toEqual({ operation: 'update', progress_date: '2026-12-23', progress_note: '通过两项' });
  expect(draftDiffersFromCandidate(candidate, draft)).toBe(false);
  draft.extra.progress_date = '2026-12-22';
  expect(draftDiffersFromCandidate(candidate, draft)).toBe(true);
});
