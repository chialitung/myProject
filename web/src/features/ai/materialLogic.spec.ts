import { describe, expect, it } from 'vitest';
import type { MaterialApplyResponse, MaterialCandidate, MaterialRelation, MaterialSourceItem } from '../../api/ai';
import {
  buildApplyReceiptRows,
  candidateGroupKey,
  DOCUMENT_TYPE_OPTIONS,
  groupCandidatesForDisplay,
  highTrustAcceptedCandidates,
  isCompletedProgressCandidate,
  materialStageStats,
  materialTokenUsage,
  materialTriageView,
  buildHighlightSegments,
  candidateEvidenceList,
  createMaterialDraft,
  defaultCandidateSelected,
  initialSelectedIds,
  isConflictCandidate,
  mergeMaterialCandidates,
  overridesForDraft,
  parseRelationEndpoint,
  pruneRelationIndices,
  relationEvidenceDisplay,
  relationEvidenceInfo,
  relationSelectable,
  resolveEvidenceRange,
  selectedRelationObjects,
  sourceItemEvidences,
  sourceItemText,
  sourceSnapshotRows,
} from './materialLogic';

function cand(patch: Partial<MaterialCandidate> & { candidate_id: string }): MaterialCandidate {
  return {
    status: 'accepted',
    kind: 'task',
    title: '标题',
    data: {},
    evidence_quote: '',
    ...patch,
  };
}

describe('material default selection', () => {
  it('deselects inferred risk, requirement update and conflict candidates while keeping normal accepted items', () => {
    const normalTask = cand({ candidate_id: 'c-task', kind: 'task' });
    const reqCreate = cand({ candidate_id: 'c-req', kind: 'requirement', data: { operation: 'create' } });
    const inferredRisk = cand({ candidate_id: 'c-inf-risk', kind: 'risk', origin: 'inferred' });
    const inferredRiskInData = cand({ candidate_id: 'c-inf-risk2', kind: 'risk', data: { origin: 'inferred' } });
    const reqUpdate = cand({ candidate_id: 'c-req-upd', kind: 'requirement', operation: 'update' });
    const reqUpdateInData = cand({ candidate_id: 'c-req-upd2', kind: 'requirement', data: { operation: 'update', target_requirement_id: 'R-2' } });
    const conflict = cand({ candidate_id: 'c-conflict', reason_codes: ['precheck_conflict'] });
    const conflictFlag = cand({ candidate_id: 'c-conflict2', data: { conflicts_with: ['c-task'] } });
    const review = cand({ candidate_id: 'c-review', status: 'needs_review' });

    expect(isConflictCandidate(conflict)).toBe(true);
    expect(isConflictCandidate(conflictFlag)).toBe(true);
    expect(defaultCandidateSelected(normalTask)).toBe(true);
    expect(defaultCandidateSelected(reqCreate)).toBe(true);
    for (const c of [inferredRisk, inferredRiskInData, reqUpdate, reqUpdateInData, conflict, conflictFlag, review]) {
      expect(defaultCandidateSelected(c)).toBe(false);
    }
    expect(initialSelectedIds([normalTask, inferredRisk, reqUpdateInData, conflict, reqCreate])).toEqual(['c-task', 'c-req']);
  });
});

