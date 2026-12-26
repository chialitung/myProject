export type RGB = [number, number, number];

export interface RGBA {
  r: number;
  g: number;
  b: number;
  a: number;
}

export const PAPER_SCRIM_ALPHA = 0.94;

export function parseCssColor(input: string): RGBA | null {
  const s = input.trim().toLowerCase();
  if (s === 'transparent') return { r: 0, g: 0, b: 0, a: 0 };
  if (s.startsWith('#')) {
    const hex = s.slice(1);
    if (hex.length === 3 || hex.length === 4) {
      const r = parseInt(hex[0] + hex[0], 16);
      const g = parseInt(hex[1] + hex[1], 16);
      const b = parseInt(hex[2] + hex[2], 16);
      const a = hex.length === 4 ? parseInt(hex[3] + hex[3], 16) / 255 : 1;
      return { r, g, b, a };
    }
    if (hex.length === 6 || hex.length === 8) {
      return {
        r: parseInt(hex.slice(0, 2), 16),
        g: parseInt(hex.slice(2, 4), 16),
        b: parseInt(hex.slice(4, 6), 16),
        a: hex.length === 8 ? parseInt(hex.slice(6, 8), 16) / 255 : 1,
      };
    }
    return null;
  }
  const fn = s.startsWith('rgba(') || s.startsWith('rgb(') || s.startsWith('color(srgb ');
  if (!fn) return null;
  if (s.startsWith('color(srgb ')) {
    const inner = s.slice('color(srgb '.length).replace(/\)$/, '');
    const parts = inner.split('/').map((part) => part.trim().split(/\s+/).map(Number));
    const rgb = parts[0].map((v) => Math.min(255, Math.max(0, v * 255)));
    const a = parts[1] ? (parts[1][0] > 1 ? parts[1][0] / 100 : parts[1][0]) : 1;
    return { r: rgb[0], g: rgb[1], b: rgb[2], a };
  }
  const inner = s.slice(s.indexOf('(') + 1).replace(/\)$/, '').replace(/\//g, ' ');
  const nums = inner.split(/[\s,]+/).filter(Boolean).map((token) =>
    token.endsWith('%') ? (parseFloat(token) / 100) * 255 : parseFloat(token),
  );
  if (nums.length < 3 || nums.some((n) => Number.isNaN(n))) return null;
  let alpha = nums.length >= 4 ? nums[3] : 1;
  if (/%/.test(inner.split(/[\s,]+/).pop() || '')) alpha = parseFloat(inner.split(/[\s,]+/).pop()!) / 100;
  return { r: nums[0], g: nums[1], b: nums[2], a: alpha };
}

export function sourceOver(under: RGB, over: RGBA): RGB {
  return [
    over.a * over.r + (1 - over.a) * under[0],
    over.a * over.g + (1 - over.a) * under[1],
    over.a * over.b + (1 - over.a) * under[2],
  ];
}

export function compositeBottomUp(under: RGB, layersBottomUp: RGBA[]): RGB {
  return layersBottomUp.reduce((acc, layer) => sourceOver(acc, layer), under);
}

function linearize(channel255: number): number {
  const c = channel255 / 255;
  return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
}

export function relativeLuminance(rgb: RGB): number {
  const [r, g, b] = rgb.map(linearize);
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

export function contrastRatio(fg: RGB, bg: RGB): number {
  const l1 = relativeLuminance(fg);
  const l2 = relativeLuminance(bg);
  return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
}

export function materialTextBackground(under: RGB, glass: RGBA, surface: RGB, scrimAlpha = PAPER_SCRIM_ALPHA): RGB {
  const afterGlass = sourceOver(under, glass);
  return sourceOver(afterGlass, { r: surface[0], g: surface[1], b: surface[2], a: scrimAlpha });
}
