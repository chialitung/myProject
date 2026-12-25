"""Offline HTML/Markdown rendering for finalized weekly reports (v09 two-page template, strict CSP)."""

from __future__ import annotations

import base64
import hashlib
import html
import json
from datetime import date, timedelta

from app.modules.reports.domain.weekly import STAGE_COLORS, build_weekly, chart, choose

WEEKLY_SCRIPT = r"""
const slides = [...document.querySelectorAll('.slide')];
const prev = document.querySelector('#prev');
const next = document.querySelector('#next');
const page = document.querySelector('#page');
const full = document.querySelector('#full');
const inspect = document.querySelector('#inspect');
const projection = document.querySelector('#projection');
const tip = document.querySelector('#tip');
projection.hidden = location.hash !== '#check';
const contentAreas = slides.map(slide => slide.querySelector('.slide-content'));
let index = 0, activeBar;
function hideTip() {
  if (activeBar) activeBar.classList.remove('active');
  activeBar = null;
  tip.hidden = true;
}
function showTip(bar) {
  hideTip();
  activeBar = bar;
  bar.classList.add('active');
  tip.textContent = bar.getAttribute('aria-label');
  tip.hidden = false;
  const rect = bar.querySelector('.bar-label').getBoundingClientRect();
  tip.style.left = Math.max(8, Math.min(innerWidth-tip.offsetWidth-8, (rect.left+rect.right-tip.offsetWidth)/2))+'px';
  const top = rect.top - tip.offsetHeight - 9;
  tip.style.top = (top < 8 ? rect.bottom+9 : top)+'px';
}
document.addEventListener('focusin', event => {
  const bar = event.target.closest('.bar');
  if (bar) showTip(bar);
  else hideTip();
});
document.addEventListener('focusout', hideTip);
document.addEventListener('pointerdown', event => {
  const bar = event.target.closest('.bar');
  if (bar) showTip(bar);
  else hideTip();
});
document.addEventListener('scroll', hideTip, true);
function explainScale(content, fitScale) {
  if (projection.hidden) return;
  const text = ['.bar-label','.axis span','.axis em','.missing','.empty','.row strong','.takeaway',
    '.work h2 span','.work-meta','.work-title','.work-detail','.risk-meta','dl'];
  const sizes = text.map(selector => content.querySelector(selector)).filter(node => node && node.textContent.trim())
    .map(node => parseFloat(getComputedStyle(node).fontSize)*fitScale);
  const deckScale = Math.min(innerWidth/1600,innerHeight/900);
  const pixels = Math.min(21,...sizes)*deckScale;
  const mode = inspect.hidden ? '' : ' · Z '+(fitScale<1?'放大':'恢复整页');
  projection.textContent = '第 '+(index+1)+' 页 · 正文缩放 '+Math.round(fitScale*100)+'% · 最小文字约 '
    + pixels.toFixed(1)+' CSS px'+mode+' · ← → 翻页 · 悬停底部显示操作 · V 隐藏提示';
}
function fitContent() {
  const content = contentAreas[index], slide = slides[index];
  const enlarged = slide.classList.contains('inspect');
  slide.classList.remove('compact');
  content.style.removeProperty('--density');
  content.style.removeProperty('--content-scale');
  if (!content.offsetHeight) return;
  if (!enlarged && content.offsetTop+content.offsetHeight>slide.clientHeight) slide.classList.add('compact');
  if (!enlarged && index === 1) {
    const available = slide.clientHeight - content.offsetTop;
    if (content.offsetHeight > available) {
      let low = 0.68, high = 1;
      for (let step = 0; step < 10; step += 1) {
        const mid = (low + high) / 2;
        content.style.setProperty('--density', String(mid));
        if (content.offsetHeight <= available) low = mid;
        else high = mid;
      }
      content.style.setProperty('--density', String(low));
    }
  }
  const scale = Math.min(1,(slide.clientHeight-content.offsetTop)/content.offsetHeight);
  content.style.setProperty('--content-scale', scale);
  content.dataset.fitState = content.offsetHeight + ':' + content.style.getPropertyValue('--density') + ':' + scale;
  inspect.hidden = !enlarged && scale >= 1;
  inspect.setAttribute('aria-pressed', String(enlarged));
  inspect.textContent = enlarged ? '恢复整页 (Z)' : '放大阅读 (Z)';
  explainScale(content,enlarged?1:scale);
}
inspect.onclick = () => {
  hideTip();
  slides[index].scrollTop = 0;
  slides[index].classList.toggle('inspect');
  fitContent();
};
function show(target) {
  hideTip();
  slides[index].classList.remove('inspect');
  slides[index].scrollTop = 0;
  index = Math.max(0, Math.min(target, slides.length - 1));
  slides.forEach((slide, position) => { slide.hidden = position !== index; });
  prev.disabled = index === 0;
  next.disabled = index === slides.length - 1;
  page.textContent = (index + 1) + ' / ' + slides.length;
  fitContent();
}
function fit() {
  hideTip();
  document.documentElement.style.setProperty('--scale', Math.min(innerWidth / 1600, innerHeight / 900));
  fitContent();
}
prev.onclick = () => show(index - 1);
next.onclick = () => show(index + 1);
full.hidden = !document.fullscreenEnabled;
full.onclick = async () => {
  try {
    if (document.fullscreenElement) await document.exitFullscreen();
    else await document.documentElement.requestFullscreen();
  } catch {
    full.textContent = '可按 F11 全屏';
  }
};
document.addEventListener('fullscreenchange', () => {
  full.textContent = document.fullscreenElement ? '退出全屏' : '全屏';
});
document.addEventListener('keydown', event => {
  if (event.altKey || event.ctrlKey || event.metaKey) return;
  if (event.key === 'Escape') hideTip();
  if (event.key.toLowerCase() === 'v' && !event.repeat) {
    projection.hidden = !projection.hidden;
    fitContent();
  }
  if (event.key.toLowerCase() === 'z' && !event.repeat && !inspect.hidden) inspect.click();
  if (['ArrowLeft','PageUp'].includes(event.key)) { event.preventDefault(); show(index - 1); }
  if (['ArrowRight','PageDown'].includes(event.key)) { event.preventDefault(); show(index + 1); }
});
window.addEventListener('resize', fit);
if (typeof ResizeObserver !== 'undefined') {
  const observer = new ResizeObserver(() => {
    const content = contentAreas[index];
    const state = content.offsetHeight + ':' + content.style.getPropertyValue('--density') + ':' + content.style.getPropertyValue('--content-scale');
    if (content.dataset.fitState !== state) fitContent();
  });
  contentAreas.forEach(content => observer.observe(content));
}
document.documentElement.classList.add('presenting');
fit();
show(0);
"""
_SCRIPT_HASH = base64.b64encode(hashlib.sha256(WEEKLY_SCRIPT.encode("utf-8")).digest()).decode()
CSP_HEADER = (
    f"default-src 'none'; script-src 'sha256-{_SCRIPT_HASH}'; "
    "style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"
)
CSP_META = CSP_HEADER

