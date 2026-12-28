import type {
  MaterialApplyResponse,
  MaterialApplyResult,
  MaterialCandidate,
  MaterialDedupInfo,
  MaterialEnrichInfo,
  MaterialEvidence,
  MaterialRelation,
  MaterialRelevanceInfo,
  MaterialSourceItem,
  MaterialTriage,
} from '../../api/ai';

export interface EvidenceRange {
  start: number;
  end: number;
  quote: string;
}

export function resolveEvidenceRange(
  text: string,
  quote: string,
  start?: number | null,
  end?: number | null,
): EvidenceRange | null {
  if (!text || !quote) return null;
  if (
    typeof start === 'number' && typeof end === 'number'
    && start >= 0 && end > start && end <= text.length
  ) {
    // Python records Unicode code points. Browser selections use UTF-16 offsets.
    if (/[\uD800-\uDBFF]/.test(text.slice(0, end))) {
      const points = Array.from(text);
      const utfStart = points.slice(0, start).join('').length;
      const utfEnd = utfStart + points.slice(start, end).join('').length;
      if (text.slice(utfStart, utfEnd) === quote) return { start: utfStart, end: utfEnd, quote };
    }
    if (text.slice(start, end) === quote) return { start, end, quote };
    const slice = text.slice(start, end);
    if (slice.trim() === quote.trim() && slice.length === quote.length) return { start, end, quote };
  }
  const direct = text.indexOf(quote);
  if (direct >= 0) return { start: direct, end: direct + quote.length, quote };
  const compactQuote = quote.replace(/\s+/g, '');
  if (!compactQuote) return null;
  const map: number[] = [];
  let norm = '';
  for (let i = 0; i < text.length; i += 1) {
    if (!/\s/.test(text[i])) {
      norm += text[i];
      map.push(i);
    }
  }
  const pos = norm.indexOf(compactQuote);
  if (pos < 0 || !map.length) return null;
  const realStart = map[pos];
  const realEnd = map[Math.min(map.length - 1, pos + compactQuote.length - 1)] + 1;
  return { start: realStart, end: realEnd, quote: text.slice(realStart, realEnd) };
}

export interface HighlightSegment {
  key: string;
  text: string;
  active: boolean;
  highlighted: boolean;
}

export function buildHighlightSegments(
  text: string,
  ranges: Array<{ start: number; end: number; active?: boolean }>,
): HighlightSegment[] {
  if (!text) return [];
  const clean = ranges
    .filter((r) => Number.isFinite(r.start) && Number.isFinite(r.end) && r.start >= 0 && r.end > r.start && r.start < text.length)
    .map((r) => ({ start: r.start, end: Math.min(text.length, r.end), active: Boolean(r.active) }));
  if (!clean.length) return [{ key: 't-0-end', text, active: false, highlighted: false }];
  const bounds = new Set<number>([0, text.length]);
  for (const r of clean) {
    bounds.add(r.start);
    bounds.add(r.end);
  }
  const sorted = Array.from(bounds).sort((a, b) => a - b);
  const out: HighlightSegment[] = [];
  for (let i = 0; i < sorted.length - 1; i += 1) {
    const start = sorted[i];
    const end = sorted[i + 1];
    if (end <= start) continue;
    const covering = clean.filter((r) => r.start < end && r.end > start);
    const highlighted = covering.length > 0;
    const active = covering.some((r) => r.active);
    const last = out[out.length - 1];
    if (last && last.active === active && last.highlighted === highlighted) {
      last.text += text.slice(start, end);
    } else {
      out.push({
        key: `seg-${start}-${end}`,
        text: text.slice(start, end),
        active,
        highlighted,
      });
    }
  }
  return out;
}

export function candidateQuote(cand: MaterialCandidate): string {
  return cand.evidence_quote || cand.evidences?.[0]?.quote || '';
}

export function candidateEvidenceList(cand: MaterialCandidate): MaterialEvidence[] {
  const list: MaterialEvidence[] = [];
  const seen = new Set<string>();
  const push = (ev: MaterialEvidence) => {
    if (!ev || typeof ev.quote !== 'string' || !ev.quote.trim()) return;
    const key = `${ev.evidence_id ?? ''}|${ev.start ?? ''}|${ev.end ?? ''}|${ev.quote}`;
    if (seen.has(key)) return;
    seen.add(key);
    list.push(ev);
  };
  if (Array.isArray(cand.evidences)) {
    for (const ev of cand.evidences) push(ev);
  }
  if (!list.length && cand.evidence_quote) {
    push({ quote: cand.evidence_quote, start: cand.evidence_start ?? null, end: cand.evidence_end ?? null });
  }
  return list;
}

