import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

const srcDir = resolve(process.cwd(), 'src');
const themesCss = readFileSync(resolve(srcDir, 'styles/themes.css'), 'utf-8');
const tokensCss = readFileSync(resolve(srcDir, 'styles/tokens.css'), 'utf-8');
const motionCss = readFileSync(resolve(srcDir, 'styles/motion.css'), 'utf-8');
const baseCss = readFileSync(resolve(srcDir, 'styles/base.css'), 'utf-8');
const uiCss = readFileSync(resolve(srcDir, 'components/ui/ui.css'), 'utf-8');

function relativeLuminance(hex: string): number {
  const clean = hex.trim().replace('#', '');
  const channels = [0, 2, 4].map((i) => parseInt(clean.slice(i, i + 2), 16) / 255);
  const linear = channels.map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2];
}

export function contrastRatio(fg: string, bg: string): number {
  const l1 = relativeLuminance(fg);
  const l2 = relativeLuminance(bg);
  return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
}

function parseVars(block: string): Record<string, string> {
  const out: Record<string, string> = {};
  const re = /--([\w-]+)\s*:\s*([^;]+);/g;
  let match: RegExpExecArray | null;
  while ((match = re.exec(block)) !== null) out[`--${match[1]}`] = match[2].trim();
  return out;
}

function themeVars(selector: string): Record<string, string> {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const m = themesCss.match(new RegExp(`${escaped}\\s*\\{([^}]+)\\}`));
  if (!m) throw new Error(`theme block not found: ${selector}`);
  return parseVars(m[1]);
}

const light = themeVars(':root');
const dark = { ...light, ...themeVars('[data-theme$="-dark"]') };
const themes = [
  light,
  { ...light, ...themeVars('[data-theme="cranberry"]') },
  dark,
  { ...dark, ...themeVars('[data-theme="cranberry-dark"]') },
].map((tokens: Record<string, string>) => Object.fromEntries(
  Object.entries(tokens).map(([name, value]) => [name, value.replace(/^var\((--[\w-]+)\)$/, (_, key) => tokens[key])]),
));
const stageTokens = parseVars(tokensCss.match(/:root\s*\{([^}]+)\}/)![1]);

describe('design token WCAG contrast and material rules', () => {
  it('computes known WCAG reference ratio correctly (black on white = 21)', () => {
    expect(contrastRatio('#000000', '#FFFFFF')).toBeCloseTo(21, 2);
  });

  it.each(themes.map((vars, idx) => ({ theme: ['jade', 'cranberry', 'jade-dark', 'cranberry-dark'][idx], vars })))(
    '$theme body text tokens meet >= 4.5:1 against bg and surface',
    ({ vars }) => {
      for (const key of ['--text', '--ink', '--secondary', '--muted']) {
        for (const bgKey of ['--bg', '--surface']) {
          expect(contrastRatio(vars[key], vars[bgKey]), `${key} on ${bgKey}`).toBeGreaterThanOrEqual(4.5);
        }
      }
    },
  );

  it.each(themes.map((vars, idx) => ({ theme: ['jade', 'cranberry', 'jade-dark', 'cranberry-dark'][idx], vars })))(
    '$theme semantic status colors meet >= 4.5:1 on soft and surface backgrounds',
    ({ vars }) => {
      for (const status of ['--ok', '--warn', '--danger', '--info', '--neutral']) {
        expect(contrastRatio(vars[status], vars[`${status}-soft`]), `${status} on soft`).toBeGreaterThanOrEqual(4.5);
        expect(contrastRatio(vars[status], vars['--surface']), `${status} on surface`).toBeGreaterThanOrEqual(4.5);
      }
    },
  );

  it.each(themes.map((vars, idx) => ({ theme: ['jade', 'cranberry', 'jade-dark', 'cranberry-dark'][idx], vars })))(
    '$theme focus ring tokens meet >= 3:1 and control border meets >= 3:1',
    ({ vars }) => {
      for (const bgKey of ['--bg', '--surface']) {
        expect(contrastRatio(vars['--focus-ring'], vars[bgKey]), `focus-ring on ${bgKey}`).toBeGreaterThanOrEqual(3);
        expect(contrastRatio(vars['--focus'], vars[bgKey]), `focus on ${bgKey}`).toBeGreaterThanOrEqual(3);
      }
      expect(contrastRatio(vars['--line-strong'], vars['--surface']), 'line-strong on surface').toBeGreaterThanOrEqual(3);
    },
  );

  it.each(themes.map((vars, idx) => ({ theme: ['jade', 'cranberry', 'jade-dark', 'cranberry-dark'][idx], vars })))(
    '$theme primary button label meets >= 4.5:1 on primary and primary-hover',
    ({ vars }) => {
      expect(contrastRatio(vars['--on-primary'], vars['--primary'])).toBeGreaterThanOrEqual(4.5);
      expect(contrastRatio(vars['--on-primary'], vars['--primary-hover'])).toBeGreaterThanOrEqual(4.5);
      expect(contrastRatio(vars['--primary'], vars['--bg'])).toBeGreaterThanOrEqual(4.5);
    },
  );

  it('white stage labels meet >= 4.5:1 on all seven bar colors', () => {
    for (const key of ['product', 'ui', 'fs', 'dev', 'st', 'uat', 'deploy']) {
      expect(contrastRatio(stageTokens[`--stage-${key}`], '#FFFFFF'), `stage ${key}`).toBeGreaterThanOrEqual(4.5);
    }
  });

  it('keeps glass only on .glass-surface, .surface-card solid without backdrop-filter', () => {
    const glassBlock = baseCss.match(/\.glass-surface\s*\{([^}]+)\}/)?.[1] ?? '';
    const cardBlock = baseCss.match(/\.surface-card\s*\{([^}]+)\}/)?.[1] ?? '';
    expect(glassBlock).toContain('backdrop-filter');
    expect(glassBlock).toContain('var(--glass-bg)');
    expect(cardBlock).toContain('background-color: var(--surface)');
    expect(cardBlock).not.toContain('backdrop-filter');
    expect(cardBlock).toContain('border-radius: var(--radius-card)');
  });

  it('motion tokens cover all required durations/easings and reduced-motion forces 1ms !important', () => {
    for (const token of ['--motion-instant: 150ms', '--motion-fast: 150ms', '--motion-base: 200ms', '--motion-slow: 220ms']) {
      expect(motionCss).toContain(token);
    }
    expect(motionCss).toContain('prefers-reduced-motion: reduce');
    expect(motionCss).toContain('animation-duration: 1ms !important');
    expect(motionCss).toContain('transition-duration: 1ms !important');
    expect(motionCss).toContain('html.reduce-motion *');
    expect(motionCss).toContain('html.reduce-motion .drawer-panel--stacked-under');
    expect(baseCss).toContain('html.reduce-motion *');
    expect(baseCss).toContain('2px solid var(--focus-ring)');
  });

  it('ui.css uses CSS variables for colors, durations and radii (no hardcoded hex colors)', () => {
    expect(uiCss).not.toMatch(/#[0-9A-Fa-f]{3,8}\b/);
    expect(uiCss).not.toMatch(/\d+ms\b/);
  });
});