CSS = """
*{box-sizing:border-box}
html,body{margin:0;width:100%;height:100%;overflow:hidden}
body{background:#0c1b28;color:#152b3a;overflow-wrap:anywhere;font-family:KaiTi,"楷体",STKaiti,"华文楷体","Kaiti SC","AR PL UKai CN",DFKai-SB,"Noto Serif CJK SC",serif}
h1,h2,h3,p,dl,dd{margin:0}
.deck{position:absolute;left:50%;top:50%;width:1600px;height:900px;transform:translate(-50%,-50%) scale(var(--scale,1));background:#f3f6f7}
.report-header{position:absolute;inset:28px 64px auto;height:43px;display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid #cbd7dd;font-size:21px;line-height:1.2;font-weight:700;color:#385663;white-space:nowrap;font-variant-numeric:tabular-nums}
.report-header span:first-child{overflow:hidden;text-overflow:ellipsis;max-width:70%}
.slide{position:absolute;inset:93px 64px 94px}
.slide h1{width:1472px;font-size:36px;line-height:45px;margin-bottom:19px}
.slide .summary-title{font-size:32px;line-height:40px;text-wrap:balance}
.slide-content{display:flow-root;width:1472px;transform:scale(var(--content-scale,1));transform-origin:top center}
.slide.inspect{overflow:auto;right:34px}
.inspect .slide-content{transform:none}
.chart,.work,.risk{background:#fff;border:1px solid #d6e1e5;border-radius:12px}
.chart-head,.row{display:grid;grid-template-columns:minmax(0,1fr) 1265px}
.chart-head{height:64px;border-radius:12px 12px 0 0;background:#f8f9fc;color:#46576a;border-bottom:1px solid #d6e1e5}
.module,.chart-head>strong{display:flex;flex-direction:column;justify-content:center;padding:5px 12px 5px 20px;border-right:1px solid #d6e1e5;font-size:23px;line-height:1.15}
.axis,.track{position:relative}
.axis span,.axis b,.axis em{position:absolute;white-space:nowrap;transform:translateX(-50%);font-size:17px;line-height:20px}
.axis b{top:0;color:#25384b}
.axis span{bottom:0}
.axis em{top:21px;left:clamp(62px,var(--report-day),100% - 62px);color:#9a410a;font-size:16px;font-weight:700;font-style:normal;background:#ffedd8;border-radius:4px;padding:0 7px}
.row:not(:last-child){border-bottom:1px solid #e4e9ef}
.track{display:flex;align-items:center;isolation:isolate;min-width:0}
.track>i{position:absolute;top:0;bottom:0;border-left:1px solid #edf0f4;pointer-events:none}
.track .quarter{border-color:#d7e0ea}
.track .cut{border-left:2px solid #f97316;left:var(--report-day);z-index:1}
.bar{position:absolute;top:calc(50% - 11px);height:22px;cursor:help}
.bar::before{content:"";position:absolute;inset:0;border-radius:4px;background:var(--bar);mix-blend-mode:multiply}
.bar.done::before{background:color-mix(in srgb,var(--bar) 45%,white)}

.bar-label{position:absolute;z-index:2;transform:translate(-50%,-50%);font-size:15px;font-weight:750;line-height:16px;color:#fff;white-space:nowrap;padding:1px 2px;border-radius:3px}
.done .bar-label,.estimated .bar-label{color:#152b3a}
.label-outside .bar-label{color:color-mix(in srgb,var(--bar) 78%,#112336);background:#fff}
.bar:hover,.bar:focus-visible,.bar.active,.bar:is(:hover,:focus-visible,.active) .bar-label{outline:2px solid #152b3a;outline-offset:1px}
.bar:is(:hover,:focus-visible,.active)::before{mix-blend-mode:normal}
#tip{position:fixed;z-index:10;pointer-events:none;padding:7px 11px;max-width:calc(100vw - 16px);background:#142f3f;color:white;border-radius:6px;font-size:clamp(15px,1.1vw,21px);line-height:1.4;box-shadow:0 2px 10px #18304433}
.missing{font-size:16px;line-height:1.3;color:#596d79}
.module .missing{margin-top:3px}
.track .missing{position:relative;z-index:2;background:#fff;padding:3px 8px;margin-left:12px}
.empty{font-size:19px;color:#596d79;padding:14px 18px}
.takeaway{margin-top:16px;border-left:5px solid #2563eb;background:#e9effb;padding:12px 16px;font-size:22px;line-height:1.35}
@keyframes report-fade{from{opacity:0}to{opacity:1}}
.weeks,.risks{display:grid;gap:calc(18px * var(--density,1))}
.weeks{grid-template-columns:minmax(0,1fr) minmax(0,1.06fr) minmax(0,1fr);align-items:stretch}
.risks{grid-template-columns:repeat(2,minmax(0,1fr))}
.work{position:relative;padding:calc(15px * var(--density,1)) calc(18px * var(--density,1)) calc(11px * var(--density,1));border:1px solid var(--theme-line);border-radius:calc(14px * var(--density,1));background:var(--theme-paper);box-shadow:0 calc(12px * var(--density,1)) calc(28px * var(--density,1)) calc(-24px * var(--density,1)) rgba(var(--theme-ink-rgb),.42);transition:border-color .25s cubic-bezier(.16,1,.3,1),box-shadow .25s cubic-bezier(.16,1,.3,1);animation:report-fade .35s ease-out both}
.work:nth-child(2){background:var(--theme-accent-wash);border-top:3px solid var(--theme-primary);padding-top:calc(12px * var(--density,1));animation-delay:.05s}
.work:nth-child(3){animation-delay:.1s}
.work:hover{border-color:var(--theme-accent-border);box-shadow:0 calc(16px * var(--density,1)) calc(32px * var(--density,1)) calc(-24px * var(--density,1)) rgba(var(--theme-ink-rgb),.5)}
.work h2{display:flex;justify-content:space-between;align-items:center;gap:calc(8px * var(--density,1));font-family:system-ui,-apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;font-size:calc(23px * var(--density,1));font-weight:750;letter-spacing:.01em;margin-bottom:calc(4px * var(--density,1));padding-bottom:calc(8px * var(--density,1));border-bottom:1px solid var(--theme-line-soft);line-height:1.2}
.work h2 span{flex:none;font-family:inherit;font-size:calc(14px * var(--density,1));font-weight:600;color:var(--theme-muted);font-variant-numeric:tabular-nums}
.work-items{list-style:none;margin:calc(3px * var(--density,1)) 0 0;padding:0}
.work-items li{display:grid;grid-template-columns:calc(104px * var(--density,1)) minmax(0,1fr);gap:calc(10px * var(--density,1));margin-inline:calc(-4px * var(--density,1));padding:calc(10px * var(--density,1)) calc(4px * var(--density,1));border-top:1px solid var(--theme-line-soft);border-radius:calc(6px * var(--density,1));transition:background-color .2s cubic-bezier(.16,1,.3,1)}
.work-items li:first-child{border-top:0}
.work-items li:hover{background:var(--theme-accent-wash)}
.work-items li.empty{display:block;border-top:0;background:var(--theme-neutral);text-align:center}
.work-meta{display:grid;align-content:start;justify-items:start;gap:calc(5px * var(--density,1));font-family:system-ui,-apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;font-size:calc(16px * var(--density,1));line-height:1.2}
.status{display:inline-flex;align-items:center;background:#e9f3ef;color:#185f57;font-weight:700;border-radius:5px;padding:calc(3px * var(--density,1)) calc(5px * var(--density,1));letter-spacing:.02em;cursor:help}
.future{background:#e7efff;color:#194c91}
.late{background:#fff0d7;color:#75370a}
.work-tags{display:grid;justify-items:start;gap:calc(4px * var(--density,1));margin-top:calc(1px * var(--density,1))}
.work-title{display:block;font-size:calc(20px * var(--density,1));font-weight:700;letter-spacing:.005em;line-height:1.3}
.tag{display:inline-block;flex:none;padding:calc(2px * var(--density,1)) calc(6px * var(--density,1));border:1px solid var(--theme-line);border-radius:5px;font-family:system-ui,-apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;font-size:max(13px,calc(14px * var(--density,1)));font-weight:650;line-height:calc(17px * var(--density,1));letter-spacing:.02em;white-space:nowrap}
.tag.module{background:var(--theme-neutral);border-color:var(--theme-line-soft);color:var(--theme-secondary);white-space:normal;overflow-wrap:anywhere}
.tag.stage{background:var(--theme-paper);border-color:var(--theme-accent-border);color:var(--theme-primary-text);font-size:max(13px,calc(13px * var(--density,1)));letter-spacing:.04em}
.work-detail{display:block;color:#38515f;font-size:calc(18px * var(--density,1));line-height:1.44;margin-top:calc(5px * var(--density,1))}
.work-detail em{font-style:normal;color:#75400f}
.risk-heading{display:flex;align-items:center;gap:calc(12px * var(--density,1));font-size:calc(24px * var(--density,1));margin:calc(18px * var(--density,1)) 0 calc(9px * var(--density,1));color:var(--theme-ink);animation:report-fade .35s .1s ease-out both}
.risk-heading::after{content:"";height:1px;flex:1;background:var(--theme-line)}
.risk{position:relative;overflow:hidden;padding:calc(14px * var(--density,1)) calc(18px * var(--density,1)) calc(16px * var(--density,1));border:1px solid #bfd9d1;border-radius:calc(14px * var(--density,1));background:#e7f3ee;box-shadow:0 calc(12px * var(--density,1)) calc(28px * var(--density,1)) calc(-24px * var(--density,1)) rgba(var(--theme-ink-rgb),.34);transition:border-color .25s cubic-bezier(.16,1,.3,1),box-shadow .25s cubic-bezier(.16,1,.3,1);animation:report-fade .35s .14s ease-out both}
.risk::before{content:"";position:absolute;inset:0 auto 0 0;width:3px;background:#4f927f}
.risk:hover{border-color:#8fb9ab;box-shadow:0 calc(16px * var(--density,1)) calc(32px * var(--density,1)) calc(-24px * var(--density,1)) rgba(var(--theme-ink-rgb),.42)}
.risk.open{background:#fff3e4;border-color:#e8c79e}
.risk.open::before{background:#c08a4a}
.risk.open:hover{border-color:#d8ab75}
.risk h3{display:flex;align-items:flex-start;gap:calc(12px * var(--density,1));min-height:2.54em;font-size:calc(22px * var(--density,1));margin-bottom:calc(6px * var(--density,1));line-height:1.27}
.risk h3 span{flex:none;margin-top:calc(1px * var(--density,1));padding:calc(2px * var(--density,1)) calc(6px * var(--density,1));border-radius:4px;background:#f4faf7;color:#185f57;font-family:system-ui,-apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;font-size:.78em}
.risk.open h3 span{background:#fff8ed;color:#79420f}
.risk-meta{display:grid;grid-template-columns:max-content minmax(0,1fr);align-items:baseline;gap:calc(16px * var(--density,1));margin:0 0 calc(9px * var(--density,1));color:#435a67;font-family:system-ui,-apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;font-size:calc(16px * var(--density,1));line-height:1.2}
.risk-meta span+span{border-left:1px solid #9fb4b8;padding-left:calc(16px * var(--density,1))}
.risk-meta b{color:#79420f}
dl{display:grid;grid-template-columns:calc(83px * var(--density,1)) minmax(0,1fr);gap:calc(6px * var(--density,1)) calc(10px * var(--density,1));font-size:calc(18px * var(--density,1));line-height:1.4}
dt{font-family:system-ui,-apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;font-size:.88em;font-weight:650;color:#49606c}
dd{min-width:0}
.compact h1{margin-bottom:11px}
.compact .takeaway{margin-top:10px;padding-block:8px}
.compact .work-items li{padding-block:calc(6px * var(--density,1))}
.compact .work-title{font-size:calc(19px * var(--density,1))}
.compact .work-detail{font-size:calc(18px * var(--density,1))}
.compact .tag{font-size:13px;line-height:16px;padding:calc(1px * var(--density,1)) calc(5px * var(--density,1))}
.compact .work,.compact .risk{padding-block:calc(8px * var(--density,1))}
.compact .risk-heading{margin:calc(10px * var(--density,1)) 0 calc(5px * var(--density,1))}
footer{position:absolute;inset:auto 0 0;height:82px;padding:0 64px 22px;display:flex;align-items:center;justify-content:flex-end;gap:20px;color:#49606c;font-size:18px}
#projection{margin-right:auto;line-height:1.45;font:17px/1.45 system-ui,sans-serif;color:#385663}
nav{display:flex;align-items:center;gap:12px;white-space:nowrap}
button{font:inherit;font-weight:700;padding:8px 16px;border:1px solid #acbec7;border-radius:8px;background:white;color:#173647;cursor:pointer;transition:transform .18s cubic-bezier(.16,1,.3,1),background-color .18s,border-color .18s,color .18s}
button:enabled:active{transform:translateY(1px)}
button.main{background:#163748;color:white}
button:disabled{opacity:.4;cursor:default}
button:focus-visible{outline:3px solid #188a75;outline-offset:3px}
@media (hover:hover){footer nav{opacity:0;pointer-events:none;transition:opacity .15s ease}
footer:hover nav,footer:focus-within nav{opacity:1;pointer-events:auto}}
@media (prefers-reduced-motion:reduce){.work,.risk,.risk-heading{animation:none}footer nav,button{transition:none}}

/* Shared chrome, not business status. Default is the board's original teal.
   Opt in to these tokens in each surface; no blanket repaint of archived documents. */
:root {
  --theme-primary:#006D68;
  --theme-primary-hover:#005653;
  --theme-primary-text:#005653;
  --theme-accent-soft:#ECF7F5;
  --theme-accent-strong:#D8EFEB;
  --theme-accent-wash:#F6FBFA;
  --theme-accent-border:#A8C7C7;
  --theme-focus:#1782AC;
  --theme-ink:#103D46;
  --theme-body-text:#162E37;
  --theme-secondary:#485F69;
  --theme-muted:#546B74;
  --theme-bg:#F1F5F6;
  --theme-paper:#FFFFFF;
  --theme-neutral:#F2F6F6;
  --theme-line:#DBE4E6;
  --theme-line-soft:#EAF0F1;
  --theme-control:#A8C7C7;
  --theme-rgb:0,109,104;
  --theme-ink-rgb:16,61,70;
  --theme-on-dark:#D3E8E7;
  --theme-focus-on-dark:#83E4D1;
  --theme-rule:#47B496;
}
/* Ink on warm paper. Reserve the brand for actions & position, not data severity. */
:root[data-theme="cranberry"] {
  --theme-primary:#D31145;
  --theme-primary-hover:#B20E3C;
  --theme-primary-text:#AF103B;
  --theme-accent-soft:#FCF1F3;
  --theme-accent-strong:#F7DDE4;
  --theme-accent-wash:#FAFAF8;
  --theme-accent-border:#E8BCC7;
  --theme-focus:#B31140;
  --theme-ink:#20262E;
  --theme-body-text:var(--theme-ink);
  --theme-secondary:#515B66;
  --theme-muted:#626B75;
  --theme-bg:#F6F6F4;
  --theme-paper:#FFFFFF;
  --theme-neutral:#F2F3F3;
  --theme-line:#E3E4E3;
  --theme-line-soft:#EEEFEF;
  --theme-control:#CCD0D4;
  --theme-rgb:211,17,69;
  --theme-ink-rgb:32,38,46;
  --theme-on-dark:#E4E7EC;
  --theme-focus-on-dark:#FFC6D4;
  --theme-rule:var(--theme-primary);
  /* Muted minerals: each solid swatch and its translucent stripes carry white text. */
  --theme-stage-product:#486287;
  --theme-stage-ui:#6C5987;
  --theme-stage-fs:#80566F;
  --theme-stage-dev:#286966;
  --theme-stage-st:#805F35;
  --theme-stage-uat:#364354;
  --theme-stage-deploy:#496B4C;
}
:root[data-theme="cranberry"] { accent-color:var(--theme-primary) }
@media (forced-colors:none) {
  :root[data-theme="cranberry"] ::selection { color:white; background:var(--theme-primary) }
}
/* Shared acrylic chrome: 88%–94% light surfaces and 12–16px blur. Ink-derived borders,
   shadows and backdrops follow each theme's --theme-ink-rgb; status colors stay fixed. */
:root {
  --theme-glass-bg:rgba(255,255,255,.90);
  --theme-glass-strong:rgba(255,255,255,.94);
  --theme-glass-subtle:rgba(255,255,255,.88);
  --theme-glass-solid:#FFFFFF;
  --theme-glass-border:rgba(var(--theme-ink-rgb),.10);
  --theme-glass-line:rgba(var(--theme-ink-rgb),.08);
  --theme-glass-highlight:rgba(255,255,255,.75);
  --theme-glass-tint:rgba(var(--theme-rgb),.05);
  --theme-blur-sm:12px;
  --theme-blur-md:14px;
  --theme-blur-lg:16px;
  --theme-blur:var(--theme-blur-md);
  --theme-shadow-sm:0 1px 3px rgba(var(--theme-ink-rgb),.06);
  --theme-shadow-md:0 6px 20px rgba(var(--theme-ink-rgb),.09);
  --theme-shadow-lg:0 18px 48px rgba(var(--theme-ink-rgb),.14);
  --theme-shadow-drawer:-8px 0 32px rgba(var(--theme-ink-rgb),.12);
  --theme-backdrop:rgba(var(--theme-ink-rgb),.30);
  --theme-z-sticky:10;
  --theme-z-popover:30;
  --theme-z-tooltip:50;
  --theme-z-backdrop:60;
  --theme-z-drawer:61;
  --theme-z-dialog:80;
  --theme-z-toast:1000;
  --theme-duration-fast:120ms;
  --theme-duration-base:180ms;
  --theme-duration-exit:140ms;
  --theme-duration-toast:160ms;
  --theme-duration-slow:260ms;
  --theme-ease-standard:cubic-bezier(.2,.7,.2,1);
  --theme-ease-out:cubic-bezier(.16,1,.3,1);
  --theme-ease-in:cubic-bezier(.4,0,1,1);
  --theme-transition:var(--theme-duration-base) var(--theme-ease-standard);
}

/* Keep the active test database visible on every working surface. */
html[data-environment=test] :is(.board-state,.site-header h1,.heading h1)::before {
  content:"测试环境";display:inline-block;margin-right:6px;padding:2px 7px;border-radius:5px;
  font:600 12px/1.5 system-ui;background:var(--theme-accent-strong);color:var(--theme-primary-text);
}
#environment-warning {
  position:sticky;top:0;z-index:10000;padding:9px 14px;background:var(--theme-primary);
  color:white;font-size:14px;text-align:center;
}
body,.deck{background:var(--theme-bg);color:var(--theme-body-text)}
.report-header{border-color:var(--theme-control);color:var(--theme-secondary)}
.report-header::after{content:"";position:absolute;left:0;bottom:-1px;width:42px;height:3px;background:var(--theme-primary)}
.work,.risk,.work-items li{border-color:var(--theme-line)}
/* Match the board's fixed Gantt palette, independent of the report chrome. */
.chart{color:#162E37;background:#FFFFFF}
.chart,.chart-head,.module,.chart-head>strong{border-color:#DBE4E6}
.chart-head{background:#F8FAFB;color:#546B74}
.axis b,.chart-head>strong,.chart .missing{color:#546B74}
.row:not(:last-child){border-color:#EAF0F1}
.track>i:where(:not(.cut)){border-color:#EAF0F1}
.track .quarter{border-color:#DBE4E6}
.bar::before{mix-blend-mode:normal}
.bar.done::before{background:color-mix(in srgb,var(--bar) 14%,white);box-shadow:inset 0 0 0 1px color-mix(in srgb,var(--bar) 43%,white)}
.bar.estimated::before{background-image:repeating-linear-gradient(125deg,#ffffff48 0 3px,transparent 3px 7px)}
.bar:not(.done) .bar-label{color:white}
.bar.done .bar-label{color:color-mix(in srgb,var(--bar) 76%,black)}
.bar.label-outside .bar-label{color:color-mix(in srgb,var(--bar) 80%,black)}
.bar:hover,.bar:focus-visible,.bar.active,.bar:is(:hover,:focus-visible,.active) .bar-label{outline-color:var(--theme-focus)}
#tip{background:var(--theme-ink);box-shadow:0 2px 10px rgba(var(--theme-ink-rgb),.2)}
.takeaway{background:var(--theme-accent-soft);border-color:var(--theme-primary);border-left-width:3px;padding-left:18px}
.work:nth-child(2){background:var(--theme-accent-wash);border-color:var(--theme-line);border-top-color:var(--theme-primary)}
.work:nth-child(2) h2{color:var(--theme-primary-text)}
.risk-meta span+span{border-color:var(--theme-control)}
.work-detail,.risk-meta,dt,.work h2 span,.empty,footer,#projection{color:var(--theme-secondary)}
#page{color:var(--theme-ink)}
button{border-color:var(--theme-control);color:var(--theme-ink);background:var(--theme-paper)}
button:enabled:hover,button[aria-pressed=true]{background:var(--theme-accent-wash);color:var(--theme-primary-text);border-color:var(--theme-accent-border)}
button.main{color:white;background:var(--theme-primary);border-color:var(--theme-primary)}
button.main:enabled:hover{color:white;background:var(--theme-primary-hover);border-color:var(--theme-primary-hover)}
button:enabled:active,button.main:enabled:active{color:white;background:var(--theme-primary-text)}
button:disabled{background:var(--theme-neutral);border-color:var(--theme-line);color:var(--theme-muted);opacity:1}
button:focus-visible{outline-color:var(--theme-focus)}
/* Risk and task states, stage swatches, and orange report cursor are data,
   not brand; both presets retain the same semantic colors. */
@media (forced-colors:active){
  .bar::before{border:1px solid CanvasText;mix-blend-mode:normal}
  .bar.estimated::before{border-style:dashed}
  .bar.done::before{border-color:GrayText}
}
/* Keep both pages in document flow until the presentation script starts. */
html:not(.presenting),html:not(.presenting) body{height:auto;overflow:visible}
html:not(.presenting) .deck{position:static;transform:none;width:auto;height:auto;padding:clamp(12px,3vw,48px)}
html:not(.presenting) :is(.report-header,.slide){position:static;height:auto;padding-block:16px}
html:not(.presenting) .report-header{flex-wrap:wrap;gap:8px;white-space:normal}
html:not(.presenting) :is(.slide h1,.slide-content){width:auto}
html:not(.presenting) .chart{overflow-x:auto}
html:not(.presenting) :is(.row,.chart-head){min-width:1472px}
html:not(.presenting) footer{display:none}
@media(max-width:1200px){
  html:not(.presenting) :is(.weeks,.risks,.risk-meta){grid-template-columns:1fr}
  html:not(.presenting) .risk h3{min-height:0}
}
"""


