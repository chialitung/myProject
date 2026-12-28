import type {
  MaterialApplyResponse,
  MaterialApplyResult,
  MaterialCandidate,
  MaterialEvidence,
  MaterialReviewItem,
  MaterialReviewRelation,
} from '../../api/ai';
import {
  candidateEvidenceList,
  candidateOperation,
  candidateTitle,
  createMaterialDraft,
  defaultCandidateSelected,
  isCompletedProgressCandidate,
  isConflictCandidate,
  isInferredCandidate,
  isRelationResult,
  kindLabel,
} from './materialLogic';
import type { MaterialDraft, MergeConflictField } from './materialLogic';

export type ReviewDecision = 'pending' | 'accepted' | 'rejected';
export type DecisionFilter = ReviewDecision | 'all';
export type OperationGroupKey = 'create' | 'update' | 'link' | 'choose' | 'duplicate';

export const REVIEW_DECISION_LABELS: Record<ReviewDecision, string> = {
  pending: '待处理',
  accepted: '已采纳',
  rejected: '不采纳',
};

export const OPERATION_LABELS: Record<OperationGroupKey, string> = {
  create: '新建',
  update: '完善已有记录',
  link: '关联',
  choose: '待选目标',
  duplicate: '已关联',
};

export const REVIEW_KIND_OPTIONS = [
  { value: '', label: '全部类型' },
  { value: 'requirement', label: '需求' },
  { value: 'task', label: '工作项' },
  { value: 'risk', label: '风险' },
  { value: 'agenda', label: '事项' },
] as const;

export const MATERIAL_REVIEW_PROD_PREFIX = 'tm2.materialReview.';
export const MATERIAL_REVIEW_TEST_PREFIX = 'tm2.materialReview.test.';

type StorageLike = Pick<Storage, 'getItem' | 'setItem'>;

function defaultStorage(): StorageLike | null {
  try {
    return typeof localStorage !== 'undefined' ? localStorage : null;
  } catch {
    return null;
  }
}

export function materialReviewStoragePrefix(storage?: Pick<Storage, 'getItem'> | null): string {
  const s = storage === undefined ? defaultStorage() : storage;
  try {
    if (s?.getItem('tm2.activeEnvironment') === 'test') return MATERIAL_REVIEW_TEST_PREFIX;
  } catch {
    // fall back to production prefix
  }
  return MATERIAL_REVIEW_PROD_PREFIX;
}

export function materialReviewJobKey(jobId: string, storage?: Pick<Storage, 'getItem'> | null): string {
  return `${materialReviewStoragePrefix(storage)}${jobId}`;
}

export function materialReviewLastKey(storage?: Pick<Storage, 'getItem'> | null): string {
  return `${materialReviewStoragePrefix(storage)}last`;
}

export interface MaterialReviewStoredState {
  jobId: string;
  acceptedPreviews?: Record<string, string>;
  decisions: Record<string, ReviewDecision>;
  drafts: Record<string, MaterialDraft>;
  checkedIds: string[];
  selectedRelationIndices: number[];
  mergedAwayIds: string[];
  mergedLabels: Record<string, string>;
  mergedEvidences: Record<string, MaterialEvidence[]>;
  mergedConflicts: Record<string, MergeConflictField[]>;
  appliedIds: string[];
  applyResult: MaterialApplyResponse | null;
  updatedAt: string;
}

export interface LastMaterialReviewPointer {
  jobId: string;
  updatedAt: string;
}

export function saveMaterialReviewState(state: MaterialReviewStoredState, storage?: StorageLike | null): void {
  const s = storage === undefined ? defaultStorage() : storage;
  if (!s) throw new Error('当前浏览器不支持本地存储');
  const clean: MaterialReviewStoredState = {
    jobId: state.jobId,
    decisions: { ...state.decisions },
    ...(state.acceptedPreviews ? { acceptedPreviews: { ...state.acceptedPreviews } } : {}),
    drafts: state.drafts,
    checkedIds: [...state.checkedIds],
    selectedRelationIndices: [...state.selectedRelationIndices],
    mergedAwayIds: [...state.mergedAwayIds],
    mergedLabels: { ...state.mergedLabels },
    mergedEvidences: state.mergedEvidences,
    mergedConflicts: state.mergedConflicts,
    appliedIds: [...state.appliedIds],
    applyResult: state.applyResult,
    updatedAt: state.updatedAt,
  };
  const key = materialReviewJobKey(state.jobId, s);
  s.setItem(key, JSON.stringify(clean));
  saveMaterialReviewPointer(state.jobId, state.updatedAt, s);
}

