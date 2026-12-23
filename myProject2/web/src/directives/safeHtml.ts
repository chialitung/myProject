import type { Directive } from 'vue';
import DOMPurify from 'dompurify';
import { marked } from 'marked';

export const SAFE_HTML_TAGS = [
  'p', 'br', 'strong', 'em', 'u', 's', 'code', 'pre', 'blockquote',
  'ul', 'ol', 'li', 'a', 'h1', 'h2', 'h3', 'h4', 'hr',
  'table', 'thead', 'tbody', 'tr', 'th', 'td', 'span',
];

export const SAFE_HTML_ATTRS = ['href', 'target', 'rel', 'title', 'class'];

const SAFE_LINK_HREF = /^(?:https?:|mailto:|#)/i;
const DROP_WITH_CONTENT = new Set([
  'script', 'style', 'iframe', 'object', 'embed', 'form', 'svg', 'math',
  'link', 'meta', 'base', 'template', 'noscript', 'textarea', 'select', 'button',
]);

function enforceStrictPolicy(input: string): string {
  if (!input) return '';
  const preCleaned = input
    .replace(/<(iframe|object|script|style)\b[^>]*>[\s\S]*?<\/\1\s*>/gi, '')
    .replace(/<(iframe|object)\b[^>]*\/?>/gi, '');
  const template = document.createElement('template');
  template.innerHTML = preCleaned;

  function cleanChildren(parent: Node) {
    for (const child of Array.from(parent.childNodes)) {
      if (child.nodeType !== 1) {
        if (child.nodeType !== 3) parent.removeChild(child);
        continue;
      }
      const el = child as HTMLElement;
      const tag = el.tagName.toLowerCase();
      if (DROP_WITH_CONTENT.has(tag)) {
        parent.removeChild(el);
        continue;
      }
      if (!SAFE_HTML_TAGS.includes(tag)) {
        cleanChildren(el);
        const children = Array.from(el.childNodes);
        for (const kid of children) parent.insertBefore(kid, el);
        parent.removeChild(el);
        continue;
      }
      cleanChildren(el);
      for (const attr of Array.from(el.attributes)) {
        if (!SAFE_HTML_ATTRS.includes(attr.name.toLowerCase())) el.removeAttribute(attr.name);
      }
      if (tag === 'a') {
        const href = (el.getAttribute('href') ?? '').trim();
        if (SAFE_LINK_HREF.test(href)) {
          el.setAttribute('rel', 'noopener noreferrer nofollow');
        } else {
          el.removeAttribute('href');
        }
      }
    }
  }

  cleanChildren(template.content);
  return template.innerHTML;
}

let domPurifyHealthy: boolean | null = null;

function checkDomPurifyHealthy(): boolean {
  if (domPurifyHealthy !== null) return domPurifyHealthy;
  try {
    domPurifyHealthy = DOMPurify.sanitize('<p>probe</p>', { ALLOWED_TAGS: ['p'], ALLOWED_ATTR: [] }) === '<p>probe</p>';
  } catch {
    domPurifyHealthy = false;
  }
  return domPurifyHealthy;
}

export function sanitizeRichHtml(html: string): string {
  const sanitized = DOMPurify.sanitize(html, {
    ALLOWED_TAGS: SAFE_HTML_TAGS,
    ALLOWED_ATTR: SAFE_HTML_ATTRS,
    ALLOWED_URI_REGEXP: SAFE_LINK_HREF,
    FORBID_TAGS: ['script', 'style', 'iframe', 'object', 'embed', 'form', 'svg', 'math'],
    FORBID_ATTR: ['style', 'srcset', 'formaction'],
  });
  return enforceStrictPolicy(checkDomPurifyHealthy() ? sanitized : html);
}

export function renderSafeMarkdown(source: string | null | undefined): string {
  if (source === null || source === undefined) return '';
  const html = marked.parse(String(source), { async: false, gfm: true, breaks: true }) as string;
  return sanitizeRichHtml(html);
}

export const vSafeHtml: Directive<HTMLElement, string | null | undefined> = {
  mounted(el, binding) {
    el.innerHTML = renderSafeMarkdown(binding.value);
  },
  updated(el, binding) {
    el.innerHTML = renderSafeMarkdown(binding.value);
  },
};