export function candidateTitle(cand: MaterialCandidate): string {
  return String(cand.data?.title ?? cand.title ?? '');
}

function str(value: unknown): string {
  if (value === null || value === undefined) return '';
  if (typeof value === 'string') return value;
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  return '';
}

export const KIND_LABELS: Record<string, string> = {
  requirement: '需求',
  task: '工作项',
  risk: '风险',
  agenda: '事项',
};

export const MERGE_FIELD_LABELS: Record<string, string> = {
  title: '标题', detail: '详情', desc: '风险描述', action: '应对措施', due: '截止日期', statement: '需求陈述',
  owner: '负责人',
  due_date: '截止日期',
  status: '状态',
  requester: '提出人',
  proposed_at: '提出日期',
  review_date: '复核日期',
  agenda_type: '事项类型',
  priority: '优先级',
  target_requirement_id: '目标需求',
};

export function kindLabel(kind: string | null | undefined): string {
  return KIND_LABELS[kind ?? ''] ?? '待定';
}

export function candidateOperation(cand: MaterialCandidate): string {
  return str(cand.operation ?? cand.data?.operation) || 'create';
}

export function candidateOrigin(cand: MaterialCandidate): string {
  return str(cand.origin ?? cand.data?.origin) || 'explicit';
}

export function isInferredCandidate(cand: MaterialCandidate): boolean {
  return candidateOrigin(cand) === 'inferred';
}

export function isCompletedProgressCandidate(cand: MaterialCandidate): boolean {
  const role = str(cand.fact_role ?? cand.data?.fact_role);
  if (role === 'completed_progress') return true;
  const codes = [
    ...(Array.isArray(cand.reason_codes) ? cand.reason_codes : []),
    ...(Array.isArray(cand.reasons) ? cand.reasons.map((r) => r.code) : []),
  ];
  return codes.some((code) => str(code) === 'completed_progress_filtered' || str(code) === 'completed_progress');
}

export function isConflictCandidate(cand: MaterialCandidate): boolean {
  const raw = cand as Record<string, unknown>;
  const cf = raw.conflict_fields ?? cand.data?.conflict_fields;
  if (Array.isArray(cf) && cf.length > 0) return true;
  if (raw.is_conflict === true || raw.conflict === true || cand.data?.conflict === true || cand.data?.is_conflict === true) return true;
  if (raw.precheck_status === 'conflict' || cand.data?.precheck_status === 'conflict') return true;
  if (str(raw.relation_type ?? cand.data?.relation_type) === 'conflicts_with') return true;
  const cw = raw.conflicts_with ?? cand.data?.conflicts_with;
  if (Array.isArray(cw) && cw.length > 0) return true;
  if (typeof cw === 'string' && cw.trim()) return true;
  const codes = [
    ...(Array.isArray(cand.reason_codes) ? cand.reason_codes : []),
    ...(Array.isArray(cand.reasons) ? cand.reasons.map((r) => r.code) : []),
    ...(Array.isArray(raw.review_reasons) ? (raw.review_reasons as unknown[]).map((r) => str(r)) : []),
  ];
  return codes.some((code) => str(code).toLowerCase().includes('conflict'));
}

export function defaultCandidateSelected(cand: MaterialCandidate): boolean {
  if (cand.status !== 'accepted') return false;
  if (isInferredCandidate(cand)) return false;
  if (isCompletedProgressCandidate(cand)) return false;
  if (cand.kind === 'requirement' && candidateOperation(cand) === 'update') return false;
  if (isConflictCandidate(cand)) return false;
  return true;
}

export type CandidateGroupKey = 'acceptable' | 'completed' | 'inferred' | 'conflict' | 'other';

export const CANDIDATE_GROUP_LABELS: Record<CandidateGroupKey, string> = {
  acceptable: '可接受候选',
  completed: '已完成进展',
  inferred: '推断风险',
  conflict: '冲突候选',
  other: '需确认候选',
};

