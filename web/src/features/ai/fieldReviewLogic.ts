export interface FieldReviewItem {
  issue: string;
  quote: string;
  replacement: string;
  reason: string;
  effect?: string;
  question?: string;
}

export interface PreparedChange {
  index: number;
  issue: string;
  quote: string;
  replacement: string;
  reason: string;
  effect?: string;
  question?: string;
  start: number;
  end: number;
}

export interface ReviewSegment {
  type: 'text' | 'del' | 'ins';
  text: string;
}

export interface PreparedReview {
  changes: PreparedChange[];
  notes: FieldReviewItem[];
}

function textLength(value: string): number {
  return Array.from(value).length;
}

export function prepareReviewItems(source: string, items: FieldReviewItem[]): PreparedReview {
  const changes: PreparedChange[] = [];
  const notes: FieldReviewItem[] = [];
  for (const item of items || []) {
    const quote = item.quote ?? '';
    const replacement = item.replacement ?? '';
    if (item.issue !== '措辞' || !replacement.trim() || quote === replacement) {
      notes.push(item);
      continue;
    }
    if (!source.trim()) {
      const cleanRepl = replacement.trim();
      const invalidTitle = quote !== '' || !cleanRepl || /[\r\n]/.test(cleanRepl) || textLength(cleanRepl) > 40;
      if (invalidTitle || changes.length > 0) {
        notes.push(item);
        continue;
      }
      changes.push({ ...item, quote: '', replacement: cleanRepl, start: 0, end: 0, index: 0 });
      continue;
    }
    if (!quote) {
      notes.push(item);
      continue;
    }
    const start = source.indexOf(quote);
    if (start < 0 || source.lastIndexOf(quote) !== start) {
      notes.push(item);
      continue;
    }
    const end = start + quote.length;
    if (changes.some((c) => start < c.end && end > c.start)) {
      notes.push(item);
      continue;
    }
    changes.push({ ...item, quote, replacement, start, end, index: changes.length });
  }
  changes.sort((a, b) => a.start - b.start);
  changes.forEach((c, idx) => {
    c.index = idx;
  });
  return { changes, notes };
}

export function buildReviewCandidate(source: string, changes: PreparedChange[], selected: boolean[]): string {
  let offset = 0;
  let out = '';
  for (let i = 0; i < changes.length; i += 1) {
    const c = changes[i];
    if (!selected[i]) continue;
    out += source.slice(offset, c.start) + c.replacement;
    offset = c.end;
  }
  return out + source.slice(offset);
}

export function buildAfterSegments(source: string, changes: PreparedChange[], selected: boolean[]): ReviewSegment[] {
  const segments: ReviewSegment[] = [];
  const push = (type: ReviewSegment['type'], text: string) => {
    if (!text) return;
    const last = segments[segments.length - 1];
    if (last && last.type === type) last.text += text;
    else segments.push({ type, text });
  };
  let offset = 0;
  for (let i = 0; i < changes.length; i += 1) {
    const c = changes[i];
    push('text', source.slice(offset, c.start));
    if (selected[i]) push('ins', c.replacement);
    else push('del', c.quote);
    offset = c.end;
  }
  push('text', source.slice(offset));
  return segments;
}

export function reviewSummaryText(source: string, changes: PreparedChange[], notes: FieldReviewItem[]): string {
  if (changes.length) return '';
  if (notes.length) return '本次仅有审查意见，没有可直接采纳的改写。';
  return source.trim() ? '未发现需要修改的内容。' : '本次未生成标题。';
}

export function isReviewCandidateValid(candidate: string, isTitle: boolean): boolean {
  if (!candidate.trim()) return false;
  if (textLength(candidate) > (isTitle ? 40 : 4000)) return false;
  if (isTitle && /[\r\n]/.test(candidate)) return false;
  return true;
}