describe('material draft overrides', () => {
  it('builds requirement overrides with string target id and list fields', () => {
    const c = cand({
      candidate_id: 'r1',
      kind: 'requirement',
      operation: 'update',
      data: {
        title: '导出报表',
        statement: '支持导出 Excel',
        requester: '王工',
        proposed_at: '2026-12-20',
        acceptance_criteria: ['可导出', '有权限控制'],
        open_questions: ['格式待定'],
        target_requirement_id: 'REQ-1024',
        module_id: 3,
        stage_id: 9,
      },
      evidences: [{ quote: '原文证据', start: 0, end: 4, evidence_id: 'ev-1', status: 'verified' }],
    });
    const d = createMaterialDraft(c);
    expect(d.description).toBe('支持导出 Excel');
    expect(d.acceptance_criteria).toBe('可导出\n有权限控制');
    expect(d.target_requirement_id).toBe('REQ-1024');

    d.description = '支持导出 PDF 与 Excel';
    d.owner = '应忽略';
    d.acceptance_criteria = '可导出 PDF\n有审计日志';
    d.open_questions = '';
    const out = overridesForDraft(c, d);
    expect(out.statement).toBe('支持导出 PDF 与 Excel');
    expect(out.detail).toBeUndefined();
    expect(out.requester).toBe('王工');
    expect(out.proposed_at).toBe('2026-12-20');
    expect(out.acceptance_criteria).toEqual(['可导出 PDF', '有审计日志']);
    expect(out.open_questions).toEqual([]);
    expect(out.target_requirement_id).toBe('REQ-1024');
    expect(out.module_id).toBeUndefined();
    expect(out.stage_id).toBeUndefined();
    expect(out.owner).toBeUndefined();
  });

  it('submits an explicitly cleared requirement update target for validation', () => {
    const c = cand({
      candidate_id: 'req-clear',
      kind: 'requirement',
      operation: 'update',
      data: { operation: 'update', target_requirement_id: 'Q1', title: '修订需求' },
    });
    const d = createMaterialDraft(c);
    d.target_requirement_id = '';
    expect(overridesForDraft(c, d)).toHaveProperty('target_requirement_id', '');
  });

  it('builds task, risk and agenda overrides for edited fields', () => {
    const t = cand({ candidate_id: 't1', kind: 'task', data: { title: '联调', detail: '接口联调' } });
    const td = createMaterialDraft(t);
    td.owner = '张三';
    td.due_date = '2026-12-25';
    td.status = 'doing';
    td.stage_id = '12';
    expect(overridesForDraft(t, td)).toMatchObject({ detail: '接口联调', owner: '张三', due_date: '2026-12-25', status: 'doing' });
    expect(overridesForDraft(t, td).stage_id).toBeUndefined();

    const r = cand({ candidate_id: 'r1', kind: 'risk', data: { title: '延期风险', desc: '联调可能延期' } });
    const rd = createMaterialDraft(r);
    rd.event = '联调延期';
    rd.cause = '人力不足';
    rd.impact = '上线推迟';
    rd.trigger = '联调超期 2 天';
    rd.mitigation = '增加人力';
    rd.review_date = '2026-12-28';
    rd.due_date = '2026-12-24';
    rd.owner = '李四';
    const rout = overridesForDraft(r, rd);
    expect(rout).toMatchObject({ desc: '联调可能延期', due: '2026-12-24', owner: '李四', event: '联调延期', cause: '人力不足', impact: '上线推迟', trigger: '联调超期 2 天', mitigation: '增加人力', review_date: '2026-12-28' });
    expect(rout.due_date).toBeUndefined();

    const a = cand({ candidate_id: 'a1', kind: 'agenda', data: { title: '评审', agenda_type: 'decide', detail: '方案评审' } });
    const ad = createMaterialDraft(a);
    ad.agenda_type = 'communicate';
    expect(overridesForDraft(a, ad)).toMatchObject({ detail: '方案评审', agenda_type: 'communicate', status: 'open' });
  });
});

describe('multi evidence highlight', () => {
  const text = '第一段证据。中间内容。第二段证据与第一段部分重叠。';

  it('highlights all evidences with only current primary active and preserves full text', () => {
    const r1 = { start: 0, end: 5, active: false };
    const r2 = { start: 13, end: 18, active: true };
    const segs = buildHighlightSegments(text, [r1, r2]);
    expect(segs.map((s) => s.text).join('')).toBe(text);
    expect(segs.filter((s) => s.highlighted).length).toBe(2);
    expect(segs.filter((s) => s.active)).toHaveLength(1);
    expect(segs.find((s) => s.active)?.text).toBe(text.slice(r2.start, r2.end));
  });

  it('splits overlapping secondary and primary ranges without losing secondary highlight', () => {
    const segs = buildHighlightSegments('abcdefghij', [{ start: 1, end: 5, active: false }, { start: 3, end: 8, active: true }]);
    expect(segs.map((s) => s.text).join('')).toBe('abcdefghij');
    expect(segs.filter((s) => s.active).map((s) => s.text).join('')).toBe('defgh');
    const sec = segs.filter((s) => s.highlighted && !s.active).map((s) => s.text).join('');
    expect(sec).toBe('bc');
  });

  it('collects and dedupes evidences with status and evidence_id', () => {
    const c = cand({
      candidate_id: 'm1',
      evidences: [
        { quote: 'A', start: 0, end: 1, evidence_id: 'e1', status: 'verified' },
        { quote: 'B', start: 5, end: 6 },
      ],
    });
    const list = candidateEvidenceList(c);
    expect(list).toHaveLength(2);
    expect(list[0]).toMatchObject({ evidence_id: 'e1', status: 'verified' });
  });
});