export function candidateGroupKey(cand: MaterialCandidate): CandidateGroupKey {
  if (isCompletedProgressCandidate(cand)) return 'completed';
  if (isInferredCandidate(cand)) return 'inferred';
  if (isConflictCandidate(cand)) return 'conflict';
  if (cand.status === 'accepted' && defaultCandidateSelected(cand)) return 'acceptable';
  return 'other';
}

export function groupCandidatesForDisplay(
  candidates: MaterialCandidate[],
): Array<{ key: CandidateGroupKey; label: string; items: MaterialCandidate[] }> {
  const order: CandidateGroupKey[] = ['acceptable', 'completed', 'inferred', 'conflict', 'other'];
  const buckets = new Map<CandidateGroupKey, MaterialCandidate[]>(order.map((k) => [k, []]));
  for (const c of candidates) buckets.get(candidateGroupKey(c))?.push(c);
  return order
    .map((k) => ({ key: k, label: CANDIDATE_GROUP_LABELS[k], items: buckets.get(k) ?? [] }))
    .filter((g) => g.items.length > 0);
}

export function highTrustAcceptedCandidates(candidates: MaterialCandidate[]): MaterialCandidate[] {
  return candidates.filter(defaultCandidateSelected);
}

export function initialSelectedIds(candidates: MaterialCandidate[]): string[] {
  return candidates.filter(defaultCandidateSelected).map((c) => c.candidate_id);
}

export interface MaterialDraft {
  title: string;
  module_id: string;
  stage_id: string;
  description: string;
  owner: string;
  due_date: string;
  status: string;
  requester: string;
  proposed_at: string;
  acceptance_criteria: string;
  open_questions: string;
  target_requirement_id: string;
  user_story: string;
  event: string;
  cause: string;
  impact: string;
  trigger: string;
  mitigation: string;
  review_date: string;
  agenda_type: string;
  extra: Record<string, unknown>;
}

function joinListValue(value: unknown): string {
  if (Array.isArray(value)) return value.map((v) => str(v).trim()).filter(Boolean).join('\n');
  return str(value);
}

export function splitLines(text: string): string[] {
  return text.split('\n').map((line) => line.trim()).filter(Boolean);
}

export function createMaterialDraft(cand: MaterialCandidate): MaterialDraft {
  const d = cand.data ?? {};
  const kind = cand.kind ?? '';
  const rawDesc = kind === 'requirement'
    ? (d.statement ?? d.description ?? d.detail)
    : kind === 'risk'
      ? (d.desc ?? d.description ?? d.event)
      : (d.detail ?? d.desc ?? d.description);
  const defaultStatus = kind === 'task' ? 'todo' : kind === 'risk' || kind === 'agenda' ? 'open' : '';
  return {
    title: candidateTitle(cand),
    module_id: d.module_id ? String(d.module_id) : '',
    stage_id: d.stage_id ? String(d.stage_id) : '',
    description: str(rawDesc),
    owner: str(d.owner),
    due_date: str(d.due_date ?? d.due),
    status: str(d.status) || defaultStatus,
    requester: str(d.requester),
    proposed_at: str(d.proposed_at),
    acceptance_criteria: joinListValue(d.acceptance_criteria),
    open_questions: joinListValue(d.open_questions),
    target_requirement_id: str(d.target_requirement_id ?? d.requirement_id ?? (kind === 'requirement' && candidateOperation(cand) === 'update' ? d.id : '')),
    user_story: str(d.user_story),
    event: str(d.event),
    cause: str(d.cause),
    impact: str(d.impact),
    trigger: str(d.trigger),
    mitigation: str(d.mitigation ?? (cand.layer ? d.action : undefined)),
    review_date: str(d.review_date),
    agenda_type: str(d.agenda_type ?? d.type),
    extra: cand.change_type === 'progress'
      ? { operation: 'update', progress_note: d.progress_note, progress_date: d.progress_date ?? '' }
      : {},
  };
}

