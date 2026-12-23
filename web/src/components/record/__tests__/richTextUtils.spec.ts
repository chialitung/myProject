import { describe, expect, it } from 'vitest';
import { markdownFromDoc, isEmptyHtml, looksLikeMarkdown, normalizeLinkHref, toEditorHtml, type MdDocNode } from '../richTextUtils';

describe('richTextUtils', () => {
  it('Markdown 转 HTML 并消毒脚本与事件属性', () => {
    const html = toEditorHtml('## 标题\n\n**重点** <img src=x onerror=alert(1)>', 'markdown');
    expect(html).toContain('<h2>标题</h2>');
    expect(html).toContain('<strong>重点</strong>');
    expect(html).not.toContain('onerror');
    expect(html).not.toContain('<img');
  });

  it('HTML 往返经过白名单过滤', () => {
    const html = toEditorHtml('<p>你好 <a href="https://a.test" target="_blank">链接</a><script>alert(1)</script></p>', 'html');
    expect(html).toContain('你好');
    expect(html).toContain('href="https://a.test"');
    expect(html).not.toContain('<script');
  });

  it('空值与空白判断安全', () => {
    expect(toEditorHtml('', 'html')).toBe('');
    expect(toEditorHtml(null, 'html')).toBe('');
    expect(toEditorHtml(undefined, 'markdown')).toBe('');
    expect(isEmptyHtml('<p></p>')).toBe(true);
    expect(isEmptyHtml('<p>abc</p>')).toBe(false);
  });

  it('链接清洗仅放行 http/https/mailto/#', () => {
    expect(normalizeLinkHref('https://example.com/a')).toBe('https://example.com/a');
    expect(normalizeLinkHref('http://example.com')).toBe('http://example.com');
    expect(normalizeLinkHref('mailto:a@b.test')).toBe('mailto:a@b.test');
    expect(normalizeLinkHref('#section')).toBe('#section');
    expect(normalizeLinkHref('example.com/path')).toBe('https://example.com/path');
    expect(normalizeLinkHref('javascript:alert(1)')).toBeNull();
    expect(normalizeLinkHref(' data:text/html;base64,abc')).toBeNull();
    expect(normalizeLinkHref('')).toBeNull();
  });
});

describe('markdownFromDoc', () => {
  const p = (...content: MdDocNode[]): MdDocNode => ({ type: 'paragraph', content });
  const t = (text: string, marks?: MdDocNode['marks']): MdDocNode => ({ type: 'text', text, ...(marks ? { marks } : {}) });

  it('空文档与纯文本输出 Markdown 源码而非 HTML', () => {
    expect(markdownFromDoc(null)).toBe('');
    expect(markdownFromDoc({ type: 'doc', content: [p()] })).toBe('');
    expect(markdownFromDoc({ type: 'doc', content: [p(t('新建详情正文'))] })).toBe('新建详情正文');
  });

  it('加粗、斜体、删除线、行内代码与链接序列化为 Markdown 标签', () => {
    const doc: MdDocNode = {
      type: 'doc',
      content: [p(
        t('重点'),
        t('加粗', [{ type: 'bold' }]),
        t('与'),
        t('斜体', [{ type: 'italic' }]),
        t('和'),
        t('删除', [{ type: 'strike' }]),
        t('代码', [{ type: 'code' }]),
      ), p(t('官网', [{ type: 'link', attrs: { href: 'https://example.com' } }])), p(t('坏链', [{ type: 'link', attrs: { href: 'javascript:alert(1)' } }]))],
    };
    const md = markdownFromDoc(doc);
    expect(md).toBe('重点**加粗**与*斜体*和~~删除~~`代码`\n\n[官网](https://example.com)\n\n坏链');
    expect(md).not.toContain('<strong>');
    expect(md).not.toContain('<p>');
    expect(toEditorHtml(md, 'markdown')).toContain('<strong>加粗</strong>');
  });

  it('中文冒号加粗标签保持加粗解析', () => {
    expect(toEditorHtml('**可能影响：**延期', 'markdown')).toContain('<strong>可能影响：</strong>延期');
  });

  it('标题、列表（含嵌套与起始序号）、引用和代码块往返解析', () => {
    const doc: MdDocNode = {
      type: 'doc',
      content: [
        { type: 'heading', attrs: { level: 3 }, content: [t('小节')] },
        {
          type: 'bulletList',
          content: [
            { type: 'listItem', content: [p(t('第一项'))] },
            {
              type: 'listItem',
              content: [
                p(t('父项')),
                { type: 'bulletList', content: [{ type: 'listItem', content: [p(t('子项', [{ type: 'bold' }]))] }] },
              ],
            },
          ],
        },
        { type: 'orderedList', attrs: { start: 3 }, content: [{ type: 'listItem', content: [p(t('三'))] }, { type: 'listItem', content: [p(t('四'))] }] },
        { type: 'blockquote', content: [p(t('引用内容'))] },
        { type: 'codeBlock', attrs: { language: 'ts' }, content: [t('const a = 1;')] },
      ],
    };
    const md = markdownFromDoc(doc);
    expect(md).toContain('### 小节');
    expect(md).toContain('- 第一项');
    expect(md).toContain('**子项**');
    expect(md).toContain('3. 三');
    expect(md).toContain('4. 四');
    expect(md).toContain('> 引用内容');
    expect(md).toContain('```ts\nconst a = 1;\n```');
    const html = toEditorHtml(md, 'markdown');
    expect(html).toContain('<h3>小节</h3>');
    expect(html).toContain('<ul>');
    expect(html).toContain('<li>');
    expect(html).toContain('<ol>');
    expect(html).toContain('<blockquote>');
    expect(html).toContain('<pre>');
  });

  it('普通文本中的星号、代码点和段首标记被转义', () => {
    expect(markdownFromDoc({ type: 'doc', content: [p(t('2*3 与 `符号'))] })).toBe('2\\*3 与 \\`符号');
    expect(markdownFromDoc({ type: 'doc', content: [p(t('# 不是标题'))] })).toBe('\\# 不是标题');
  });

  it('识别 Markdown 语法用于批量输入和粘贴转换', () => {
    expect(looksLikeMarkdown('普通一句话')).toBe(false);
    expect(looksLikeMarkdown('**加粗**')).toBe(true);
    expect(looksLikeMarkdown('- 列表')).toBe(true);
    expect(looksLikeMarkdown('## 标题')).toBe(true);
  });
});