describe('merge with evidence retention and explicit conflict resolution', () => {
  const members: MaterialCandidate[] = [
    cand({ candidate_id: 'm1', kind: 'task', cluster_id: 'cl1', title: '联调', data: { title: '联调', detail: 'A', owner: '张三', due_date: '2026-12-25' }, evidence_quote: '甲说张三负责', evidences: [{ quote: '甲说张三负责', start: 0, end: 6 }] }),
    cand({ candidate_id: 'm2', kind: 'task', cluster_id: 'cl1', title: '联调', data: { title: '联调', detail: 'B', owner: '李四', due_date: '2026-12-26' }, evidence_quote: '乙说李四负责', evidences: [{ quote: '乙说李四负责', start: 10, end: 16, evidence_id: 'ev2' }] }),
  ];

  it('merges all evidences and keeps conflicting fields out of overrides until chosen', () => {
    const res = mergeMaterialCandidates(members, 'm1', ['m1', 'm2']);
    expect(res.removedIds).toEqual(['m2']);
    expect(res.evidences.map((e) => e.quote)).toEqual(['甲说张三负责', '乙说李四负责']);
    expect(res.overrides.detail).toContain('A');
    expect(res.overrides.detail).toContain('B');
    expect(res.overrides.owner).toBeUndefined();
    expect(res.overrides.due_date).toBeUndefined();
    expect(res.conflicts.map((c) => c.field)).toEqual(expect.arrayContaining(['owner', 'due_date']));

    const mergedDraft = createMaterialDraft(members[0]);
    for (const conflict of res.conflicts) {
      if (conflict.field === 'owner') mergedDraft.owner = '';
      if (conflict.field === 'due_date') mergedDraft.due_date = '';
    }
    expect(overridesForDraft(members[0], mergedDraft).owner).toBeUndefined();
    mergedDraft.owner = '李四';
    expect(overridesForDraft(members[0], mergedDraft).owner).toBe('李四');
  });
});

describe('apply receipt rows', () => {
  it('supports string requirement ids, numeric record ids and relation results without fake links', () => {
    const res: MaterialApplyResponse = {
      job_id: 'j1',
      applied_count: 3,
      failed_count: 1,
      results: [
        { candidate_id: 'c1', status: 'applied', kind: 'requirement', id: 'REQ-88' },
        { candidate_id: 'c2', status: 'applied', kind: 'task', id: 42 },
        { candidate_id: 'c3', status: 'applied', kind: 'relation', relation_type: 'depends_on', from_id: 42, to_id: 43 },
      ],
      relations: [
        { status: 'applied', type: 'mitigates', from_id: 50, to_id: 9 },
      ],
    };
    const rows = buildApplyReceiptRows(res);
    expect(rows).toHaveLength(4);
    expect(rows[0]).toMatchObject({ label: '需求 REQ-88', reqId: 'REQ-88', isRequirement: true });
    expect(rows[1]).toMatchObject({ label: '记录 #42', numericId: 42 });
    expect(rows[2].label).toContain('依赖');
    expect(rows[2].numericId).toBeUndefined();
    expect(rows[3].label).toContain('缓解');

    const failed = buildApplyReceiptRows({
      job_id: 'j1', applied_count: 0, failed_count: 1,
      results: [{ candidate_id: 'bad', status: 'failed', error: '缺少负责人' }],
    });
    expect(failed[0].error).toBe('缺少负责人');
  });

  it('resolves quote offset robustly', () => {
    const text = 'abc 目标引文 def';
    const r = resolveEvidenceRange(text, '目标引文', 1, 5);
    expect(text.slice(r!.start, r!.end)).toBe('目标引文');
  });
});