export function overridesForDraft(cand: MaterialCandidate, draft: MaterialDraft): Record<string, unknown> {
  const kind = cand.kind ?? '';
  const base = createMaterialDraft(cand);
  const out: Record<string, unknown> = { ...draft.extra };
  delete out.module_id;
  delete out.stage_id;
  const title = draft.title.trim();
  if (title) out.title = title;
  const desc = draft.description.trim();
  if (desc) {
    if (kind === 'requirement') out.statement = desc;
    else if (kind === 'risk') out.desc = desc;
    else out.detail = desc;
  }
  if ((kind === 'task' || kind === 'risk') && draft.owner.trim()) out.owner = draft.owner.trim();
  if (draft.due_date.trim()) {
    if (kind === 'task') out.due_date = draft.due_date.trim();
    else if (kind === 'risk') out.due = draft.due_date.trim();
  }
  if (draft.status && (kind !== 'requirement' || draft.status !== base.status || Boolean(cand.data?.status))) {
    out.status = draft.status;
  }
  if (kind === 'requirement') {
    if (draft.requester.trim() || base.requester.trim()) out.requester = draft.requester.trim();
    if (draft.proposed_at.trim()) out.proposed_at = draft.proposed_at.trim();
    if (draft.acceptance_criteria.trim() || draft.acceptance_criteria !== base.acceptance_criteria) {
      out.acceptance_criteria = splitLines(draft.acceptance_criteria);
    }
    if (draft.open_questions.trim() || draft.open_questions !== base.open_questions) {
      out.open_questions = splitLines(draft.open_questions);
    }
    if (draft.target_requirement_id.trim() || candidateOperation(cand) !== 'create') {
      out.target_requirement_id = draft.target_requirement_id.trim();
    }
    if (draft.user_story.trim()) out.user_story = draft.user_story.trim();
  }
  if (kind === 'risk') {
    for (const key of ['event', 'cause', 'impact', 'trigger', 'mitigation'] as const) {
      const val = draft[key].trim();
      if (val) out[key] = val;
    }
    if (draft.review_date.trim()) out.review_date = draft.review_date.trim();
  }
  if (kind === 'agenda' && draft.agenda_type.trim()) out.agenda_type = draft.agenda_type.trim();
  return out;
}

export interface MergeConflictField {
  field: string;
  values: string[];
}

export interface MergeCandidatesResult {
  overrides: Record<string, unknown>;
  removedIds: string[];
  evidences: MaterialEvidence[];
  conflicts: MergeConflictField[];
}

const CONFLICT_FIELDS = [
  'owner', 'due_date', 'status', 'requester', 'proposed_at', 'review_date', 'agenda_type', 'priority', 'target_requirement_id',
] as const;

export function mergeFieldLabel(field: string): string {
  return MERGE_FIELD_LABELS[field] ?? field;
}

function conflictValueFor(cand: MaterialCandidate, field: string): string {
  const d = cand.data ?? {};
  if (field === 'due_date') return str(d.due_date ?? d.due).trim();
  if (field === 'status') return str(d.status).trim();
  if (field === 'agenda_type') return str(d.agenda_type ?? d.type).trim();
  return str(d[field]).trim();
}

export function mergeMaterialCandidates(
  candidates: MaterialCandidate[],
  primaryId: string,
  memberIds: string[],
): MergeCandidatesResult {
  const members = candidates.filter((c) => memberIds.includes(c.candidate_id));
  const primary = candidates.find((c) => c.candidate_id === primaryId) ?? members[0];
  if (!primary) return { overrides: {}, removedIds: [], evidences: [], conflicts: [] };
  const kind = primary.kind ?? '';
  const overrides: Record<string, unknown> = {
    title: candidateTitle(primary),
  };
  const detailKey = kind === 'requirement' ? 'statement' : kind === 'risk' ? 'desc' : 'detail';
  const details = members
    .map((m) => str(
      m.data?.statement ?? m.data?.detail ?? m.data?.desc ?? m.data?.description ?? m.evidence_quote,
    ).trim())
    .filter(Boolean);
  const uniqueDetails = Array.from(new Set(details));
  if (uniqueDetails.length) overrides[detailKey] = uniqueDetails.join('\n');

  if (kind === 'requirement') {
    const ac = new Set<string>();
    for (const m of members) {
      const list = Array.isArray(m.data?.acceptance_criteria) ? m.data?.acceptance_criteria : [];
      for (const item of list) {
        const s = str(item).trim();
        if (s) ac.add(s);
      }
    }
    if (ac.size) overrides.acceptance_criteria = Array.from(ac);
  }

  const conflicts: MergeConflictField[] = [];
  for (const field of CONFLICT_FIELDS) {
    const vals = Array.from(new Set(members.map((m) => conflictValueFor(m, field)).filter(Boolean)));
    if (vals.length > 1) conflicts.push({ field, values: vals });
  }

  const evidences: MaterialEvidence[] = [];
  const seenEv = new Set<string>();
  for (const m of members) {
    for (const ev of candidateEvidenceList(m)) {
      const key = `${ev.evidence_id ?? ''}|${ev.start ?? ''}|${ev.end ?? ''}|${ev.quote}`;
      if (seenEv.has(key)) continue;
      seenEv.add(key);
      evidences.push(ev);
    }
  }

  const removedIds = members.map((m) => m.candidate_id).filter((id) => id !== primary.candidate_id);
  return { overrides, removedIds, evidences, conflicts };
}

