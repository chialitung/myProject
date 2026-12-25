import { Marked, type Tokens } from 'marked';
import DOMPurify from 'dompurify';
import type { HomeRisk, HomeTask, HomeStage } from './types';

export const DAY = 86400000;

export const STAGE_DEF = [
  { key: 'product', name: '产品设计', abbr: 'PD', color: 'var(--stage-product)', group: 'req', seq: 1 },
  { key: 'ui', name: 'UI设计', abbr: 'UI', color: 'var(--stage-ui)', group: 'design', seq: 2 },
  { key: 'fs', name: 'FS编写', abbr: 'FS', color: 'var(--stage-fs)', group: 'design', seq: 3 },
  { key: 'dev', name: '开发实施', abbr: 'DEV', color: 'var(--stage-dev)', group: 'build', seq: 4 },
  { key: 'st', name: '系统测试', abbr: 'ST', color: 'var(--stage-st)', group: 'test', seq: 5 },
  { key: 'uat', name: '用户验收', abbr: 'UAT', color: 'var(--stage-uat)', group: 'test', seq: 6 },
  { key: 'deploy', name: '部署上线', abbr: 'Go-Live', color: 'var(--stage-deploy)', group: 'release', seq: 7 },
];

export const STAGE_MAP: Record<string, (typeof STAGE_DEF)[number]> = {};
STAGE_DEF.forEach((s) => { STAGE_MAP[s.key] = s; });

export const STATUS_TEXT: Record<string, string> = {
  not_started: '未开始', in_progress: '进行中', done: '已完成', blocked: '受阻', na: '不适用',
};
export const AGENDA_TYPE: Record<string, string> = { report: '汇报', communicate: '沟通', decide: '决策' };
export const AGENDA_STATUS: Record<string, string> = { open: '待处理', doing: '进行中', done: '已完成' };
export const TASK_TEXT: Record<string, string> = { todo: '待开始', doing: '进行中', done: '已完成' };
export const RISK_STATUS: Record<string, string> = { open: '待解决', doing: '进行中', resolved: '已解决', ignored: '可忽略' };

export const TICK_SVG = '<svg class="tick" viewBox="0 0 16 16" aria-hidden="true"><path d="M3 8.4l3.3 3.3L13 4.9" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg>';

export function dstr(dt: Date): string {
  const p = (n: number) => String(n).padStart(2, '0');
  return `${dt.getFullYear()}-${p(dt.getMonth() + 1)}-${p(dt.getDate())}`;
}

export function addDays(iso: string, n: number): string {
  const d = new Date(+iso.slice(0, 4), +iso.slice(5, 7) - 1, +iso.slice(8, 10));
  d.setDate(d.getDate() + n);
  return dstr(d);
}

export const fmtMD = (v?: string | null) => (v ? String(v).slice(5).replace('-', '/') : '—');
export const fmtFull = (v?: string | null) => (v ? String(v).slice(0, 10) : '—');

export function nextWeekSunday(baseIso: string): string {
  const d = new Date(+baseIso.slice(0, 4), +baseIso.slice(5, 7) - 1, +baseIso.slice(8, 10));
  const dow = d.getDay();
  const thisSunday = dow === 0 ? 0 : 7 - dow;
  return addDays(baseIso, thisSunday + 7);
}

export const stageDays = (s: Pick<HomeStage, 'planStart' | 'planEnd'>) =>
  Math.round((Date.parse(s.planEnd || '') - Date.parse(s.planStart || '')) / DAY) + 1;

export const stageName = (s?: Pick<HomeStage, 'name' | 'stageKey'> | null) =>
  s ? (s.name || STAGE_MAP[s.stageKey]?.name || s.stageKey) : '';

export const metricStage = (stage: HomeStage) => Boolean(stage.planEnd) && stage.status !== 'na';

export function riskTitle(r?: HomeRisk | null): string {
  if (!r) return '';
  const t = (r.title || '').trim();
  if (t) return t;
  const line = String(r.desc || '').split('\n').map((s) => s.trim()).find(Boolean);
  return line ? mdText(line) : '未命名风险点';
}

export function safeMarkdownUrl(raw: string): string {
  try {
    const url = new URL(raw);
    return ['https:', 'http:', 'mailto:'].includes(url.protocol) ? url.href : '';
  } catch {
    return '';
  }
}

function strongLabel(this: { lexer: { inlineTokens(src: string): Tokens.Generic[] } }, match: RegExpExecArray | null): Tokens.Strong | false {
  if (!match) return false;
  return { type: 'strong', raw: match[0], text: match[1], tokens: this.lexer.inlineTokens(match[1]) } as Tokens.Strong;
}

const labelTokenizer = {
  emStrong(src: string) {
    return strongLabel.call(this as never, /^\*\*([^\s*`\\][^*`\\\n]*?\p{P})\*\*(?=[\p{L}\p{N}])/u.exec(src));
  },
  escape(src: string) {
    return strongLabel.call(this as never, /^\\\*\\\*([^\s*`\\][^*`\\\n]*?[：:])\\\*\\\*/u.exec(src));
  },
};