describe('explicit relation selection', () => {
  const candidates: MaterialCandidate[] = [
    cand({ candidate_id: 'cand-task', kind: 'task', title: '接口开发', evidences: [{ quote: '张三开发接口', start: 0, end: 6, evidence_id: 'ev-task' }] }),
    cand({ candidate_id: 'cand-req', kind: 'requirement', title: '批量导出', data: { title: '批量导出' } }),
    cand({ candidate_id: 'cand-inf', kind: 'risk', origin: 'inferred', title: '推断风险' }),
  ];
  const relations: MaterialRelation[] = [
    { src: 'cand-task', dst: 'requirement:Q7', type: 'realizes', evidence_id: 'ev-task' },
    { src: 'cand-task', dst: 'cand-req', type: 'depends_on', evidence_id: 'ev-task' },
    { src: 'cand-task', dst: 'cand-inf', type: 'depends_on', evidence_id: 'ev-task' },
    { src: 'task:1', dst: 'task:2', type: 'depends_on', evidence_id: 'ev-task', extra: 'keep-me' } as MaterialRelation,
  ];

  it('parses candidate and existing record endpoints and labels', () => {
    expect(parseRelationEndpoint('cand-task', candidates)).toMatchObject({ kind: 'candidate', candidateId: 'cand-task' });
    expect(parseRelationEndpoint('candidate:cand-req', candidates).kind).toBe('candidate');
    expect(parseRelationEndpoint('requirement:Q7', candidates)).toMatchObject({ kind: 'record', targetKind: 'requirement', targetId: 'Q7' });
    expect(parseRelationEndpoint('task:12', candidates)).toMatchObject({ kind: 'record', targetKind: 'task', targetId: '12' });
    expect(parseRelationEndpoint('bogus', candidates).kind).toBe('unknown');
  });

  it('disables relations referencing unselected candidates and keeps existing refs directly selectable', () => {
    const selected = initialSelectedIds(candidates); // cand-inf is inferred risk -> unselected
    expect(selected).toContain('cand-task');
    expect(selected).not.toContain('cand-inf');

    expect(relationSelectable(relations[0], candidates, selected)).toEqual({ selectable: true, reason: '' });
    expect(relationSelectable(relations[2], candidates, selected).selectable).toBe(false);
    expect(relationSelectable(relations[3], candidates, selected).selectable).toBe(true);

    // candidate-to-candidate relation becomes enabled only once both candidate ends are selected
    expect(relationSelectable(relations[1], candidates, ['cand-task']).selectable).toBe(false);
    expect(relationSelectable(relations[1], candidates, ['cand-task', 'cand-req']).selectable).toBe(true);
  });

  it('returns complete original relation objects and prunes on candidate deselection', () => {
    const sel = selectedRelationObjects(relations, [1, 3], candidates, ['cand-task']);
    expect(sel).toHaveLength(1);
    expect(sel[0]).toBe(relations[3]);
    expect(sel[0].extra).toBe('keep-me');

    expect(pruneRelationIndices(relations, [0, 1, 3], candidates, ['cand-task'])).toEqual([0, 3]);
    expect(pruneRelationIndices(relations, [0, 1, 3], candidates, ['cand-task', 'cand-req'])).toEqual([0, 1, 3]);
  });

  it('resolves relation evidence quote from evidence_id or inline evidence', () => {
    expect(relationEvidenceInfo(relations[0], candidates)).toEqual({ evidenceId: 'ev-task', quote: '张三开发接口' });
    expect(relationEvidenceInfo({ evidence: '内联证据' } as MaterialRelation, candidates).quote).toBe('内联证据');
  });
});