export function saveMaterialReviewPointer(
  jobId: string,
  updatedAt = new Date().toISOString(),
  storage?: StorageLike | null,
): LastMaterialReviewPointer {
  const s = storage === undefined ? defaultStorage() : storage;
  if (!s) throw new Error('当前浏览器不支持本地存储');
  const pointer: LastMaterialReviewPointer = { jobId, updatedAt };
  s.setItem(materialReviewLastKey(s), JSON.stringify(pointer));
  return pointer;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value);
}

export function normalizeReviewDecision(value: unknown): ReviewDecision {
  return value === 'accepted' || value === 'rejected' ? value : 'pending';
}

export function loadMaterialReviewState(jobId: string, storage?: StorageLike | null): MaterialReviewStoredState | null {
  const s = storage === undefined ? defaultStorage() : storage;
  if (!s || !jobId) return null;
  try {
    const raw = s.getItem(materialReviewJobKey(jobId, s));
    if (!raw) return null;
    const parsed: unknown = JSON.parse(raw);
    if (!isRecord(parsed) || parsed.jobId !== jobId) return null;
    const decisions: Record<string, ReviewDecision> = {};
    if (isRecord(parsed.decisions)) {
      for (const [k, v] of Object.entries(parsed.decisions)) decisions[k] = normalizeReviewDecision(v);
    }
    return {
      jobId,
      decisions,
      ...(isRecord(parsed.acceptedPreviews) ? { acceptedPreviews: parsed.acceptedPreviews as Record<string, string> } : {}),
      drafts: isRecord(parsed.drafts) ? (parsed.drafts as Record<string, MaterialDraft>) : {},
      checkedIds: Array.isArray(parsed.checkedIds) ? parsed.checkedIds.map(String) : [],
      selectedRelationIndices: Array.isArray(parsed.selectedRelationIndices)
        ? parsed.selectedRelationIndices.map(Number).filter(Number.isFinite)
        : [],
      mergedAwayIds: Array.isArray(parsed.mergedAwayIds) ? parsed.mergedAwayIds.map(String) : [],
      mergedLabels: isRecord(parsed.mergedLabels) ? (parsed.mergedLabels as Record<string, string>) : {},
      mergedEvidences: isRecord(parsed.mergedEvidences) ? (parsed.mergedEvidences as Record<string, MaterialEvidence[]>) : {},
      mergedConflicts: isRecord(parsed.mergedConflicts) ? (parsed.mergedConflicts as Record<string, MergeConflictField[]>) : {},
      appliedIds: Array.isArray(parsed.appliedIds) ? parsed.appliedIds.map(String) : [],
      applyResult: isRecord(parsed.applyResult) ? (parsed.applyResult as unknown as MaterialApplyResponse) : null,
      updatedAt: typeof parsed.updatedAt === 'string' ? parsed.updatedAt : '',
    };
  } catch {
    return null;
  }
}

export function loadLastMaterialReview(storage?: StorageLike | null): LastMaterialReviewPointer | null {
  const s = storage === undefined ? defaultStorage() : storage;
  if (!s) return null;
  try {
    const raw = s.getItem(materialReviewLastKey(s));
    if (!raw) return null;
    const parsed: unknown = JSON.parse(raw);
    if (typeof parsed === 'string' && parsed) return { jobId: parsed, updatedAt: '' };
    if (isRecord(parsed) && typeof parsed.jobId === 'string' && parsed.jobId) {
      return { jobId: parsed.jobId, updatedAt: typeof parsed.updatedAt === 'string' ? parsed.updatedAt : '' };
    }
  } catch {
    return null;
  }
  return null;
}

export function initialReviewDecisions(candidates: MaterialCandidate[]): Record<string, ReviewDecision> {
  const out: Record<string, ReviewDecision> = {};
  for (const c of candidates) out[c.candidate_id] = 'pending';
  return out;
}