const markdown = new Marked({
  gfm: true,
  breaks: true,
  renderer: {
    html({ text }: { text: string }) {
      return escapeHtml(text);
    },
    link({ href, tokens }: { href: string; tokens: Tokens.Generic[] }) {
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      const parser = (this as any).parser;
      const label = parser.parseInline(tokens);
      const url = safeMarkdownUrl(href);
      return url ? `<a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">${label}</a>` : label;
    },
    image({ text }: { text: string }) {
      return escapeHtml(text);
    },
  } as never,
});

markdown.use({
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  tokenizer: { ...labelTokenizer, html() { return undefined as never; }, tag() { return undefined as never; } } as any,
});

export function escapeHtml(s: unknown): string {
  return String(s == null ? '' : s).replace(/[&<>"']/g, (c) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c] || c
  ));
}

const PURIFY_OPTS = {
  FORBID_TAGS: ['style', 'form', 'input', 'button', 'select', 'textarea', 'img', 'svg'],
  FORBID_ATTR: ['style'],
  ADD_ATTR: ['target', 'rel'],
};

function resolveMentions(tpl: HTMLTemplateElement, names: string[]): void {
  if (!names.length) return;
  const walker = document.createTreeWalker(tpl.content, NodeFilter.SHOW_TEXT);
  const nodes: Text[] = [];
  while (walker.nextNode()) {
    const node = walker.currentNode as Text;
    if (node.data.includes('@') && !node.parentElement?.closest('a,code,pre')) nodes.push(node);
  }
  for (const node of nodes) {
    let last = 0;
    const fragment = document.createDocumentFragment();
    for (const m of node.data.matchAll(/(?<![\w.+@/-])@[^\n@，。！？、；：,;!?]{1,100}/g)) {
      const idx = m.index ?? 0;
      const raw = m[0].slice(1);
      const lower = raw.toLowerCase();
      const name = names.find((n) => lower.startsWith(n.toLowerCase()) && !/[A-Za-z0-9_]/.test(raw.charAt(n.length)));
      if (!name) continue;
      if (idx > last) fragment.append(node.data.slice(last, idx));
      const span = document.createElement('span');
      span.className = 'stakeholder-mention';
      span.textContent = '@' + raw.slice(0, name.length);
      fragment.append(span);
      last = idx + 1 + name.length;
    }
    if (last > 0) {
      if (last < node.data.length) fragment.append(node.data.slice(last));
      node.replaceWith(fragment);
    }
  }
}

export function mdBlock(value: unknown, names: string[] = []): string {
  let html = '';
  try {
    html = String(markdown.parse(String(value ?? '')));
  } catch {
    html = escapeHtml(value);
  }
  html = DOMPurify.sanitize(html, PURIFY_OPTS);
  if (html.includes('@') && names.length) {
    const tpl = document.createElement('template');
    tpl.innerHTML = html;
    resolveMentions(tpl, names);
    html = tpl.innerHTML;
  }
  return html;
}

export function mdInline(value: unknown, names: string[] = []): string {
  if (!value) return '';
  return mdBlock(value, names)
    .replace(/<\/?(?:strong|em|del|code)\b[^>]*>|<[^>]+>/gi, (tag) =>
      (['<span class="stakeholder-mention">', '</span>'].includes(tag) ? tag :
        /^<\/?(?:strong|em|del|code)\b/i.test(tag)
          ? tag.replace(/^(<\/?\w+)[^>]*>/, '$1>')
          : /^<\/?(?:p|h[1-6]|li|br|tr|td|th|pre|blockquote)\b/i.test(tag) ? ' ' : ''))
    .replace(/\s+/g, ' ')
    .trim();
}

export function mdText(value: unknown): string {
  if (!value) return '';
  const text = mdInline(value).replace(/<[^>]+>/g, '');
  if (!text.includes('&')) return text;
  const el = document.createElement('textarea');
  el.innerHTML = text;
  return el.value;
}

export function taskAlerts(task: HomeTask, today: string) {
  const done = task.status === 'done';
  const overdue = !done && Boolean(task.dueDate) && (task.dueDate || '') < today;
  const shouldStart = task.status === 'todo' && Boolean(task.planStart) && (task.planStart || '') <= today;
  const pending = !done && Boolean(task.sourceProgress || task.needInfo) && (!task.owner || !task.dueDate);
  const lateDays = overdue ? (Date.parse(today) - Date.parse(task.dueDate || '')) / DAY : 0;
  return { lateDays, shouldStart, pending };
}

export function taskAlertLabels(task: HomeTask, today: string): string[] {
  const a = taskAlerts(task, today);
  return [
    a.lateDays ? '已逾期 ' + a.lateDays + ' 天' : '',
    a.shouldStart ? '应开工' : '',
    a.pending ? '待补信息' : '',
  ].filter(Boolean);
}

export function taskScheduleText(task: Partial<HomeTask>, today: string): string {
  if (task.status === 'done' || !task.planStart) return '';
  if (task.dueDate && task.dueDate < today) return '';
  if (task.status === 'todo' && task.planStart <= today) return '';
  return today < task.planStart ? '计划未开始' : '计划进行中';
}