export const RELATION_TYPE_LABELS: Record<string, string> = {
  realizes: '实现',
  depends: '依赖',
  depends_on: '依赖',
  affects: '影响',
  mitigates: '缓解',
  conflicts_with: '冲突',
  related: '关联',
  progress: '进展',
  next: '后续',
  contains: '包含',
  evolves: '演进',
  replaces: '替换',
  duplicate: '重复',
};

export function relationTypeLabel(type: string | null | undefined): string {
  return RELATION_TYPE_LABELS[type ?? ''] ?? (type || '关系');
}

export type RelationEndpointInfo =
  | { kind: 'candidate'; candidateId: string; label: string; refText: string }
  | { kind: 'record'; targetKind: string; targetId: string; label: string; refText: string }
  | { kind: 'unknown'; label: string; refText: string };

export function parseRelationEndpoint(ref: unknown, candidates: MaterialCandidate[]): RelationEndpointInfo {
  const s = str(ref).trim();
  if (!s) return { kind: 'unknown', label: '（空端点）', refText: '' };
  const rawId = s.startsWith('candidate:') ? s.slice('candidate:'.length) : s;
  const cand = candidates.find((c) => c.candidate_id === rawId);
  if (cand) {
    const title = candidateTitle(cand);
    const kl = kindLabel(cand.kind);
    return { kind: 'candidate', candidateId: cand.candidate_id, label: title ? `${title}（${kl}）` : kl, refText: s };
  }
  if (s.includes(':')) {
    const [prefix, ...rest] = s.split(':');
    const tail = rest.join(':').trim();
    const pk = prefix.trim().toLowerCase();
    if (KIND_LABELS[pk] && tail) {
      const numPrefix = pk === 'requirement' ? '' : '#';
      return { kind: 'record', targetKind: pk, targetId: tail, label: `已有${KIND_LABELS[pk]} ${numPrefix}${tail}`, refText: s };
    }
  }
  return { kind: 'unknown', label: s, refText: s };
}

export function relationSelectable(
  rel: MaterialRelation,
  candidates: MaterialCandidate[],
  selectedIds: string[],
): { selectable: boolean; reason: string } {
  const a = parseRelationEndpoint(rel.src, candidates);
  const b = parseRelationEndpoint(rel.dst, candidates);
  if (a.kind === 'unknown' || b.kind === 'unknown') return { selectable: false, reason: '端点无法识别' };
  const candIds = [a.kind === 'candidate' ? a.candidateId : '', b.kind === 'candidate' ? b.candidateId : ''].filter(Boolean);
  const unselected = candIds.filter((id) => !selectedIds.includes(id));
  if (unselected.length) return { selectable: false, reason: '需先勾选两端候选' };
  return { selectable: true, reason: '' };
}

export function selectedRelationObjects(
  relations: MaterialRelation[],
  selectedIndices: number[],
  candidates: MaterialCandidate[],
  selectedIds: string[],
): MaterialRelation[] {
  return relations.filter((rel, idx) =>
    selectedIndices.includes(idx) && relationSelectable(rel, candidates, selectedIds).selectable);
}

export function pruneRelationIndices(
  relations: MaterialRelation[],
  selectedIndices: number[],
  candidates: MaterialCandidate[],
  selectedIds: string[],
): number[] {
  return selectedIndices.filter((idx) => {
    const rel = relations[idx];
    return Boolean(rel) && relationSelectable(rel, candidates, selectedIds).selectable;
  });
}

