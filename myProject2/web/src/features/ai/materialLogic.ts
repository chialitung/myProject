import type { MaterialCandidate, MaterialEvidence } from '../../api/ai';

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
}

export function buildHighlightSegments(text: string, ranges: Array<{ start: number; end: number; active?: boolean }>): HighlightSegment[] {
  if (!text) return [];
  const clean = ranges
    .filter((r) => Number.isFinite(r.start) && Number.isFinite(r.end) && r.start >= 0 && r.end > r.start && r.start < text.length)
    .map((r) => ({ start: r.start, end: Math.min(text.length, r.end), active: Boolean(r.active) }))
    .sort((a, b) => a.start - b.start || a.end - b.end);
  const merged: Array<{ start: number; end: number; active: boolean }> = [];
  for (const r of clean) {
    const last = merged[merged.length - 1];
    if (last && r.start <= last.end) {
      last.end = Math.max(last.end, r.end);
      last.active = last.active || r.active;
    } else {
      merged.push({ ...r });
    }
  }
  const out: HighlightSegment[] = [];
  let cursor = 0;
  merged.forEach((r, idx) => {
    if (r.start > cursor) out.push({ key: `t-${cursor}-${idx}`, text: text.slice(cursor, r.start), active: false });
    out.push({ key: `m-${r.start}-${r.end}`, text: text.slice(r.start, r.end), active: r.active });
    cursor = r.end;
  });
  if (cursor < text.length) out.push({ key: `t-${cursor}-end`, text: text.slice(cursor), active: false });
  return out;
}

export function candidateQuote(cand: MaterialCandidate): string {
  return cand.evidence_quote || cand.evidences?.[0]?.quote || '';
}

export function candidateEvidenceList(cand: MaterialCandidate): MaterialEvidence[] {
  if (Array.isArray(cand.evidences) && cand.evidences.length) return cand.evidences;
  return [{ quote: cand.evidence_quote || '', start: cand.evidence_start ?? null, end: cand.evidence_end ?? null }];
}

export function candidateTitle(cand: MaterialCandidate): string {
  return String(cand.data?.title ?? cand.title ?? '');
}

export function initialSelectedIds(candidates: MaterialCandidate[]): string[] {
  return candidates.filter((c) => c.status === 'accepted' || c.default_selected === true).filter((c) => c.status === 'accepted').map((c) => c.candidate_id);
}

export interface MergeCandidatesResult {
  overrides: Record<string, unknown>;
  removedIds: string[];
}

export function mergeMaterialCandidates(
  candidates: MaterialCandidate[],
  primaryId: string,
  memberIds: string[],
): MergeCandidatesResult {
  const members = candidates.filter((c) => memberIds.includes(c.candidate_id));
  const primary = candidates.find((c) => c.candidate_id === primaryId) ?? members[0];
  if (!primary) return { overrides: {}, removedIds: [] };
  const overrides: Record<string, unknown> = {
    title: candidateTitle(primary),
  };
  const details = members
    .map((m) => String(m.data?.detail ?? m.data?.desc ?? m.data?.description ?? m.evidence_quote ?? '').trim())
    .filter(Boolean);
  const uniqueDetails = Array.from(new Set(details));
  if (uniqueDetails.length) {
    if (primary.kind === 'risk') overrides.desc = uniqueDetails.join('\n');
    else if (primary.kind === 'task') overrides.detail = uniqueDetails.join('\n');
    else overrides.detail = uniqueDetails.join('\n');
  }
  const removedIds = members.map((m) => m.candidate_id).filter((id) => id !== primary.candidate_id);
  return { overrides, removedIds };
}
