import { readFileSync, readdirSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

const root = process.cwd();
const uiCss = readFileSync(resolve(root, 'src/components/ui/ui.css'), 'utf-8');
const tokensCss = readFileSync(resolve(root, 'src/styles/tokens.css'), 'utf-8');
const themesCss = readFileSync(resolve(root, 'src/styles/themes.css'), 'utf-8');
const motionCss = readFileSync(resolve(root, 'src/styles/motion.css'), 'utf-8');

function numericVar(source: string, name: string): number {
  const m = source.match(new RegExp(`${name.replace(/-/g, '\\-')}\\s*:\\s*(-?\\d+(?:\\.\\d+)?)\\s*;`));
  if (!m) throw new Error(`token not found or non-numeric: ${name}`);
  return Number(m[1]);
}

describe('G-09 / S-09a 正式令牌与 z 层级', () => {
  it('ui.css 与共享组件 style 块中 var(--theme- 引用为 0，不使用 --tint 或 --theme-z-sticky', () => {
    expect(uiCss).not.toMatch(/var\(\s*--theme-/);
    expect(uiCss).not.toMatch(/var\(\s*--tint/);
    expect(uiCss).not.toContain('--theme-z-sticky');

    const uiDir = resolve(root, 'src/components/ui');
    for (const file of readdirSync(uiDir).filter((f) => f.endsWith('.vue'))) {
      const text = readFileSync(resolve(uiDir, file), 'utf-8');
      const styles = Array.from(text.matchAll(/<style[^>]*>([\s\S]*?)<\/style>/g)).map((m) => m[1]).join('\n');
      expect(styles, `${file} style`).not.toMatch(/var\(\s*--theme-/);
    }
  });

  it('ui.css 无 fallback 的 var(--*) 全部来自 tokens.css/themes.css/motion.css', () => {
    const formal = `${tokensCss}\n${themesCss}\n${motionCss}`;
    const refs = Array.from(uiCss.matchAll(/var\(\s*(--[\w-]+)\s*\)/g)).map((m) => m[1]);
    const missing = refs.filter((name) => !new RegExp(`${name.replace(/-/g, '\\-')}\\s*:`).test(formal));
    expect(Array.from(new Set(missing))).toEqual([]);
  });

  it('正式 z 令牌定义完整且锚点浮层层级高于抽屉/弹窗面板、低于 Toast', () => {
    const sticky = numericVar(tokensCss, '--z-sticky');
    const dropdown = numericVar(tokensCss, '--z-dropdown');
    const drawer = numericVar(tokensCss, '--z-drawer');
    const dialog = numericVar(tokensCss, '--z-dialog');
    const popover = numericVar(tokensCss, '--z-popover');
    const toast = numericVar(tokensCss, '--z-toast');

    expect(sticky).toBe(500);
    expect(sticky).toBeLessThan(dropdown);
    expect(dropdown).toBeLessThan(drawer);
    expect(drawer).toBeLessThan(dialog);
    expect(dialog).toBeLessThan(popover);
    expect(drawer + 1).toBeLessThan(popover);
    expect(popover).toBeLessThan(toast);

    expect(uiCss).toMatch(/\.ui-page-header-shell\s*\{[^}]*z-index:\s*var\(--z-sticky\);/);
    expect(uiCss).toMatch(/\.ui-floating-panel\s*\{[^}]*z-index:\s*var\(--z-popover\);/);
    expect(uiCss).toMatch(/\.ui-select-menu\s*\{[^}]*z-index:\s*var\(--z-popover\);/);
    expect(uiCss).toMatch(/\.ui-menu-list\s*\{[^}]*z-index:\s*var\(--z-popover\);/);
    expect(uiCss).toMatch(/\.ui-page-header-shell\s*\{[^}]*background:\s*var\(--glass-bg\);[^}]*border-bottom:\s*1px solid var\(--glass-border\);[^}]*box-shadow:\s*var\(--shadow-card\);/);
  });
});

describe('G-07 / S-07b 去 122px 魔法数静态核查', () => {
  it('ui.css 不含 122px 预留，窄屏 Header 主行 flex 换行且返回链接流内右对齐', () => {
    expect(uiCss).not.toContain('122px');
    expect(uiCss).toMatch(/\.ui-page-header-main\s*\{[^}]*flex-wrap:\s*wrap;/);
    expect(uiCss).toMatch(/\.ui-page-header-main\s*>\s*\.ui-back-link:last-child\s*\{[^}]*margin-left:\s*auto;/);
    const mediaStart = uiCss.indexOf('@media (max-width: 800px)');
    expect(mediaStart).toBeGreaterThan(0);
    const mediaBlock = uiCss.slice(mediaStart);
    const mainRule = mediaBlock.match(/\.ui-page-header-main\s*\{([^}]*)\}/);
    expect(mainRule?.[1] ?? '').not.toContain('padding-right');
    expect(mediaBlock).not.toMatch(/\.ui-back-link[^\{]*\{[^}]*position:\s*absolute/);
  });
});
