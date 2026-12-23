export interface MentionPerson {
  id?: number;
  name: string;
  role?: string | null;
  enabled?: boolean | number;
  active?: boolean | number;
  aliases?: string[];
}

export interface MentionToken {
  offset: number;
  length: number;
  query: string;
}

const TOKEN_RE = /(?<![\w.+@/-])[@＠]([^@＠\n，。！？、；：,;!?]{0,100})$/;

export function extractMentionToken(textBeforeCursor: string): MentionToken | null {
  const m = TOKEN_RE.exec(textBeforeCursor || '');
  if (!m) return null;
  return { offset: m.index, length: m[0].length, query: m[1].trim().toLowerCase() };
}

export function isMentionCandidateActive(p: MentionPerson): boolean {
  return p.active !== false && p.active !== 0 && p.enabled !== false && p.enabled !== 0;
}

export function filterMentionCandidates(people: MentionPerson[] | null, query: string): MentionPerson[] {
  if (!people) return [];
  const q = (query || '').trim().toLowerCase();
  return people.filter((p) =>
    isMentionCandidateActive(p) && Boolean(p.name) &&
    [p.name, p.role || '', ...(p.aliases || [])].some((s) => String(s).toLowerCase().includes(q)));
}

export function buildMentionInsertText(name: string, suffixAfterCursor: string): string {
  return `@${name}${/^[\s，。！？、；：,;!?]/.test(suffixAfterCursor) ? '' : ' '}`;
}

export function mentionButtonInsertText(charBeforeCursor: string): string {
  return /[\w.+@/-]/.test(charBeforeCursor || '') ? ' @' : '@';
}

export function sortedMentionNames(people: MentionPerson[]): string[] {
  const set = new Set<string>();
  for (const p of people) {
    if (p.name) set.add(p.name);
    for (const alias of p.aliases || []) if (alias) set.add(alias);
  }
  return [...set].sort((a, b) => b.length - a.length);
}

export function findMentionSpans(text: string, sortedNames: string[]): Array<{ start: number; end: number }> {
  const spans: Array<{ start: number; end: number }> = [];
  if (!text || !text.includes('@') || !sortedNames.length) return spans;
  const lower = text.toLowerCase();
  let lastEnd = -1;
  for (const m of text.matchAll(/(?<![\w.+@/-])@/g)) {
    const at = m.index ?? 0;
    if (at < lastEnd) continue;
    const restLower = lower.slice(at + 1);
    for (const name of sortedNames) {
      const nl = name.toLowerCase();
      if (!nl || !restLower.startsWith(nl)) continue;
      if (/[A-Za-z0-9_]/.test(restLower.charAt(nl.length))) continue;
      spans.push({ start: at, end: at + 1 + name.length });
      lastEnd = at + 1 + name.length;
      break;
    }
  }
  return spans;
}