def _esc(value) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def _fmt_px(value) -> str:
    return f"{float(value):.4f}"


def _fmt_pct(value) -> str:
    return f"{float(value):.7f}"


def _axis_html(chart_data: dict, marker_label: str) -> str:
    parts = []
    for m in chart_data["months"]:
        if m.get("quarter"):
            parts.append(f'<b style="left:{_fmt_px(m["quarter_x"])}px">{_esc(m["quarter"])}</b>')
        if m.get("month"):
            parts.append(f'<span style="left:{_fmt_px(m["center"])}px">{_esc(m["month"])}</span>')
    parts.append(f"<em>{_esc(marker_label)}</em>")
    return "".join(parts)


def _grid_lines(chart_data: dict, marker_date: str) -> str:
    out = []
    for m in chart_data["months"]:
        cls = "quarter" if m.get("quarter") else ""
        out.append(f'<i class="{cls}" style="left:{_fmt_px(m["left"])}px"></i>')
    out.append(f'<i class="cut" title="{_esc(marker_date)}"></i>')
    return "".join(out)


def _bar_html(bar: dict) -> str:
    abbr = str(bar["abbr"])
    tip = f"{abbr} / {bar['start']} / {bar['end']} / {int(bar['duration'])} 天" + (
        "（估算）" if bar["estimated"] else ""
    )
    cls = (
        "bar"
        + (" done" if bar["done"] else "")
        + (" estimated" if bar["estimated"] else "")
        + (" label-outside" if bar.get("outside") else "")
    )
    color = bar["color"] if bar["color"] in STAGE_COLORS else "#556578"
    left = min(100.0, max(0.0, float(bar["left"])))
    width = max(0.0, min(100.0 - left, float(bar["width"])))
    label_left = float(bar.get("label_x", 0))
    label_top = 11 + int(bar.get("lift", 0))
    return (
        f'<span role="img" tabindex="0" aria-label="{_esc(tip)}" title="{_esc(tip)}" '
        f'class="{cls}" style="--bar:{color};left:{_fmt_pct(left)}%;width:{_fmt_pct(width)}%">'
        f'<span class="bar-label" style="left:{_fmt_px(label_left)}px;top:{label_top}px">{_esc(abbr)}</span></span>'
    )


