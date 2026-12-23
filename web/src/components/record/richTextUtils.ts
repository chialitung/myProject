import { Marked, type Tokens } from 'marked';
import { sanitizeRichHtml } from '../../directives/safeHtml';

export function normalizeLinkHref(raw: string | null | undefined): string | null {
  if (!raw) return null;
  let value = raw.trim();
  if (!value) return null;
  if (/^[\w.-]+\.[a-z]{2,}(?:[/:?#]|$)/i.test(value) && !value.includes('://')) {
    value = `https://${value}`;
  }
  return /^(?:https?:|mailto:|#)/i.test(value) ? value : null;
}

function strongLabel(this: { lexer: { inlineTokens(src: string): Tokens.Generic[] } }, match: RegExpExecArray | null): Tokens.Strong | false {
  if (!match) return false;
  return { type: 'strong', raw: match[0], text: match[1], tokens: this.lexer.inlineTokens(match[1]) } as Tokens.Strong;
}

const markdownParser = new Marked({ gfm: true, breaks: true });
markdownParser.use({
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  tokenizer: {
    emStrong(src: string) {
      return strongLabel.call(this as never, /^\*\*([^\s*`\\][^*`\\\n]*?\p{P})\*\*(?=[\p{L}\p{N}])/u.exec(src));
    },
    escape(src: string) {
      return strongLabel.call(this as never, /^\\\*\\\*([^\s*`\\][^*`\\\n]*?[：:])\\\*\\\*/u.exec(src));
    },
  } as never,
});

export function toEditorHtml(value: string | null | undefined, format: 'html' | 'markdown' = 'html'): string {
  if (value === null || value === undefined || value === '') return '';
  if (format === 'markdown') {
    const parsed = markdownParser.parse(String(value), { async: false }) as string;
    return sanitizeRichHtml(parsed);
  }
  return sanitizeRichHtml(String(value));
}

export function isEmptyHtml(html: string): boolean {
  return html.replace(/<[^>]*>/g, '').replace(/&nbsp;/g, ' ').trim() === '';
}

export interface MdDocNode {
  type?: string;
  text?: string;
  attrs?: Record<string, unknown>;
  marks?: Array<{ type: string; attrs?: Record<string, unknown> }>;
  content?: MdDocNode[];
}

function rawText(node: MdDocNode): string {
  if (typeof node.text === 'string') return node.text;
  return (node.content ?? []).map(rawText).join('');
}

function renderInline(nodes: MdDocNode[] = []): string {
  const out: string[] = [];
  for (const node of nodes) {
    if (node.type === 'hardBreak') {
      out.push('  \n');
      continue;
    }
    if (node.type !== 'text' && !node.text) {
      if (node.content) out.push(renderInline(node.content));
      continue;
    }
    const marks = node.marks ?? [];
    const hasMark = (type: string) => marks.some((m) => m.type === type);
    let text = node.text ?? '';
    if (hasMark('code')) {
      const fence = text.includes('`') ? '``' : '`';
      text = `${fence}${text}${fence}`;
    } else {
      text = text.replace(/\\/g, '\\\\').replace(/\*/g, '\\*').replace(/`/g, '\\`');
      if (hasMark('bold')) text = `**${text}**`;
      if (hasMark('italic')) text = `*${text}*`;
      if (hasMark('strike')) text = `~~${text}~~`;
    }
    const link = marks.find((m) => m.type === 'link');
    if (link) {
      const href = normalizeLinkHref(link.attrs?.href ? String(link.attrs.href) : null);
      if (href) text = `[${text}](${href})`;
    }
    out.push(text);
  }
  return out.join('');
}

function escapeBlockStart(text: string): string {
  if (/^(?:#{1,6}|[-+>])/.test(text) && /^(?:#{1,6}|[-+>])\s/.test(text)) {
    return text.replace(/^([#\-+>])/, '\\$1');
  }
  return text.replace(/^(\d+)\.(?=\s)/, '$1\\.');
}

function serializeListItem(item: MdDocNode, marker: string): string {
  const indent = ' '.repeat(marker.length);
  const children = item.content ?? [];
  const blocks = children.map(serializeBlock).filter((b) => b.length > 0);
  if (!blocks.length) return marker.trimEnd();
  let joined = blocks[0];
  for (let i = 1; i < blocks.length; i += 1) {
    const tight = children[i]?.type === 'bulletList' || children[i]?.type === 'orderedList';
    joined += (tight ? '\n' : '\n\n') + blocks[i];
  }
  const lines = joined.split('\n');
  const rest = lines.slice(1).map((line) => (line ? indent + line : '')).join('\n');
  return marker + lines[0] + (rest ? `\n${rest}` : '');
}

function serializeBlock(node: MdDocNode): string {
  switch (node.type) {
    case 'paragraph':
      return escapeBlockStart(renderInline(node.content));
    case 'heading': {
      const rawLevel = Number(node.attrs?.level ?? 1);
      const level = Number.isFinite(rawLevel) ? Math.min(6, Math.max(1, Math.trunc(rawLevel))) : 1;
      const prefix = '#'.repeat(level);
      const inline = renderInline(node.content);
      return inline ? `${prefix} ${inline}` : prefix;
    }
    case 'bulletList':
      return (node.content ?? []).map((item) => serializeListItem(item, '- ')).join('\n');
    case 'orderedList': {
      const rawStart = Number(node.attrs?.start ?? 1);
      const start = Number.isFinite(rawStart) && rawStart >= 1 ? Math.trunc(rawStart) : 1;
      return (node.content ?? []).map((item, i) => serializeListItem(item, `${start + i}. `)).join('\n');
    }
    case 'blockquote': {
      const inner = (node.content ?? []).map(serializeBlock).filter(Boolean).join('\n\n');
      return inner ? inner.split('\n').map((line) => (line ? `> ${line}` : '>')).join('\n') : '';
    }
    case 'codeBlock': {
      const code = rawText(node).replace(/\n+$/, '');
      const lang = String(node.attrs?.language ?? '').replace(/[`\s]+/g, '');
      const fence = code.includes('````') ? '`````' : code.includes('```') ? '````' : '```';
      return `${fence}${lang}\n${code}\n${fence}`;
    }
    case 'horizontalRule':
      return '---';
    default:
      return node.content ? (node.content.map(serializeBlock).filter(Boolean).join('\n\n')) : '';
  }
}

export function markdownFromDoc(doc: MdDocNode | null | undefined): string {
  if (!doc) return '';
  const blocks = doc.type === 'doc' ? (doc.content ?? []) : [doc];
  return blocks.map(serializeBlock).filter((b) => b.length > 0).join('\n\n').trim();
}

export function looksLikeMarkdown(text: string): boolean {
  if (!text) return false;
  return /(?:^|\n)(?:#{1,6}|[-+*>]|\d+\.) |\*\*[^*\n]+\*\*|~~[^~\n]+~~|\[[^\]]+\]\([^)]+\)|`[^`\n]+`/.test(text);
}