export function relationEvidenceInfo(rel: MaterialRelation, candidates: MaterialCandidate[]): { evidenceId: string; quote: string } {
  const eid = str(rel.evidence_id);
  if (typeof rel.evidence === 'string' && rel.evidence.trim()) return { evidenceId: eid, quote: rel.evidence.trim() };
  if (rel.evidence && typeof rel.evidence === 'object' && typeof rel.evidence.quote === 'string' && rel.evidence.quote.trim()) {
    return { evidenceId: eid, quote: rel.evidence.quote };
  }
  if (eid) {
    for (const c of candidates) {
      for (const ev of candidateEvidenceList(c)) {
        if (ev.evidence_id !== undefined && String(ev.evidence_id) === eid) return { evidenceId: eid, quote: ev.quote };
      }
    }
  }
  return { evidenceId: eid, quote: '' };
}

export function relationEvidenceDisplay(
  rel: MaterialRelation,
  candidates: MaterialCandidate[],
): { label: string; quote: string; technical: string } {
  const info = relationEvidenceInfo(rel, candidates);
  let label = '出处';
  for (const c of candidates) {
    const evs = candidateEvidenceList(c);
    const idx = evs.findIndex((ev) => ev.evidence_id !== undefined && info.evidenceId && String(ev.evidence_id) === info.evidenceId);
    if (idx >= 0) {
      label = `出处 ${idx + 1}`;
      break;
    }
  }
  return {
    label,
    quote: info.quote,
    technical: info.evidenceId ? `${info.evidenceId}${info.quote ? ` · ${info.quote}` : ''}` : info.quote,
  };
}

export function isRelationResult(r: MaterialApplyResult): boolean {
  if (r.kind === 'relation' || Boolean(r.relation_type) || Boolean(r.link_kind) || (r.relation && typeof r.relation === 'object')) return true;
  return Boolean((r.type && RELATION_TYPE_LABELS[r.type]) || (r.kind && RELATION_TYPE_LABELS[r.kind]));
}

function formatEndpointShort(value: unknown): string {
  const s = str(value);
  if (s.includes(':')) {
    const [prefix, ...rest] = s.split(':');
    const tail = rest.join(':');
    if (KIND_LABELS[prefix]) return `${KIND_LABELS[prefix]} ${prefix === 'requirement' ? '' : '#'}${tail}`;
  }
  return s || '—';
}

export function relationResultText(r: MaterialApplyResult): string {
  const rel = (r.relation && typeof r.relation === 'object' ? r.relation : {}) as Record<string, unknown>;
  const type = str(r.relation_type ?? r.type ?? rel.type ?? (RELATION_TYPE_LABELS[r.kind ?? ''] ? r.kind : ''));
  const typeLabel = relationTypeLabel(type);
  let from: unknown = r.src ?? r.from_id ?? r.source_id ?? rel.src ?? rel.from;
  let to: unknown = r.dst ?? r.to_id ?? r.target_id ?? rel.dst ?? rel.to;
  if (r.target_kind && r.target_id !== undefined && r.requirement_id) {
    from = `${r.target_kind}:${r.target_id}`;
    to = `requirement:${r.requirement_id}`;
  }
  const ends = (from !== undefined || to !== undefined) ? `：${formatEndpointShort(from)} → ${formatEndpointShort(to)}` : '';
  return `${typeLabel}${ends}`;
}

export interface ApplyReceiptRow {
  key: string;
  candidate_id?: string;
  status: string;
  kind?: string;
  id?: number | string;
  label: string;
  isRelation: boolean;
  relationText?: string;
  isRequirement: boolean;
  numericId?: number;
  reqId?: string;
  overridden_check?: boolean;
  error?: string;
}