export function restoreReviewDecisions(
  candidates: MaterialCandidate[],
  saved?: Record<string, ReviewDecision> | null,
): Record<string, ReviewDecision> {
  const out = initialReviewDecisions(candidates);
  if (saved) {
    for (const id of Object.keys(out)) {
      if (id in saved) out[id] = normalizeReviewDecision(saved[id]);
    }
  }
  return out;
}

export function restoreMaterialDraft(cand: MaterialCandidate, saved?: MaterialDraft | null): MaterialDraft {
  const base = createMaterialDraft(cand);
  if (!saved) return base;
  return { ...base, ...saved, extra: { ...(saved.extra ?? {}) } };
}

export function acceptedIdsFromDecisions(decisions: Record<string, ReviewDecision>): string[] {
  return Object.keys(decisions).filter((id) => decisions[id] === 'accepted');
}

export function unappliedAcceptedIds(
  decisions: Record<string, ReviewDecision>,
  appliedIds: string[],
): string[] {
  const applied = new Set(appliedIds);
  return acceptedIdsFromDecisions(decisions).filter((id) => !applied.has(id));
}

export function withBatchDecision(
  decisions: Record<string, ReviewDecision>,
  ids: string[],
  value: ReviewDecision,
): Record<string, ReviewDecision> {
  const next = { ...decisions };
  for (const id of ids) next[id] = value;
  return next;
}

export function previewMapById(items: MaterialReviewItem[]): Record<string, MaterialReviewItem> {
  const map: Record<string, MaterialReviewItem> = {};
  for (const item of items) if (item?.candidate_id) map[item.candidate_id] = item;
  return map;
}

export function operationGroupKey(cand: MaterialCandidate, preview?: MaterialReviewItem | null): OperationGroupKey {
  const raw = preview?.operation || candidateOperation(cand);
  if (raw === 'choose' || raw === 'duplicate') return raw;
  if (raw === 'update') return 'update';
  if (raw === 'link') return 'link';
  return 'create';
}

export function groupReviewCandidatesByOperation(
  candidates: MaterialCandidate[],
  previewMap: Record<string, MaterialReviewItem>,
): Array<{ key: OperationGroupKey; label: string; items: MaterialCandidate[] }> {
  const keys: OperationGroupKey[] = ['create', 'update', 'link', 'choose', 'duplicate'];
  const buckets: Record<OperationGroupKey, MaterialCandidate[]> = { create: [], update: [], link: [], choose: [], duplicate: [] };
  for (const c of candidates) buckets[operationGroupKey(c, previewMap[c.candidate_id])].push(c);
  return keys
    .map((k) => ({ key: k, label: OPERATION_LABELS[k], items: buckets[k] }))
    .filter((g) => g.items.length > 0);
}

export function filterReviewCandidates(options: {
  candidates: MaterialCandidate[];
  decisions: Record<string, ReviewDecision>;
  decisionFilter: DecisionFilter;
  query: string;
  drafts: Record<string, MaterialDraft>;
  previewMap: Record<string, MaterialReviewItem>;
}): MaterialCandidate[] {
  const q = options.query.trim().toLowerCase();
  return options.candidates.filter((c) => {
    const cid = c.candidate_id;
    const decision = options.decisions[cid] ?? 'pending';
    if (options.decisionFilter !== 'all' && decision !== options.decisionFilter) return false;
    if (!q) return true;
    const preview = options.previewMap[cid];
    const haystack = [
      c.title,
      candidateTitle(c),
      options.drafts[cid]?.title ?? '',
      kindLabel(c.kind),
      cid,
      c.evidence_quote,
      preview?.target?.title ?? '',
      preview?.target?.id ?? '',
      ...((preview?.diff ?? []).map((d) => `${d.label} ${formatReviewValue(d.before, 200)} ${formatReviewValue(d.after, 200)}`)),
    ].join(' ').toLowerCase();
    return haystack.includes(q);
  });
}

export type BadgeVariant = 'ok' | 'warn' | 'danger' | 'info' | 'neutral' | 'primary';

export function aiAdviceBadge(
  cand: MaterialCandidate,
  preview?: MaterialReviewItem | null,
): { key: 'suggest' | 'review' | 'quarantine'; label: string; variant: BadgeVariant } {
  if (cand.status === 'rejected') return { key: 'quarantine', label: 'AI 隔离', variant: 'danger' };
  if (defaultCandidateSelected(cand) && preview?.can_apply !== false) {
    return { key: 'suggest', label: 'AI 建议', variant: 'ok' };
  }
  return { key: 'review', label: '需复核', variant: 'warn' };
}