describe('relation receipt dedupe and material source helpers', () => {
  it('dedupes backend relations/relation_results pair and renders per-relation status and endpoints', () => {
    const relList = [
      { src: 'task:42', dst: 'requirement:REQ-1', type: 'realizes', link_kind: 'requirement_record_link', status: 'applied' },
      { src: 'task:42', dst: 'task:99', type: 'depends_on', status: 'failed', error: '目标记录不存在' },
    ];
    const rows = buildApplyReceiptRows({
      job_id: 'j-rel', applied_count: 1, failed_count: 0,
      results: [{ candidate_id: 'c1', status: 'applied', kind: 'requirement', id: 'REQ-1' }],
      relation_results: relList,
      relations: relList,
    } as MaterialApplyResponse);
    expect(rows).toHaveLength(3);
    const relRows = rows.filter((r) => r.isRelation);
    expect(relRows).toHaveLength(2);
    expect(relRows[0].label).toBe('实现：工作项 #42 → 需求 REQ-1');
    expect(relRows[0].numericId).toBeUndefined();
    expect(relRows[1].status).toBe('failed');
    expect(relRows[1].error).toBe('目标记录不存在');
  });

  it('builds source snapshot rows, evidences and full text per item', () => {
    const item: MaterialSourceItem = {
      application_id: 'app1', job_id: 'j1', document_id: 'doc1', candidate_id: 'c1',
      target_kind: 'task', target_id: '99', source_text: '全文原文：张三负责联调。',
      candidate_snapshot: cand({
        candidate_id: 'c1', kind: 'task',
        data: { title: '联调任务', detail: '回归联调', owner: '张三', due_date: '2026-12-25' },
      }),
      evidences: [
        { quote: '张三负责联调', start: null, end: null, start_offset: 7, end_offset: 13, evidence_id: 'ev1' },
        { quote: '全文原文', start: 0, end: 4, evidence_id: 'ev2' },
      ],
    };
    expect(sourceItemEvidences(item)).toHaveLength(2);
    expect(sourceItemEvidences(item)[0]).toMatchObject({ start: 7, end: 13 });
    expect(sourceItemText(item)).toBe('全文原文：张三负责联调。');
    const labels = sourceSnapshotRows(item).map((r) => r.label);
    expect(labels).toContain('标题');
    expect(labels).toContain('负责人');
  });
});