function toReceiptRow(r: MaterialApplyResult, idx: number): ApplyReceiptRow {
  const relation = isRelationResult(r);
  const numericId = r.id !== undefined && r.id !== null && r.id !== '' && Number.isFinite(Number(r.id)) ? Number(r.id) : undefined;
  const isRequirement = !relation && (r.kind === 'requirement' || (typeof r.id === 'string' && numericId === undefined));
  let label = '';
  if (relation) label = relationResultText(r);
  else if (isRequirement) label = r.id !== undefined && r.id !== null ? `需求 ${String(r.id)}` : '需求已写入';
  else if (numericId !== undefined) label = `记录 #${numericId}`;
  else label = r.id !== undefined && r.id !== null ? `编号 ${String(r.id)}` : '已写入';
  return {
    key: `${r.candidate_id ?? 'rel'}-${idx}-${String(r.id ?? r.relation_id ?? r.link_id ?? '')}`,
    candidate_id: r.candidate_id,
    status: r.status,
    kind: r.kind,
    id: r.id,
    label,
    isRelation: relation,
    relationText: relation ? relationResultText(r) : undefined,
    isRequirement,
    numericId: relation ? undefined : numericId,
    reqId: isRequirement && r.id !== undefined && r.id !== null ? String(r.id) : undefined,
    overridden_check: r.overridden_check,
    error: r.error,
  };
}

export function buildApplyReceiptRows(res: MaterialApplyResponse): ApplyReceiptRow[] {
  const baseResults = Array.isArray(res.results) ? res.results : [];
  const rows = baseResults.map(toReceiptRow);
  const dedupeKey = (row: ApplyReceiptRow) => `${row.label}|${row.status}|${row.error ?? ''}`;
  const seenRel = new Set(rows.filter((r) => r.isRelation).map(dedupeKey));
  const extraRaw: MaterialApplyResult[] = [
    ...(Array.isArray(res.relation_results) ? res.relation_results : []),
    ...(Array.isArray(res.relations) ? (res.relations as MaterialApplyResult[]) : []),
  ];
  extraRaw.forEach((rel, idx) => {
    const normalized = rel.kind || rel.relation_type || rel.link_kind ? rel : { ...rel, kind: 'relation' };
    const row = toReceiptRow(normalized, baseResults.length + idx);
    const key = dedupeKey(row);
    if (seenRel.has(key)) return;
    seenRel.add(key);
    rows.push(row);
  });
  return rows;
}

export function sourceItemEvidences(item: MaterialSourceItem): MaterialEvidence[] {
  const raw = Array.isArray(item.evidences) && item.evidences.length ? item.evidences : [];
  const out: MaterialEvidence[] = [];
  const seen = new Set<string>();
  for (const ev of raw) {
    if (!ev || typeof ev.quote !== 'string' || !ev.quote.trim()) continue;
    const start = ev.start ?? ev.start_offset ?? null;
    const end = ev.end ?? ev.end_offset ?? null;
    const key = `${ev.evidence_id ?? ''}|${start}|${end}|${ev.quote}`;
    if (seen.has(key)) continue;
    seen.add(key);
    out.push({ ...ev, start, end });
  }
  if (!out.length) {
    const snap = item.candidate_snapshot ?? item.candidate;
    if (snap) return candidateEvidenceList(snap);
  }
  return out;
}

export function sourceItemText(item: MaterialSourceItem, fallback = ''): string {
  return item.source_text || item.document?.source_text || fallback || '';
}

export function sourceSnapshotRows(item: MaterialSourceItem): Array<{ label: string; value: string }> {
  const snap = item.candidate_snapshot ?? item.candidate;
  const d = snap?.data ?? {};
  const rows: Array<{ label: string; value: string }> = [];
  const add = (label: string, value: string) => { if (value.trim()) rows.push({ label, value }); };
  add('标题', str(d.title ?? snap?.title));
  add('陈述/描述', str(d.statement ?? d.detail ?? d.desc ?? d.description));
  add('负责人', str(d.owner));
  add('截止日期', str(d.due_date ?? d.due));
  add('提出人', str(d.requester));
  add('提出日期', str(d.proposed_at));
  add('验收标准', joinListValue(d.acceptance_criteria).replace(/\n/g, '；'));
  add('风险事件', str(d.event));
  add('应对措施', str(d.mitigation ?? d.action));
  return rows.slice(0, 8);
}

export const DOCUMENT_TYPE_OPTIONS: Array<{ value: string; label: string }> = [
  { value: '', label: '自动识别' },
  { value: 'requirement', label: '需求' },
  { value: 'advance', label: '推进' },
  { value: 'progress', label: '进度' },
  { value: 'bid', label: '述标' },
  { value: 'knowledge_sharing', label: '知识分享' },
  { value: 'general', label: '通用' },
];

const DOC_TYPE_LABEL_FALLBACK: Record<string, string> = Object.fromEntries(
  DOCUMENT_TYPE_OPTIONS.filter((o) => o.value).map((o) => [o.value, o.label]),
);