export function formatReviewValue(value: unknown, maxLen = 80): string {
  let text = '';
  if (value === null || value === undefined || value === '') {
    text = '—';
  } else if (Array.isArray(value)) {
    if (!value.length) text = '—';
    else {
      const parts = value.slice(0, 3).map((v) => formatReviewValue(v, 30)).join('、');
      text = value.length > 3 ? `${parts} 等 ${value.length} 项` : parts;
    }
  } else if (typeof value === 'object') {
    text = JSON.stringify(value);
  } else {
    text = String(value);
  }
  const compact = text.replace(/\s+/g, ' ').trim();
  return compact.length > maxLen ? `${compact.slice(0, maxLen)}…` : compact;
}

export function formatFullReviewValue(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—';
  if (Array.isArray(value)) {
    return value.length ? value.map((v) => formatFullReviewValue(v)).join('\n') : '—';
  }
  if (typeof value === 'object') return JSON.stringify(value, null, 2);
  return String(value);
}

export interface CompactSummaryLine {
  key: string;
  isDiff: boolean;
  label: string;
  before?: string;
  after?: string;
  text?: string;
}

export function compactSummaryLines(
  cand: MaterialCandidate,
  draft: MaterialDraft | undefined,
  preview?: MaterialReviewItem | null,
): CompactSummaryLine[] {
  const diff = Array.isArray(preview?.diff) ? preview.diff : [];
  if (diff.length && operationGroupKey(cand, preview) === 'update') {
    return diff.slice(0, 2).map((d, idx) => ({
      key: `${d.field}-${idx}`,
      isDiff: true,
      label: d.label || d.field,
      before: formatReviewValue(d.before, 36),
      after: formatReviewValue(d.after, 36),
    }));
  }
  const lines: CompactSummaryLine[] = [];
  const content = draft ?? createMaterialDraft(cand);
  function proposed(fields: string[], fallback: string) {
    const change = diff.find(d => fields.includes(d.field));
    return String(change ? change.after ?? '' : fallback).trim();
  }
  const desc = proposed(['detail', 'description', 'statement', 'desc'], content.description).replace(/\s+/g, ' ');
  if (desc && desc !== content.title) {
    lines.push({ key: 'desc', isDiff: false, label: '', text: desc.length > 90 ? `${desc.slice(0, 90)}…` : desc });
  }
  const owner = proposed(['owner'], content.owner);
  const due = proposed(['due_date', 'due'], content.due_date);
  if (owner || due) {
    lines.push({
      key: 'meta',
      isDiff: false,
      label: '',
      text: [owner ? `负责人 ${owner}` : '', due ? `截止 ${due}` : ''].filter(Boolean).join(' · '),
    });
  }
  return lines;
}

export function relationEndpointMatches(ref: unknown, candidateId: string): boolean {
  const s = String(ref ?? '');
  return s === candidateId || s === `candidate:${candidateId}`;
}

export function relationsForCandidate<R extends { src?: string; dst?: string }>(candidateId: string, relations: R[]): R[] {
  return relations.filter((r) => relationEndpointMatches(r.src, candidateId) || relationEndpointMatches(r.dst, candidateId));
}

export function issueSeverityLabel(severity: string): string {
  if (severity === 'error' || severity === 'high') return '错误';
  if (severity === 'info' || severity === 'low') return '提示';
  return '警告';
}

export function duplicateSummary(item: unknown): string {
  if (isRecord(item)) {
    const title = item.title ?? item.name ?? item.message ?? item.label;
    if (title !== undefined) return formatReviewValue(title, 200);
    return formatReviewValue(item, 200);
  }
  return formatReviewValue(item, 200);
}

export function candidateDecisionBadges(cand: MaterialCandidate): string[] {
  const tags: string[] = [];
  if (isInferredCandidate(cand)) tags.push(cand.kind === 'risk' ? '推断风险' : '推断');
  if (isConflictCandidate(cand)) tags.push('冲突');
  if (cand.change_type !== 'progress' && isCompletedProgressCandidate(cand)) tags.push('已完成进展');
  return tags;
}

