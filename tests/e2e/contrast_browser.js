window.__contrastTool = (() => {
  const colorCanvas = document.createElement('canvas');
  colorCanvas.width = 1;
  colorCanvas.height = 1;
  const cctx = colorCanvas.getContext('2d', { willReadFrequently: true });

  function parseColor(str) {
    if (!str || str === 'none' || str === 'transparent') return { r: 0, g: 0, b: 0, a: 0 };
    cctx.clearRect(0, 0, 1, 1);
    cctx.fillStyle = '#010203';
    cctx.fillStyle = str;
    cctx.fillRect(0, 0, 1, 1);
    const d = cctx.getImageData(0, 0, 1, 1).data;
    return { r: d[0], g: d[1], b: d[2], a: d[3] / 255 };
  }

  function sourceOver(under, over) {
    const a = over.a;
    return [
      a * over.r + (1 - a) * under[0],
      a * over.g + (1 - a) * under[1],
      a * over.b + (1 - a) * under[2],
    ];
  }

  function sourceOverColor(underRgb, fg) {
    return sourceOver(underRgb, fg);
  }

  function linearize(ch255) {
    const c = ch255 / 255;
    return c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
  }

  function luminance(rgb) {
    const r = linearize(rgb[0]);
    const g = linearize(rgb[1]);
    const b = linearize(rgb[2]);
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  }

  function ratio(fg, bg) {
    const l1 = luminance(fg);
    const l2 = luminance(bg);
    return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
  }

  function toHex(rgb) {
    return '#' + rgb.map((v) => Math.round(Math.max(0, Math.min(255, v))).toString(16).padStart(2, '0')).join('');
  }

  function splitTopLevel(str) {
    const out = [];
    let depth = 0;
    let start = 0;
    for (let i = 0; i < str.length; i += 1) {
      const ch = str[i];
      if (ch === '(') depth += 1;
      else if (ch === ')') depth -= 1;
      else if (ch === ',' && depth === 0) {
        out.push(str.slice(start, i).trim());
        start = i + 1;
      }
    }
    const tail = str.slice(start).trim();
    if (tail) out.push(tail);
    return out;
  }

  function gradientLayers(bgImage) {
    if (!bgImage || bgImage === 'none') return [];
    const result = [];
    const re = /(?:repeating-)?linear-gradient\(/g;
    let m;
    while ((m = re.exec(bgImage)) !== null) {
      let depth = 1;
      let i = m.index + m[0].length;
      const start = i;
      while (i < bgImage.length && depth > 0) {
        if (bgImage[i] === '(') depth += 1;
        else if (bgImage[i] === ')') depth -= 1;
        i += 1;
      }
      const inner = bgImage.slice(start, i - 1);
      const parts = splitTopLevel(inner);
      const colors = [];
      for (const part of parts) {
        if (/^(to\s|[-+]?[\d.]+(deg|turn|rad))/.test(part.trim())) continue;
        const cleaned = part.trim().replace(/\s+[-+]?[\d.]+%\s*$/, '').replace(/\s+[-+]?[\d.]+px\s*$/, '');
        const col = parseColor(cleaned);
        if (col.a > 0 || cleaned.includes('transparent')) colors.push(col);
      }
      if (colors.length) {
        const avg = {
          r: colors.reduce((s, c) => s + c.r, 0) / colors.length,
          g: colors.reduce((s, c) => s + c.g, 0) / colors.length,
          b: colors.reduce((s, c) => s + c.b, 0) / colors.length,
          a: colors.reduce((s, c) => s + c.a, 0) / colors.length,
        };
        if (avg.a > 0) result.unshift(avg);
      }
      re.lastIndex = i;
    }
    return result;
  }

  function styleBgLayers(cs) {
    const layers = [];
    const bg = parseColor(cs.backgroundColor);
    if (bg.a > 0) layers.push(bg);
    const grads = gradientLayers(cs.backgroundImage);
    for (const g of grads) if (g.a > 0) layers.push(g);
    return layers;
  }

  function isVisible(el) {
    if (!el || !(el instanceof Element)) return false;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' || Number(cs.opacity) === 0) return false;
    const r = el.getBoundingClientRect();
    return r.width > 0.5 && r.height > 0.5;
  }

  function ancestorChain(el, includeSelfBg = true) {
    const chain = [];
    let cur = el;
    while (cur && cur instanceof Element) {
      chain.unshift(cur);
      if (cur === document.documentElement) break;
      cur = cur.parentElement;
    }
    const layers = [];
    chain.forEach((node, idx) => {
      if (!includeSelfBg && node === el) return;
      const cs = getComputedStyle(node);
      const own = styleBgLayers(cs);
      for (const l of own) layers.push(l);
      if (node.classList && node.classList.contains('board-tools')) {
        const before = getComputedStyle(node, '::before');
        const pl = styleBgLayers(before);
        layers.push(...pl);
      }
    });
    return layers;
  }

  let wpCanvas = null;
  let wpKey = '';
  function wallpaperSampler() {
    const img = document.querySelector('img.home-wallpaper');
    if (!img || !img.naturalWidth || !isVisible(img)) return null;
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const key = `${img.currentSrc || img.src}|${vw}x${vh}`;
    if (wpCanvas && wpKey === key) return wpCanvas;
    const c = document.createElement('canvas');
    c.width = vw;
    c.height = vh;
    const cx = c.getContext('2d', { willReadFrequently: true });
    const box = img.getBoundingClientRect();
    const scale = Math.max(box.width / img.naturalWidth, box.height / img.naturalHeight);
    const dw = img.naturalWidth * scale;
    const dh = img.naturalHeight * scale;
    const dx = box.left + (box.width - dw) / 2;
    const dy = box.top;
    try {
      cx.drawImage(img, dx, dy, dw, dh);
    } catch (e) {
      return null;
    }
    wpCanvas = c;
    wpKey = key;
    return c;
  }

  function underSamples(el) {
    const samples = [[0, 0, 0], [255, 255, 255]];
    const r = el.getBoundingClientRect();
    const wp = wallpaperSampler();
    if (wp) {
      const cx = wp.getContext('2d', { willReadFrequently: true });
      const points = [0.15, 0.5, 0.85];
      for (const px of points) {
        for (const py of points) {
          const x = Math.max(0, Math.min(wp.width - 1, Math.round(r.left + r.width * px)));
          const y = Math.max(0, Math.min(wp.height - 1, Math.round(r.top + r.height * py)));
          const d = cx.getImageData(x, y, 1, 1).data;
          samples.push([d[0], d[1], d[2]]);
        }
      }
    } else {
      const bodyBg = parseColor(getComputedStyle(document.body).backgroundColor);
      if (bodyBg.a > 0) samples.push(sourceOver([255, 255, 255], bodyBg));
    }
    return samples;
  }

  function measureColorOver(el, fgCss, excludeSelfBg) {
    const layers = ancestorChain(el, !excludeSelfBg);
    const fg = parseColor(fgCss);
    const samples = underSamples(el);
    let minR = Infinity;
    let best = null;
    for (const u of samples) {
      let bg = u;
      for (const l of layers) bg = sourceOver(bg, l);
      const fgC = fg.a >= 0.999 ? [fg.r, fg.g, fg.b] : sourceOverColor(bg, fg);
      const rr = ratio(fgC, bg);
      if (rr < minR) {
        minR = rr;
        best = { ratio: Number(rr.toFixed(2)), fg: toHex(fgC), bg: toHex(bg) };
      }
    }
    return best;
  }

  function textTargetsIn(selector, scope) {
    const roots = Array.from(document.querySelectorAll(selector));
    const out = [];
    const seen = new Set();
    const carrierSel = 'h1,h2,h3,h4,h5,p,span,button,a,label,strong,td,th,li,output,input,textarea,select,legend,summary';
    for (const root of roots) {
      const candidates = scope === 'self'
        ? (root.matches(carrierSel) ? [root] : [])
        : Array.from(root.querySelectorAll(carrierSel));
      for (const el of candidates) {
        if (seen.has(el) || !isVisible(el)) continue;
        const tag = el.tagName;
        const hasDirectText = Array.from(el.childNodes).some((n) => n.nodeType === Node.TEXT_NODE && n.textContent.trim());
        if (!hasDirectText && !['INPUT', 'TEXTAREA', 'SELECT'].includes(tag)) continue;
        seen.add(el);
        out.push(el);
      }
    }
    return out;
  }

  function measureRegion(region) {
    const els = textTargetsIn(region.selector, region.scope || 'within');
    let minText = Infinity;
    let minInfo = null;
    let count = 0;
    let inputValueCount = 0;
    let placeholderCount = 0;
    const textThreshold = region.textThreshold || 4.5;
    for (const el of els.slice(0, region.limit || 150)) {
      const cs = getComputedStyle(el);
      const label = (el.innerText || el.value || el.placeholder || el.tagName).toString().trim().slice(0, 40);
      if (['INPUT', 'TEXTAREA'].includes(el.tagName)) {
        const valR = measureColorOver(el, cs.color, false);
        count += 1;
        inputValueCount += 1;
        if (valR.ratio < minText) { minText = valR.ratio; minInfo = { ...valR, selector: region.name, kind: 'input-value', label }; }
        if (el.placeholder && el.placeholder.trim()) {
          const phR = measureColorOver(el, getComputedStyle(el, '::placeholder').color, false);
          count += 1;
          placeholderCount += 1;
          if (phR.ratio < minText) { minText = phR.ratio; minInfo = { ...phR, selector: region.name, kind: 'placeholder', label: el.placeholder.slice(0, 30) }; }
        }
      } else {
        const r = measureColorOver(el, cs.color, false);
        count += 1;
        if (r.ratio < minText) { minText = r.ratio; minInfo = { ...r, selector: region.name, kind: 'text', label }; }
      }
    }
    return {
      name: region.name || '',
      count, inputValueCount, placeholderCount,
      minText: count ? Number(minText.toFixed(2)) : null,
      minInfo,
      pass: count > 0 && minText >= textThreshold,
      textThreshold,
    };
  }

  function measureFocus(focusSelector) {
    const el = focusSelector === ':focus' ? document.activeElement : document.querySelector(focusSelector);
    if (!el || !isVisible(el)) return { error: 'focus-target-missing:' + focusSelector };
    el.focus({ preventScroll: true });
    const cs = getComputedStyle(el);
    const w = parseFloat(cs.outlineWidth);
    const outlineStyle = cs.outlineStyle;
    const r = measureColorOver(el, cs.outlineColor, true);
    return { ...r, width: w, style: outlineStyle, focusVisible: el.matches(':focus-visible'), pass: w >= 2 && outlineStyle !== 'none' && r.ratio >= 3 };
  }

  function measureBorder(selector) {
    const els = Array.from(document.querySelectorAll(selector)).filter(isVisible).slice(0, 12);
    let minR = Infinity;
    let info = null;
    for (const el of els) {
      const cs = getComputedStyle(el);
      const bw = parseFloat(cs.borderTopWidth);
      if (!(bw > 0) || cs.borderTopStyle === 'none') continue;
      const r = measureColorOver(el, cs.borderTopColor, true);
      if (r.ratio < minR) {
        minR = r.ratio;
        info = { ...r, selector, width: bw };
      }
    }
    return { min: info, pass: info ? minR >= 3 : null };
  }

  function alphaOf(colorStr) {
    return Number(parseColor(colorStr).a.toFixed(4));
  }

  return { auditRegion: measureRegion, measureFocus, measureBorder, alphaOf, parseColor, ratio };
})();