def _work_li(item: dict) -> str:
    late = bool(item.get("overdue"))
    cls = "late" if late else "future" if item["status"] != "done" else ""
    target_label = item.get("target_label") or ("完成日期" if item["status"] == "done" else "计划完成日期")
    target_value = item.get("target_date") or item.get("date") or "待确认"
    detail_html = ""
    if item.get("context"):
        detail_html += f"<em>{_esc(item['context'])}</em>"
        if item.get("detail"):
            detail_html += " · "
    detail_html += _esc(item.get("detail") or ("" if item.get("context") else "—"))
    return (
        f'<li><div class="work-meta"><span class="status {cls}" title="{_esc(target_label)} {_esc(target_value)}">'
        f'{_esc(item["label"])}</span><div class="work-tags"><span class="tag module">{_esc(item["module"])}</span>'
        f'<span class="tag stage">{_esc(item["stage"])}</span></div></div>'
        f'<div><strong class="work-title">{_esc(item["title"])}</strong>'
        f'<span class="work-detail">{detail_html}</span></div></li>'
    )


def _risk_card(risk: dict | None, key: str, label: str) -> str:
    head = f"{_esc(risk['title'])}" if risk else "数据中暂无记录"
    body = ""
    if risk:
        overdue = " <b>已逾期</b>" if risk.get("overdue") else ""
        date_kind = "解决日期" if key == "resolved" else "目标日期"
        result_label = "处理结果" if key == "resolved" else "下一步"
        body = (
            f'<p class="risk-meta"><span>{date_kind} {_esc(risk.get("date") or "—")}{overdue}</span>'
            f'<span>负责人 {_esc(risk.get("owner") or "待确认")}</span></p>'
            f'<dl><dt>风险描述</dt><dd>{_esc(risk.get("summary") or "待确认")}</dd>'
            f"<dt>{result_label}</dt><dd>{_esc(risk.get('action') or '待确认')}</dd></dl>"
        )
    return f'<article class="risk {key}"><h3><span>{label}</span>{head}</h3>{body}</article>'