describe('v5 grouping, default selection and display helpers', () => {
  it('defaults inferred of any kind and completed progress to unselected, keeps high-trust list clean', () => {
    const normal = cand({ candidate_id: 'n1', kind: 'task' });
    const infTask = cand({ candidate_id: 'inf-t', kind: 'task', origin: 'inferred' });
    const completed = cand({ candidate_id: 'done1', kind: 'task', fact_role: 'completed_progress' });
    const completedCode = cand({ candidate_id: 'done2', kind: 'task', reason_codes: ['completed_progress_filtered'] });
    const conflictFields = cand({ candidate_id: 'cf1', kind: 'task', conflict_fields: ['owner'] });
    expect(isCompletedProgressCandidate(completed)).toBe(true);
    expect(isCompletedProgressCandidate(completedCode)).toBe(true);
    expect(isConflictCandidate(conflictFields)).toBe(true);
    expect(defaultCandidateSelected(normal)).toBe(true);
    for (const c of [infTask, completed, completedCode, conflictFields]) {
      expect(defaultCandidateSelected(c)).toBe(false);
    }
    expect(highTrustAcceptedCandidates([normal, infTask, completed, conflictFields]).map((c) => c.candidate_id)).toEqual(['n1']);
  });

  it('groups completed, inferred, conflict and acceptable candidates clearly', () => {
    const list = [
      cand({ candidate_id: 'a', kind: 'task' }),
      cand({ candidate_id: 'b', kind: 'task', fact_role: 'completed_progress' }),
      cand({ candidate_id: 'c', kind: 'risk', origin: 'inferred' }),
      cand({ candidate_id: 'd', kind: 'task', conflict_fields: ['due_date'] }),
      cand({ candidate_id: 'e', kind: 'task', status: 'needs_review' }),
    ];
    expect(candidateGroupKey(list[0])).toBe('acceptable');
    const groups = groupCandidatesForDisplay(list);
    expect(groups.map((g) => g.key)).toEqual(['acceptable', 'completed', 'inferred', 'conflict', 'other']);
    expect(groups.map((g) => g.items[0].candidate_id)).toEqual(['a', 'b', 'c', 'd', 'e']);
    expect(groups.find((g) => g.key === 'acceptable')?.label).toBe('可接受候选');
  });

  it('hides candidate/evidence hashes in labels while keeping technical info in refText/technical', () => {
    const cands = [
      cand({ candidate_id: 'cand_abcdef123456', kind: 'task', title: '接口开发', data: { title: '接口开发' }, evidences: [
        { quote: '第一处证据', start: 0, end: 5, evidence_id: 'ev_hash111' },
        { quote: '第二处证据', start: 6, end: 11, evidence_id: 'ev_hash222' },
      ] }),
    ];
    const ep = parseRelationEndpoint('cand_abcdef123456', cands);
    expect(ep.label).toBe('接口开发（工作项）');
    expect(ep.label).not.toContain('cand_');
    expect(ep.refText).toBe('cand_abcdef123456');
    expect(parseRelationEndpoint('task:12', cands).label).toBe('已有工作项 #12');

    const rel: MaterialRelation = { src: 'cand_abcdef123456', dst: 'requirement:Q7', type: 'realizes', evidence_id: 'ev_hash222' };
    const ev = relationEvidenceDisplay(rel, cands);
    expect(ev.label).toBe('出处 2');
    expect(ev.quote).toBe('第二处证据');
    expect(`${ev.label}${ev.quote}`).not.toContain('ev_');
    expect(ev.technical).toContain('ev_hash222');
  });

  it('formats v5 triage, stage stats and token/cost usage from result or top-level fields', () => {
    const optsLabels = DOCUMENT_TYPE_OPTIONS.map((o) => o.label);
    expect(DOCUMENT_TYPE_OPTIONS[0]).toEqual({ value: '', label: '自动识别' });
    for (const label of ['需求', '推进', '进度', '述标', '知识分享', '通用']) expect(optsLabels).toContain(label);

    const jobLike = {
      usage: { tokens: 150, cost_yuan: 0.004 },
      document_summary: '外层摘要',
      result: {
        extraction_mode: 'high_recall',
        document_summary: '内层摘要',
        triage: { document_type: 'knowledge_sharing', label: '知识分享', extract_enabled: false, skip_reason: 'knowledge_sharing_summary_only', document_summary: '内层摘要' },
        relevance: { enabled: false, skipped: true, total: 4, kept: 0, filtered_out: 0 },
        dedup: { before: 7, after: 5, merged: 2 },
        enrich: { attempted: false, candidates_enriched: 0, fields_applied: 0 },
        stats: { tokens: 999 },
      },
    };
    const tv = materialTriageView(jobLike);
    expect(tv.extractEnabled).toBe(false);
    expect(tv.summary).toBe('内层摘要');
    expect(tv.documentTypeLabel).toBe('知识分享');
    expect(tv.mode).toBe('high_recall');

    const stats = materialStageStats(jobLike);
    expect(stats.map((s) => s.key)).toEqual(['relevance', 'dedup', 'enrich']);
    expect(stats[0].value).toContain('全量保留');
    expect(stats[1].value).toBe('7→5（合并 2）');
    expect(stats[2].value).toBe('未触发');
    expect(materialTokenUsage(jobLike)).toEqual({ tokens: 150, costYuan: '0.004' });
    expect(materialTokenUsage({ result: { stats: { tokens: 88, cost_yuan: 0.012345 } } })).toEqual({ tokens: 88, costYuan: '0.0123' });
    expect(materialTokenUsage({})).toBeNull();

    const enabledStats = materialStageStats({ relevance: { enabled: true, total: 4, kept: 3, filtered_out: 1 }, enrich: { attempted: true, candidates_enriched: 3, fields_applied: 6 } });
    expect(enabledStats[0].value).toBe('保留 3/4 · 滤除 1');
    expect(enabledStats[1].value).toBe('3 项 / 6 字段');
  });
});

it('locates the cited occurrence after astral Unicode characters', () => {
  const text = '🌐评审。🌐评审。';
  const span = resolveEvidenceRange(text, '评审', 5, 7);
  expect(span).toEqual({ start: 7, end: 9, quote: '评审' });
});
