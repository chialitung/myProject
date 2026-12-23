import { mount } from '@vue/test-utils';
import { nextTick } from 'vue';
import { describe, expect, it } from 'vitest';
import { renderSafeMarkdown, vSafeHtml } from '../safeHtml';

const XSS_PAYLOADS = [
  '<script>window.__pwned = true;</script>',
  '<img src=x onerror="alert(1)" />',
  '<svg onload="alert(1)"><circle r="1"></circle></svg>',
  '<a href="javascript:alert(1)">点击</a>',
  '<a href="JaVaScRiPt:alert(1)">大小写</a>',
  '<iframe src="https://evil.example/x"></iframe>',
  '<div style="background-image:url(javascript:alert(1))">样式</div>',
  '<p onclick="alert(1)" onmouseover="alert(2)" data-x="1">事件</p>',
  '<math><mtext><img src=x onerror=alert(1)></mtext></math>',
  '<a href="data:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg==">data</a>',
  '<style>body{display:none}</style><object data="evil.swf"></object><form action="javascript:alert(1)"><button>go</button></form>',
];

describe('v-safe-html Markdown 安全渲染', () => {
  it.each(XSS_PAYLOADS)('消毒 payload %s', (payload) => {
    const wrapper = mount(
      { props: { source: { type: String, default: '' } }, template: '<div class="target" v-safe-html="source" />' },
      { props: { source: payload }, global: { directives: { 'safe-html': vSafeHtml } } },
    );
    const target = wrapper.get('.target').element as HTMLElement;
    const clean = target.innerHTML;
    expect(clean.toLowerCase()).not.toContain('<script');
    expect(clean.toLowerCase()).not.toContain('<iframe');
    expect(clean.toLowerCase()).not.toContain('<object');
    expect(clean.toLowerCase()).not.toContain('<form');
    expect(clean.toLowerCase()).not.toContain('javascript:');
    expect(clean.toLowerCase()).not.toContain('onerror');
    expect(clean.toLowerCase()).not.toContain('onload');
    expect(clean.toLowerCase()).not.toContain('onclick');
    expect(clean).not.toContain('style=');
    for (const el of Array.from(target.querySelectorAll('*'))) {
      for (const attr of Array.from(el.attributes)) {
        expect(attr.name.toLowerCase().startsWith('on')).toBe(false);
      }
    }
    expect((window as unknown as Record<string, unknown>).__pwned).toBeUndefined();
  });

  it('渲染合法 Markdown 并为链接强制安全 rel 与协议白名单', () => {
    const html = renderSafeMarkdown('**加粗**\n\n[官网](https://example.com) [跳转](#top) [恶意](javascript:alert(1))');
    const host = document.createElement('div');
    host.innerHTML = html;
    expect(host.querySelector('strong')?.textContent).toBe('加粗');
    const links = Array.from(host.querySelectorAll('a'));
    const good = links.find((a) => a.getAttribute('href') === 'https://example.com');
    expect(good?.getAttribute('rel')).toBe('noopener noreferrer nofollow');
    expect(links.find((a) => a.getAttribute('href') === '#top')?.getAttribute('rel')).toBe('noopener noreferrer nofollow');
    expect(links.some((a) => a.getAttribute('href')?.includes('javascript:'))).toBe(false);
  });

  it('指令更新时同步刷新 innerHTML，空值输出空', async () => {
    const wrapper = mount(
      { props: { source: { type: String, default: '' } }, template: '<div class="target" v-safe-html="source" />' },
      { props: { source: '第一版' }, global: { directives: { 'safe-html': vSafeHtml } } },
    );
    expect(wrapper.text()).toContain('第一版');
    await wrapper.setProps({ source: '第二版 **粗体**' });
    await nextTick();
    expect(wrapper.text()).toContain('第二版');
    expect(wrapper.get('.target strong').text()).toBe('粗体');
    expect(renderSafeMarkdown('')).toBe('');
    expect(renderSafeMarkdown(null)).toBe('');
    wrapper.unmount();
  });
});