export function draftDiffersFromCandidate(cand: MaterialCandidate, draft?: MaterialDraft | null): boolean {
  if (!draft) return false;
  const base = createMaterialDraft(cand);
  return JSON.stringify({ ...draft, extra: draft.extra ?? {} }) !== JSON.stringify({ ...base, extra: base.extra ?? {} });
}

function relationKey(r: MaterialApplyResult): string {
  return `${r.src ?? ''}|${r.dst ?? ''}|${r.type ?? r.relation_type ?? ''}|${r.link_kind ?? ''}|${r.kind ?? ''}`;
}

export function mergeApplyResponses(prev: MaterialApplyResponse | null, next: MaterialApplyResponse): MaterialApplyResponse {
  if (!prev || prev.job_id !== next.job_id) return next;
  const entityMap = new Map<string, MaterialApplyResult>();
  for (const r of prev.results ?? []) {
    if (isRelationResult(r)) continue;
    entityMap.set(r.candidate_id ?? `id:${String(r.id ?? '')}`, r);
  }
  const prevRelMap = new Map<string, MaterialApplyResult>();
  const collectPrevRelations = (list?: MaterialApplyResult[]) => {
    for (const r of list ?? []) prevRelMap.set(relationKey(r), r);
  };
  collectPrevRelations(prev.relation_results);
  collectPrevRelations(prev.relations);
  for (const r of prev.results ?? []) if (isRelationResult(r)) prevRelMap.set(relationKey(r), r);

  const nextRelMap = new Map<string, MaterialApplyResult>();
  const collectNextRelations = (list?: MaterialApplyResult[]) => {
    for (const r of list ?? []) nextRelMap.set(relationKey(r), r);
  };
  collectNextRelations(next.relation_results);
  collectNextRelations(next.relations);
  for (const r of next.results ?? []) if (isRelationResult(r)) nextRelMap.set(relationKey(r), r);

  for (const r of next.results ?? []) {
    if (isRelationResult(r)) continue;
    entityMap.set(r.candidate_id ?? `id:${String(r.id ?? '')}`, r);
  }
  for (const [k, v] of nextRelMap) prevRelMap.set(k, v);

  const entityResults = Array.from(entityMap.values());
  const relationResults = Array.from(prevRelMap.values());
  return {
    ...next,
    results: entityResults,
    relation_results: relationResults,
    relations: undefined,
    applied_count: entityResults.filter((r) => r.status === 'applied').length,
    failed_count: entityResults.filter((r) => r.status !== 'applied').length,
    relation_applied_count: relationResults.filter((r) => r.status === 'applied').length,
    relation_failed_count: relationResults.filter((r) => r.status !== 'applied').length,
  };
}

export function evidencesForDisplay(cand: MaterialCandidate, mergedEvidences: Record<string, MaterialEvidence[]>): MaterialEvidence[] {
  return mergedEvidences[cand.candidate_id] ?? candidateEvidenceList(cand);
}

export function previewRelationsForCandidate(
  candidateId: string,
  relations: MaterialReviewRelation[],
): MaterialReviewRelation[] {
  return relationsForCandidate(candidateId, relations);
}

const jobLabels: Record<string, string> = {
  queued: '排队中', pending: '等待中', running: '分析中', paused_budget: '预算暂停',
  succeeded: '已完成', done: '已完成', failed: '失败', cancelled: '已取消',
};
export function jobLabel(status: string) { return jobLabels[status] ?? status; }

const agendaLabels: Record<string, string> = { decide: '决策', report: '汇报', communicate: '沟通' };

export function reviewType(c: MaterialCandidate, draft?: MaterialDraft | null): string {
  if (draft?.extra.progress_note != null || (!draft?.extra.operation && (c.change_type === 'progress' || isProgressClue(c)))) return '进展';
  if (c.kind === 'agenda') return agendaLabels[String(draft?.agenda_type || c.data?.agenda_type || c.data?.type)] ?? '事项';
  if (c.kind === 'task') return '工作';
  if (c.kind === 'requirement') return '需求';
  if (c.kind === 'risk') return '风险';
  return '待定';
}

export function isProgressClue(candidate: MaterialCandidate) {
  return candidate.progress_only || candidate.fact_role === 'completed_progress'
    || candidate.reason_codes?.includes('completed_progress_filtered');
}