def render_report_html(run: dict, slots: list[dict], facts: dict) -> bytes:
    weekly = facts.get("weekly")
    if not weekly:
        rdate = str(run.get("report_date") or facts.get("report_date") or "2026-01-05")[:10]
        bdate = str(facts.get("business_date") or rdate)[:10]
        weekly = build_weekly(
            {
                "project_name": facts.get("project_name") or "项目进展",
                "modules": [],
                "stages": [],
                "records": [],
                "links": [],
            },
            rdate,
            bdate,
        )
    chart_data = chart(weekly)
    narr = weekly.get("narrative") or {}
    slot_map = {s["slot_key"]: s for s in slots}
    overview_raw = " ".join(str(slot_map.get("overview", {}).get("narrative_md") or "").split())
    progress_raw = " ".join(str(slot_map.get("progress", {}).get("narrative_md") or "").split())
    summary_title = overview_raw or narr.get("headline") or "本期未选取工作与风险记录"
    takeaway = progress_raw or narr.get("gantt_comment") or ""

    if "selected" in weekly:
        selected = weekly["selected"]
    elif "selected_refs" in weekly:
        by_ref = {c["ref"]: c for c in weekly.get("candidates", [])}
        selected = [by_ref[r] for r in weekly["selected_refs"] if r in by_ref]
    else:
        selected = choose({"candidates": weekly.get("candidates", [])})

    entries = {e["ref"]: e for e in narr.get("items", []) + narr.get("risks", [])}
    weeks_items: dict[int, list[dict]] = {0: [], 1: [], 2: []}
    risks_map: dict[str, dict] = {}
    for c in selected:
        item = {**c, **entries.get(c["ref"], {})}
        if not item.get("module"):
            parts = [p.strip() for p in str(c.get("source") or "").split(" · ") if p.strip()]
            if parts:
                item["module"] = parts[0]
        item["module"] = item.get("module") or "未关联模块"
        item["stage"] = item.get("stage") or "—"
        if c["kind"] == "risk":
            risks_map[c["group"]] = item
        else:
            notes = ["已逾期"] if item.get("overdue") else []
            state = item.get("status_label")
            if state and state != item["label"] and (notes or item["label"] == "持续跟进"):
                notes.append(state)
            item["context"] = " · ".join(notes)
            weeks_items.setdefault(int(c["group"]), []).append(item)

    w = date.fromisoformat(weekly["week_start"])
    week_label = f"{w:%Y.%m.%d}–{w + timedelta(days=6):%Y.%m.%d}"
    marker_label = str(weekly["marker_date"])[5:].replace("-", ".")
    project = weekly["project"]

    rows_html = []
    for row in chart_data["rows"]:
        missing = _esc("、".join(row["missing"]))
        module_missing = f'<span class="missing">{missing} 待补排期</span>' if row["missing"] and row["bars"] else ""
        track_missing = f'<span class="missing">{missing} 待补排期</span>' if not row["bars"] and row["missing"] else ""
        grid_html = "".join(
            f'<i class="{"quarter" if m.get("quarter") else ""}" style="left:{_fmt_px(m["left"])}px"></i>'
            for m in chart_data["months"]
        ) + f'<i class="cut" title="{_esc(weekly["marker_date"])}"></i>'
        bars_html = "".join(_bar_html(b) for b in row["bars"])
        rows_html.append(
            f'<div class="row" style="min-height:{int(row["height"])}px"><div class="module">'
            f"<strong>{_esc(row['name'])}</strong>{module_missing}</div>"
            f'<div class="track">{grid_html}{bars_html}{track_missing}</div></div>'
        )
    rows_block = "".join(rows_html) if rows_html else '<p class="empty">数据中暂无模块排期记录</p>'

    week_cards = []
    for idx, week in enumerate(weekly["weeks"]):
        lis = "".join(_work_li(item) for item in weeks_items.get(idx, [])) or '<li class="empty">数据中暂无记录</li>'
        span_dates = f"{str(week['start'])[5:].replace('-', '.')}–{str(week['end'])[5:].replace('-', '.')}"
        week_cards.append(
            f'<article class="work"><h2>{_esc(week["label"])}<span>{_esc(span_dates)}</span></h2>'
            f'<ul class="work-items">{lis}</ul></article>'
        )

    body = f"""<!doctype html>
<html lang="zh-CN" data-theme="cranberry"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="{CSP_HEADER}">
<title>{_esc(project)} · 周报 {_esc(weekly['week_start'])}</title>
<style>{CSS}</style></head>
<body><main class="deck">
<header class="report-header"><span title="{_esc(project)}">{_esc(project)}{' · 基于当前数据回看' if weekly.get('retrospective') else ''}</span><span>{_esc(week_label)}</span></header>
<section class="slide" aria-labelledby="title1">
<h1 id="title1">模块进展与交付排期</h1>
<div class="slide-content">
<div class="chart" role="group" aria-label="项目模块排期甘特图" style="--report-day:{float(chart_data['marker']):.5f}%">
<div class="chart-head"><strong>项目模块</strong><div class="axis">{_axis_html(chart_data, marker_label)}</div></div>
{rows_block}
</div>
<p class="takeaway">{_esc(takeaway)}</p>
</div></section>
<section class="slide" aria-labelledby="title2">
<h1 id="title2" class="summary-title">{_esc(summary_title)}</h1>
<div class="slide-content overview">
<div class="weeks">{''.join(week_cards)}</div>
<h2 class="risk-heading">风险进展</h2>
<div class="risks">{_risk_card(risks_map.get('resolved'), 'resolved', '已解决')}{_risk_card(risks_map.get('open'), 'open', '待解决')}</div>
</div></section>
<footer><p id="projection" role="status" hidden></p><nav aria-label="演示控制"><button id="inspect" type="button" aria-pressed="false" hidden>放大阅读 (Z)</button><button id="full" type="button">全屏</button><button id="prev" type="button" aria-label="上一页">← 上一页</button><span id="page" aria-live="polite"></span><button id="next" class="main" type="button" aria-label="下一页">下一页 →</button></nav></footer>
</main>
<div id="tip" aria-hidden="true" hidden></div>
<script>{WEEKLY_SCRIPT}</script>
</body></html>
"""
    return body.encode("utf-8")


def render_report_markdown(run: dict, slots: list[dict], facts: dict) -> str:
    lines = [
        f"# 项目进展周报 {facts.get('report_date')}",
        "",
        f"- 事实截止日期：{facts.get('business_date')}",
        f"- 质量核对：{run.get('quality_review')}",
        "",
    ]
    for s in slots:
        lines.extend([f"## {s.get('title', s['slot_key'])}", "", str(s.get("narrative_md", "")), ""])
    return "\n".join(lines)


def render_report_json(run: dict, slots: list[dict], facts: dict) -> bytes:
    payload = {
        "id": run.get("id"),
        "report_date": run.get("report_date"),
        "scope_hash": run.get("scope_hash"),
        "revision": run.get("revision"),
        "quality_review": run.get("quality_review"),
        "facts": facts,
        "slots": [
            {"slot_key": s["slot_key"], "title": s["title"], "narrative_md": s["narrative_md"], "edited_by_user": s["edited_by_user"]}
            for s in slots
        ],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
