import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import {
  PAPER_SCRIM_ALPHA,
  contrastRatio,
  materialTextBackground,
  parseCssColor,
  type RGB,
} from '../contrastMath';

const srcDir = resolve(process.cwd(), 'src');
const themesCss = readFileSync(resolve(srcDir, 'styles/themes.css'), 'utf-8');
const materialsCss = readFileSync(resolve(srcDir, 'styles/materials.css'), 'utf-8');
const tokensCss = readFileSync(resolve(srcDir, 'styles/tokens.css'), 'utf-8');

function parseVars(block: string): Record<string, string> {
  const out: Record<string, string> = {};
  const re = /--([\w-]+)\s*:\s*([^;]+);/g;
  let match: RegExpExecArray | null;
  while ((match = re.exec(block)) !== null) out[`--${match[1]}`] = match[2].trim();
  return out;
}

function blockVars(selector: string): Record<string, string> {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const m = themesCss.match(new RegExp(`${escaped}\\s*\\{([^}]+)\\}`));
  if (!m) throw new Error(`block not found: ${selector}`);
  return parseVars(m[1]);
}

const baseLight = blockVars(':root');
const darkBase = { ...baseLight, ...blockVars('[data-theme$="-dark"]') };
const themeDefs: Array<[string, Record<string, string>]> = [
  ['jade', baseLight],
  ['cranberry', { ...baseLight, ...blockVars('[data-theme="cranberry"]') }],
  ['jade-dark', darkBase],
  ['cranberry-dark', { ...darkBase, ...blockVars('[data-theme="cranberry-dark"]') }],
];

function resolveToken(vars: Record<string, string>, key: string): string {
  let v = vars[key];
  const seen = new Set<string>();
  while (v?.startsWith('var(--') && !seen.has(v)) {
    seen.add(v);
    v = vars[v.slice(4, -1).trim()];
  }
  return v;
}

const backgrounds: Array<[string, string]> = [
  ['pure-black', '#000000'],
  ['pure-white', '#FFFFFF'],
  ['mid-grey', '#808080'],
  ['earth-dark', '#3D615C'],
  ['earth-light', '#DCE5E8'],
  ['berry-deep', '#D31145'],
  ['berry-mist', '#F7D7E2'],
];

describe('G-02 material composited contrast across opacity and background extremes', () => {
  for (const [name, vars] of themeDefs) {
    it(`${name}: paper scrim keeps all text and focus/border tokens >= 4.5 / >= 3 for every opacity and background`, () => {
      const surface = parseCssColor(resolveToken(vars, '--surface'))!;
      const glassRgbMatch = resolveToken(vars, '--glass-rgb').match(/[\d.]+/g)!.map(Number);
      const scrimAlpha = PAPER_SCRIM_ALPHA;
      const opacities = [0, 0.25, 0.5, 1];
      const textTokens = ['--text', '--secondary', '--muted', '--primary', '--ok', '--warn', '--danger', '--info'];
      let worstText = Infinity;
      let worstNonText = Infinity;
      let worstDetail = '';

      for (const opacity of opacities) {
        for (const [bgName, hex] of backgrounds) {
          const under = parseCssColor(hex)!;
          const underRgb: RGB = [under.r, under.g, under.b];
          const bg = materialTextBackground(
            underRgb,
            { r: glassRgbMatch[0], g: glassRgbMatch[1], b: glassRgbMatch[2], a: opacity },
            [surface.r, surface.g, surface.b],
            scrimAlpha,
          );
          for (const token of textTokens) {
            const fg = parseCssColor(resolveToken(vars, token))!;
            const ratio = contrastRatio([fg.r, fg.g, fg.b], bg);
            if (ratio < worstText) {
              worstText = ratio;
              worstDetail = `${name} ${token} opacity=${opacity} bg=${bgName} ratio=${ratio.toFixed(3)}`;
            }
          }
          for (const token of ['--primary', '--line-strong']) {
            const fg = parseCssColor(resolveToken(vars, token))!;
            const ratio = contrastRatio([fg.r, fg.g, fg.b], bg);
            if (ratio < worstNonText) worstNonText = ratio;
          }
        }
      }
      expect(worstText, worstDetail).toBeGreaterThanOrEqual(4.5);
      expect(worstNonText, `${name} non-text min=${worstNonText.toFixed(3)}`).toBeGreaterThanOrEqual(3.0);
    });
  }

  it('solid Increase Contrast surface keeps text >= 4.5 (secondary/muted recorded) and non-text >= 3', () => {
    for (const [name, vars] of themeDefs) {
      const surface = parseCssColor(resolveToken(vars, '--surface'))!;
      const surfaceRgb: RGB = [surface.r, surface.g, surface.b];
      for (const token of ['--text', '--secondary', '--muted', '--primary']) {
        const fg = parseCssColor(resolveToken(vars, token))!;
        expect(contrastRatio([fg.r, fg.g, fg.b], surfaceRgb), `${name} ${token}`).toBeGreaterThanOrEqual(4.5);
      }
      for (const token of ['--line-strong', '--focus-ring']) {
        const fg = parseCssColor(resolveToken(vars, token))!;
        expect(contrastRatio([fg.r, fg.g, fg.b], surfaceRgb), `${name} ${token}`).toBeGreaterThanOrEqual(3.0);
      }
    }
  });

  it('materials.css implements @media (prefers-contrast: more) solid surface and no backdrop blur', () => {
    expect(materialsCss).toContain('@media (prefers-contrast: more)');
    const start = materialsCss.indexOf('@media (prefers-contrast: more)');
    const tail = materialsCss.slice(start);
    expect(tail).toMatch(/background-color:\s*var\(--surface\)\s*!important/);
    expect(tail).toMatch(/backdrop-filter:\s*none\s*!important/);
  });

  it('tokens.css defines formal z tokens and materials.css sets a paper scrim variable', () => {
    expect(tokensCss).toContain('--z-sticky: 500');
    expect(materialsCss).toContain('--mat-paper-scrim');
  });
});