export interface MaterialJobV5SummarySource {
  result?: {
    triage?: MaterialTriage | null;
    relevance?: MaterialRelevanceInfo | null;
    dedup?: MaterialDedupInfo | null;
    enrich?: MaterialEnrichInfo | null;
    document_summary?: string;
    stats?: Record<string, unknown>;
    extraction_mode?: string;
  } | null;
  triage?: MaterialTriage | null;
  relevance?: MaterialRelevanceInfo | null;
  dedup?: MaterialDedupInfo | null;
  enrich?: MaterialEnrichInfo | null;
  document_summary?: string;
  stats?: Record<string, unknown>;
  usage?: { tokens?: number; cost_yuan?: number } | null;
}

export function materialTriageView(src: MaterialJobV5SummarySource | null | undefined) {
  const triage = src?.triage ?? src?.result?.triage ?? null;
  const code = str(triage?.document_type);
  const summary = str(triage?.document_summary ?? triage?.summary ?? src?.document_summary ?? src?.result?.document_summary);
  const documentTypeLabel = str(triage?.document_type_label ?? triage?.label) || DOC_TYPE_LABEL_FALLBACK[code] || (code ? code : '');
  return {
    triage,
    hasTriage: Boolean(triage),
    summary,
    documentTypeLabel,
    extractEnabled: triage?.extract_enabled !== false,
    skipReason: str(triage?.skip_reason),
    mode: str(src?.result?.extraction_mode ?? triage?.extraction_mode) || 'balanced',
  };
}

export function materialStageStats(src: MaterialJobV5SummarySource | null | undefined): Array<{ key: string; label: string; value: string }> {
  if (!src) return [];
  const resultStats = src.result?.stats ?? {};
  const rel = src.relevance ?? src.result?.relevance ?? (resultStats.relevance as MaterialRelevanceInfo | undefined) ?? null;
  const dedup = src.dedup ?? src.result?.dedup ?? (resultStats.dedup as MaterialDedupInfo | undefined) ?? null;
  const enrich = src.enrich ?? src.result?.enrich ?? (resultStats.enrich as MaterialEnrichInfo | undefined) ?? null;
  const out: Array<{ key: string; label: string; value: string }> = [];
  if (rel) {
    let value: string;
    if (rel.skip_reason === 'knowledge_sharing_summary_only') {
      value = '已跳过';
    } else if (rel.skipped || rel.enabled === false) {
      value = rel.filtered_out ? `保留 ${rel.kept ?? 0} · 滤除 ${rel.filtered_out}` : `全量保留${typeof rel.kept === 'number' ? ` ${rel.kept}` : ''}`;
    } else {
      value = `保留 ${rel.kept ?? 0}/${rel.total ?? 0}${rel.filtered_out ? ` · 滤除 ${rel.filtered_out}` : ''}`;
    }
    out.push({ key: 'relevance', label: '相关性', value });
  }
  if (dedup && (dedup.before !== undefined || dedup.after !== undefined || dedup.merged !== undefined)) {
    out.push({ key: 'dedup', label: '去重合并', value: `${dedup.before ?? 0}→${dedup.after ?? 0}（合并 ${dedup.merged ?? 0}）` });
  }
  if (enrich) {
    const ran = enrich.attempted !== false || Boolean(enrich.candidates_enriched || enrich.fields_applied);
    out.push({
      key: 'enrich',
      label: '字段补充',
      value: ran ? `${enrich.candidates_enriched ?? 0} 项 / ${enrich.fields_applied ?? 0} 字段` : '未触发',
    });
  }
  return out;
}

export function materialTokenUsage(src: MaterialJobV5SummarySource | null | undefined): { tokens: number; costYuan: string } | null {
  if (!src) return null;
  const rawTokens = src.usage?.tokens ?? src.result?.stats?.tokens;
  const tokens = Number(rawTokens);
  if (!Number.isFinite(tokens) || rawTokens === undefined || rawTokens === null) return null;
  const rawCost = src.usage?.cost_yuan ?? src.result?.stats?.cost_yuan;
  const costNum = Number(rawCost ?? 0);
  const costYuan = Number.isFinite(costNum) ? String(Number(costNum.toFixed(4))) : '0';
  return { tokens, costYuan };
}
