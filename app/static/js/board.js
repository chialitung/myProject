/* ============ 常量 ============ */

const DAY = 86400000;

const STAGE_DEF = [
  { key: 'product', name: '产品设计', abbr: 'PD',      color: '#2F6BEA', group: 'req' },
  { key: 'ui',      name: 'UI设计',   abbr: 'UI',      color: '#7C4DE0', group: 'design' },
  { key: 'fs',      name: 'FS编写',   abbr: 'FS',      color: '#C93C8E', group: 'design' },
  { key: 'dev',     name: '开发实施', abbr: 'DEV',     color: '#0E8F7E', group: 'build' },
  { key: 'st',      name: '系统测试', abbr: 'ST',      color: '#B7791F', group: 'test' },
  { key: 'uat',     name: '用户验收', abbr: 'UAT',     color: '#D64045', group: 'test' },
  { key: 'deploy',  name: '部署上线', abbr: 'Go-Live', color: '#1F7A43', group: 'release' }
];
const STAGE_MAP = {};
STAGE_DEF.forEach((s, i) => { STAGE_MAP[s.key] = Object.assign({ seq: i + 1 }, s); });

const STATUS_TEXT = { not_started: '未开始', in_progress: '进行中', done: '已完成', blocked: '受阻', na: '不适用' };
const AGENDA_TYPE = { report: '汇报', communicate: '沟通', decide: '决策' };
const AGENDA_STATUS = { open: '待处理', done: '已完成' };
const TASK_TEXT = { todo: '待开始', doing: '进行中', done: '已完成' };
const RISK_STATUS = { open: '待解决', resolved: '已解决', ignored: '可忽略' };
const TICK_SVG = '<svg class="tick" viewBox="0 0 16 16" aria-hidden="true"><path d="M3 8.4l3.3 3.3L13 4.9" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg>';

/* ============ 工具 ============ */
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const clone = o => JSON.parse(JSON.stringify(o));


function dstr(dt) {
  const p = n => String(n).padStart(2, '0');
  return `${dt.getFullYear()}-${p(dt.getMonth() + 1)}-${p(dt.getDate())}`;
}
function todayIso() { return repository.date || dstr(new Date()); }
function addDays(iso, n) {
  const d = new Date(+iso.slice(0, 4), +iso.slice(5, 7) - 1, +iso.slice(8, 10));
  d.setDate(d.getDate() + n);
  return dstr(d);
}
const fmtMD = v => v ? String(v).slice(5).replace('-', '/') : '—';
const fmtFull = v => v ? String(v).slice(0, 10) : '—';
// IDs may have gaps after a deletion. The server's high-water mark belongs to this revision.
const nextId = (arr, kind) => Math.max(repository.nextIds[kind] || 1,
  arr.reduce((m, x) => Math.max(m, x.id || 0), 0) + 1);
const uid = () => Array.from(crypto.getRandomValues(new Uint32Array(4)), part => part.toString(16).padStart(8, '0')).join('');

function nextWeekSunday(baseIso) {
  const d = new Date(+baseIso.slice(0, 4), +baseIso.slice(5, 7) - 1, +baseIso.slice(8, 10));
  const dow = d.getDay();
  const thisSunday = dow === 0 ? 0 : 7 - dow;
  return addDays(baseIso, thisSunday + 7);
}

function seg(id, opts, cur) {
  const list = Array.isArray(opts) ? opts : Object.keys(opts).map(k => [k, opts[k]]);
  return `<div class="seg" data-seg="${id}" role="radiogroup">` +
    `<input type="hidden" id="${id}" value="${cur}">` +
    list.map(([v, t]) =>
      `<button type="button" class="seg-btn${v === cur ? ' on' : ''}" data-val="${v}" role="radio" aria-checked="${v === cur}" tabindex="${v === cur ? '0' : '-1'}">${esc(t)}</button>`
    ).join('') + `</div>`;
}

function mountSeg(scope) {
  $$('.seg', scope || document).forEach(box => {
    const input = box.querySelector('input[type=hidden]');
    if (!input) return;
    box.setAttribute('role', 'radiogroup');
    const buttons = $$('.seg-btn', box);
    const selectBtn = (btn, focus = false) => {
      buttons.forEach(b => {
        const on = b === btn;
        b.classList.toggle('on', on);
        b.setAttribute('role', 'radio');
        b.setAttribute('aria-checked', String(on));
        b.tabIndex = on ? 0 : -1;
      });
      input.value = btn.dataset.val;
      input.dispatchEvent(new Event('change', { bubbles: true }));
      if (focus) btn.focus();
    };
    buttons.forEach((btn, idx) => {
      btn.setAttribute('role', 'radio');
      btn.setAttribute('aria-checked', String(btn.classList.contains('on')));
      btn.tabIndex = btn.classList.contains('on') ? 0 : (buttons.some(b => b.classList.contains('on')) ? -1 : (idx === 0 ? 0 : -1));
      btn.onclick = () => selectBtn(btn);
      btn.onkeydown = event => {
        let next = -1;
        if (event.key === 'ArrowRight' || event.key === 'ArrowDown') next = (idx + 1) % buttons.length;
        else if (event.key === 'ArrowLeft' || event.key === 'ArrowUp') next = (idx - 1 + buttons.length) % buttons.length;
        else if (event.key === 'Home') next = 0;
        else if (event.key === 'End') next = buttons.length - 1;
        if (next >= 0) {
          event.preventDefault();
          selectBtn(buttons[next], true);
        }
      };
    });
  });
}

/* Markdown 文本保留原文，按显示位置渲染。 */
function safeMarkdownUrl(raw) {
  try {
    const url = new URL(raw);
    return ['https:', 'http:', 'mailto:'].includes(url.protocol) ? url.href : '';
  } catch (e) {
    return '';
  }
}

const markdown = new marked.Marked({
  tokenizer: {...BoardText.labelTokenizer},
  gfm: true,
  breaks: true,
  renderer: {
    html({ text }) { return esc(text); },
    link({ href, tokens }) {
      const label = this.parser.parseInline(tokens);
      const url = safeMarkdownUrl(href);
      return url ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${label}</a>` : label;
    },
    image({ text }) { return esc(text); }
  }
});

// 正文只保存 @姓名。旧姓名仍可识别，停用的人员不进入新提及的候选列表。
let directoryRequest, mentionNames;
function loadDirectory() {
  return directoryRequest ??= (globalThis.BoardFetch || fetch)('/api/v1/projects/1/stakeholders',{cache:'no-store'})
    .then(res => {
      if (!res.ok) throw Error();
      return res.json();
    }).then(({people}) => {
      mentionNames = people.flatMap(p => [p.name,...p.aliases]).sort((a,b)=>b.length-a.length);
      BoardText.setContacts(mentionNames);
      $$('[data-mention-pending]').forEach(resolveMention);
      return people.filter(p=>p.active);
    }).finally(()=>{ directoryRequest = null; });
}

function resolveMention(span) {
  const raw = span.textContent.slice(1);
  const name = mentionNames.find(n => raw.toLowerCase().startsWith(n.toLowerCase()) &&
    !/[A-Za-z0-9_]/.test(raw.charAt(n.length)));
  if (!name) return span.replaceWith(span.textContent);
  span.removeAttribute('data-mention-pending');
  span.className = 'stakeholder-mention';
  span.textContent = '@'+raw.slice(0,name.length);
  span.after(raw.slice(name.length));
}

function mdBlock(value) {
  try {
    const html = markdown.parse(String(value ?? ''));
    if (!html.includes('@')) return html;
    const tpl = document.createElement('template');
    tpl.innerHTML = html;
    const walker = document.createTreeWalker(tpl.content,NodeFilter.SHOW_TEXT);
    const nodes = [];
    while (walker.nextNode()) {
      const node = walker.currentNode;
      if (node.data.includes('@') && !node.parentElement?.closest('a,code,pre')) nodes.push(node);
    }
    for (const node of nodes) {
      let start = 0;
      for (const m of node.data.matchAll(/(?<![\w.+@/-])@[A-Za-z][A-Za-z .’'-]{0,99}/g)) {
        const span = document.createElement('span');
        span.textContent = m[0];
        span.dataset.mentionPending = '';
        node.before(node.data.slice(start,m.index),span);
        if (mentionNames) resolveMention(span);
        else loadDirectory().catch(()=>{});
        start = m.index+m[0].length;
      }
      if (start) node.data = node.data.slice(start);
    }
    return tpl.innerHTML;
  } catch (e) { return esc(value); }
}

function mdInline(value) {
  if (!value) return '';
  return mdBlock(value)
    .replace(/<\/?(?:strong|em|del|code)\b[^>]*>|<[^>]+>/gi, tag =>
      ['<span data-mention-pending="">','<span class="stakeholder-mention">','</span>'].includes(tag) ? tag :
      /^<\/?(?:strong|em|del|code)\b/i.test(tag)
        ? tag.replace(/^(<\/?\w+)[^>]*>/, '$1>')
        : /^<\/?(?:p|h[1-6]|li|br|tr|td|th|pre|blockquote)\b/i.test(tag) ? ' ' : '')
    .replace(/\s+/g, ' ').trim();
}

function mdText(value) {
  if (!value) return '';
  const text = mdInline(value).replace(/<[^>]+>/g, '');
  if (!text.includes('&')) return text;
  const output = document.createElement('textarea');
  output.innerHTML = text;
  return output.value;
}

function bindContact(input, mention = false) {
  let list = input.nextElementSibling;
  if (mention) {
    list = document.createElement('div');
    list.hidden = true;
    list.id = input.sourceField.id+'-mentions';
    list.className = 'contact-options mention-options';
    list.setAttribute('role','listbox');
    list.setAttribute('aria-label','提及项目联系人');
    input.after(list);
    input.setAttribute('aria-controls',list.id);
    input.setAttribute('aria-autocomplete','list');
    input.setAttribute('aria-description','输入 @ 提及联系人，用上下键选择，回车插入，Esc 关闭');
  }
  let trigger, inserting = false;
  function token() {
    const {empty,$from,from:end} = input.sourceField.rich.editor.state.selection;
    if (!empty || $from.parent.type.spec.code || $from.marks().some(m=>m.type.name==='code')) return null;
    const before = $from.parent.textBetween(0,$from.parentOffset,'\n','\n');
    const match = /(?<![\w.+@/-])[@＠]([^@＠\n，。！？、；：,;!?]{0,100})$/.exec(before);
    return match && {start:end-match[0].length, end, query:match[1].trim().toLowerCase()};
  }
  let people, matches = [], index = -1, failed = false;
  function close() {
    list.hidden = true;
    input.setAttribute('aria-expanded','false');
    input.removeAttribute('aria-activedescendant');
  }
  function choose(person) {
    if (mention) {
      const current = token();
      if (!current || current.start!==trigger.start || current.end!==trigger.end) return close();
      const {$from} = input.sourceField.rich.editor.state.selection;
      const suffix = $from.parent.textBetween($from.parentOffset,$from.parent.content.size);
      const text = '@'+person.name+(/^[\s，。！？、；：,;!?]/.test(suffix)?'':' ');
      close();
      inserting = true;
      input.sourceField.rich.insert(text,current.start,current.end);
      inserting = false;
      return;
    }
    input.value = person.name;
    input.dispatchEvent(new Event('input',{bubbles:true}));
    close();
  }
  function show(filter) {
    if (document.activeElement !== input) return;
    const query = mention ? trigger.query : filter ? input.value.trim().toLowerCase() : '';
    matches = (people || []).filter(p => [p.name,p.role,...p.aliases].some(s => s.toLowerCase().includes(query)));
    index = -1;
    input.removeAttribute('aria-activedescendant');
    input.setAttribute('aria-expanded','true');
    list.hidden = false;
    list.replaceChildren();
    for (const [i,p] of matches.entries()) {
      const option = document.createElement('div');
      option.id = list.id+'-'+i;
      option.setAttribute('role','option');
      option.innerHTML = '<strong></strong><small></small>';
      option.firstChild.textContent = p.name;
      option.lastChild.textContent = mdText(p.role);
      option.onmousedown = e => e.preventDefault();
      option.onclick = () => choose(p);
      list.append(option);
    }
    if (!matches.length) list.textContent = failed ? (mention ? '名单读取失败，请重新输入 @ 重试' : '读取失败，请重新聚焦重试') :
      !people ? '正在载入…' : !people.length ? '名单为空，可先填写姓名' : '没有匹配项，请在配置中心维护联系人';
    if (mention) {
      if (matches.length) select(0);
      requestAnimationFrame(()=>{
        if (!list.hidden && list.isConnected) list.scrollIntoView({block:'nearest'});
      });
    }
  }
  function select(i) {
    index = i;
    Array.from(list.children).forEach((el,j)=>el.setAttribute('aria-selected',String(j===index)));
    input.setAttribute('aria-activedescendant',list.children[index].id);
    list.children[index].scrollIntoView({block:'nearest'});
  }
  async function load() {
    failed = false;
    const initial = input.value;
    show(false);
    try { people = await loadDirectory(); }
    catch { failed = true; people = null; }
    if (!list.hidden) show(input.value !== initial);
  }
  if (mention) {
    const suggest = event => {
      if (inserting || event.isComposing || document.activeElement!==input) return;
      const next = token();
      if (!next || (list.hidden && next.query && !/[@＠]/.test(event.data || ''))) return close();
      const fresh = list.hidden || trigger?.start!==next.start;
      trigger = next;
      if (fresh) {
        people = null;
        load();
      } else show(true);
    };
    input.sourceField.addEventListener('input',suggest);
    input.addEventListener('compositionstart',close);
    input.addEventListener('compositionend',suggest);
    input.addEventListener('click',close);
    input.sourceField.rich.editor.on('selectionUpdate',({editor})=>{
      if (!list.hidden && (!editor.state.selection.empty || editor.state.selection.from<trigger.start)) close();
    });
  } else {
    input.addEventListener('focus',()=>{ input.select(); load(); });
    input.addEventListener('click',()=>{ if (list.hidden) show(false); });
    input.addEventListener('input',()=>show(true));
  }
  input.addEventListener('blur',close);
  input.addEventListener('keydown',e=>{
    if (e.isComposing || e.keyCode===229) return;
    if (!mention && list.hidden && e.key==='ArrowDown') show(false);
    if (list.hidden || !['Escape','Enter','ArrowDown','ArrowUp'].includes(e.key)) return;
    if (mention && !matches.length && e.key!=='Escape') return close();
    e.stopImmediatePropagation();
    e.preventDefault();
    if (e.key==='Escape') return close();
    if (!matches.length) return;
    if (e.key==='Enter') return choose(matches[Math.max(0,index)]);
    select(e.key==='ArrowDown' ? (index+1)%matches.length : index<=0 ? matches.length-1 : index-1);
  },mention);
  if (!mention) input.validContact = value => !people || !people.length || people.some(p=>p.name===value);
}

function mdField(id, label, value, options = {}) {
  const { kind = 'markdown', rows = 6, placeholder = '', required = false, ai = null } = options;
  const caption = `<label for="${id}">${label}${required ? ' <b class="req">*</b>' : ''}</label>`;
  const head = ai ? `<div class="md-field-head">${caption}<span class="md-field-ai">
      <button type="button" class="ai-wand" data-ai-tip="AI优化与审查" data-ai-field="${esc(ai)}" data-ai-label="${esc(label)}" aria-label="AI优化与审查${esc(label)}，发送至 DeepSeek，按量计费"></button>
      <button type="button" data-ai-restore="${esc(ai)}" hidden></button></span></div>` : caption;
  const attrs = `id="${id}" placeholder="${esc(placeholder)}"${required ? ' aria-required="true"' : ''}`;
  if (kind === 'title') {
    return `<div class="field md-field" data-md-title>${head}
      <textarea class="title-input" ${attrs} rows="2">
${esc(value)}</textarea>
    </div>`;
  }
  if (kind === 'contact') {
    return `<div class="field md-field" data-md-contact>${caption}
      <input type="text" id="${id}" value="${esc(value)}" placeholder="搜索英文姓名或职责"
        role="combobox" autocomplete="off" aria-autocomplete="list" aria-expanded="false"
        aria-controls="${id}-people"${required ? ' aria-required="true"' : ''}>
      <div class="contact-options" role="listbox" aria-label="项目联系人" id="${id}-people" hidden></div>
    </div>`;
  }
  return `<div class="field md-field" data-md-field>
    ${head}
    <textarea ${attrs} rows="${rows}">
${esc(value)}</textarea>
  </div>`;
}

function mdValue(id, scope) {
  const value = $(`#${id}`, scope).value;
  return value.trim() ? value : '';
}

function mountMarkdown(scope) {
  for (const field of $$('.md-field',scope)) {
    const source = $('textarea',field);
    if (!source) continue;
    const single = field.hasAttribute('data-md-title');
    const {input} = BoardText.mount(source,{people:true,single,headingShortcuts:single});
    bindContact(input,true);
    const ensureMentions = ()=>{
      if (!mentionNames && source.value.includes('@') && !directoryRequest) loadDirectory().catch(()=>{});
    };
    ensureMentions();
    source.addEventListener('input',ensureMentions);
  }
}

/* ============ 当前快照与关系投影 ============ */
let DB = null;
let zoom = 1;
const expanded = new Set();

/* 四类关系：depends（依赖）/ next（下一步）/ progress（进展引用）/ related（其他相关）。
   DB.links 仅是 recordLinks 中 next 关系的兼容投影，供顺序视图使用。 */
const REL_TYPES = ['depends', 'next', 'progress', 'related'];

function syncNextLinks(data) {
  const seen = new Set();
  const links = [];
  (data.recordLinks || []).forEach(edge => {
    if (edge.type !== 'next') return;
    const [ta, ia] = String(edge.from).split(':');
    const [tb, ib] = String(edge.to).split(':');
    if (ta !== 'task' || tb !== 'task' || !recordByKey(edge.from, data) || !recordByKey(edge.to, data)) return;
    const sig = ia + '>' + ib;
    if (seen.has(sig)) return;
    seen.add(sig);
    links.push({ id: links.length + 1, from: Number(ia), to: Number(ib) });
  });
  data.links = links;
}

function relationSignature(edge) {
  const pair = [edge.from, edge.to].sort().join('|');
  return edge.type + '|' + (edge.type === 'related' ? pair : edge.from + '|' + edge.to) + '|' + (edge.progressId || '');
}

function upsertRelation(links, edge) {
  if (!edge || !REL_TYPES.includes(edge.type) || !edge.from || !edge.to || edge.from === edge.to) return false;
  const sig = relationSignature(edge);
  const found = links.find(l => relationSignature(l) === sig);
  if (found) {
    if (edge.type === 'related' && Array.isArray(edge.notes)) {
      found.notes ||= [];
      edge.notes.forEach(n => { if (n && !found.notes.includes(n)) found.notes.push(n); });
    }
    return false;
  }
  links.push(edge);
  return true;
}

function removeRelatedEverywhere(data, keyA, keyB) {
  // Keep the candidate array identity: one action may remove and add edges together.
  const links = data.recordLinks ||= [];
  for (let i = links.length - 1; i >= 0; i--) {
    const l = links[i];
    if (l.type === 'related' && ((l.from === keyA && l.to === keyB) || (l.from === keyB && l.to === keyA))) links.splice(i, 1);
  }
  const [ta, ia] = String(keyA).split(':');
  const [tb, ib] = String(keyB).split(':');
  const clearLegacy = (type, id, otherType, otherId) => {
    if (type !== 'agenda') return;
    const rec = (data.agenda || []).find(a => a.id === Number(id));
    if (!rec) return;
    if (otherType === 'task') rec.taskIds = (rec.taskIds || []).filter(x => Number(x) !== Number(otherId));
    if (otherType === 'risk') rec.riskIds = (rec.riskIds || []).filter(x => Number(x) !== Number(otherId));
  };
  clearLegacy(ta, ia, tb, ib);
  clearLegacy(tb, ib, ta, ia);
}

function pruneRecordLinks(data) {
  const links = Array.isArray(data.recordLinks) ? data.recordLinks : [];
  const unique = new Map();
  links.filter(edge => edge && REL_TYPES.includes(edge.type) &&
    edge.from !== edge.to && recordByKey(edge.from, data) && recordByKey(edge.to, data) &&
    (edge.type !== 'progress' ||
      (recordByKey(edge.from, data).progress || []).some(item => item.id === edge.progressId))
  ).forEach(edge => {
    const signature = relationSignature(edge);
    const saved = unique.get(signature);
    if (!saved) { unique.set(signature, edge); return; }
    if (edge.type === 'related' && Array.isArray(edge.notes)) {
      saved.notes ||= [];
      edge.notes.forEach(note => { if (note && !saved.notes.includes(note)) saved.notes.push(note); });
    }
  });
  data.recordLinks = [...unique.values()];
}

function toast(msg, isErr) {
  const el = $('#toast');
  el.textContent = msg;
  el.className = 'toast show' + (isErr ? ' err' : '');
  clearTimeout(el._t);
  el._t = setTimeout(() => { el.className = 'toast'; }, 2800);
}

/* ============ 查询helper ============ */
// 只有服务器确认后才替换 DB，派生索引同快照一起失效，不用于可变草稿。
let view = {};
function boardView() {
  if (view.source !== DB) view = { source: DB, search: new WeakMap() };
  return view;
}
function byId(table, id) {
  const index = boardView();
  index[table] ??= new Map(DB[table].map(row => [row.id, row]));
  return index[table].get(id);
}
function grouped(table, field, id, compare) {
  const index = boardView(), name = table + '.' + field;
  if (!index[name]) {
    const buckets = index[name] = new Map();
    for (const item of DB[table] || []) {
      const key = item[field];
      if (!buckets.has(key)) buckets.set(key, []);
      buckets.get(key).push(item);
    }
    if (compare) for (const rows of buckets.values()) rows.sort(compare);
  }
  return index[name].get(id) || [];
}
const getTask = id => byId('tasks', id);
const getStage = id => byId('stages', id);
const getModule = id => byId('modules', id);
const getRisk = id => byId('risks', id);
const stageName = s => s ? (s.name || (STAGE_MAP[s.stageKey] || {}).name || s.stageKey) : '';
function taskPath(t, render = mdText) {
  if (!t) return '';
  const s = getStage(t.stageId);
  const m = s && getModule(s.moduleId);
  return [m && m.name, s && stageName(s)].filter(Boolean).map(render).join(' · ');
}
function riskPath(r, render = mdText) {
  const s = r.stageId && getStage(r.stageId);
  const m = r.moduleId && getModule(r.moduleId);
  const t = r.taskId && getTask(r.taskId);
  return [m && m.name, s && stageName(s), t && t.title].filter(Boolean).map(render).join(' · ');
}
const taskRisks = id => grouped('risks', 'taskId', id);
const linksFrom = id => grouped('links', 'from', id);
const sortedModules = () => boardView().moduleOrder ??= DB.modules.slice().sort((a, b) => (a.orderNo || 0) - (b.orderNo || 0));
const activeModules = () => boardView().activeModules ??= sortedModules().filter(m => !m.archived);
const sortedStages = mid => grouped('stages', 'moduleId', mid, (a, b) => a.seq - b.seq);
const stageTasks = id => grouped('tasks', 'stageId', id, (a, b) => String(a.dueDate || '9999').localeCompare(String(b.dueDate || '9999')));

// 与阶段提醒一致，以适用且有计划截止日的阶段为基数；原始阶段仍在甘特图中。
const metricStage = stage => !!stage.planEnd && stage.status !== 'na';
function modulesWithStages() {
  return boardView().rows ??= sortedModules().map(m => {
    const stages = sortedStages(m.id);
    const planned = stages.filter(metricStage);
    return { ...m, stages, completedCount: stages.filter(s => s.status === 'done').length, plannedCount: planned.length, doneCount: planned.filter(s => s.status === 'done').length };
  });
}

// 指标与下钻共用一份明细，统一以项目所在时区为准。
function boardMetrics() {
  const today = todayIso(), soon = addDays(today, 7);
  const planned = DB.stages.filter(s => metricStage(s) && visibleOnHome(s));
  const done = planned.filter(s => s.status === 'done');
  const pending = planned.filter(s => s.status !== 'done');
  const percent = planned.length ? Math.round(done.length * 100 / planned.length) : 0;
  const metrics = [
    ['整体进度', planned, 'progress', 'M11 3a9 9 0 1 0 10 10H11z M14 2v8h8a9 9 0 0 0-8-8'],
    ['已完成阶段', done, 'complete', 'M20 12a8 8 0 1 1-6-8M9 11l3 3 9-10'],
    ['逾期阶段', pending.filter(s => s.planEnd < today), 'danger', 'M12 3a9 9 0 1 0 .01 0M12 8v5m0 3v.1'],
    ['7 天内到期', pending.filter(s => s.planEnd >= today && s.planEnd <= soon), 'warn', 'M4 5h16v15H4zM4 10h16M8 3v4m8-4v4m-8 7h4'],
    ['待解决风险', DB.risks.filter(r => r.status === 'open' && visibleOnHome(r)), 'risk', 'M6 21V4c5-4 8 4 14 0v10c-6 4-9-4-14 0']
  ];
  return {today, soon, planned, done, percent, metrics};
}

function renderStats() {
  const {planned, percent, metrics} = boardMetrics();
  const current = document.activeElement?.dataset.metric;
  $('#stats').innerHTML = metrics.map(([label, list, tone, icon], i) =>
    `<button class="stat ${tone}" aria-haspopup="dialog" data-metric="${i}" title="查看${label}">
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d="${icon}"/></svg>
      <span class="k">${label}</span>
      <span class="v">${i === 0 ? (planned.length ? percent + '<small>%</small>' : '—') : list.length}${i === 1 && planned.length ? '<small>/ ' + planned.length + '</small>' : ''}</span>
      ${i ? '' : `<span class="stat-bar"><i style="width:${percent}%"></i></span>`}
    </button>`).join('');
  if (current != null) $(`[data-metric="${current}"]`)?.focus({preventScroll:true});
  $('#stats').onclick = e => {
    const item = e.target.closest('[data-metric]');
    if (item) openMetricDetails(Number(item.dataset.metric));
  };
}

// 列表抽屉保留本地条件筛选。
function searchable(row, type) {
  const cache = boardView().search;
  if (cache.has(row)) return cache.get(row);
  const parts = [row.title, row.detail, row.owner].map(mdText);
  if (type === 'task') {
    parts.push(taskPath(row), mdText(row.result));
    if (Array.isArray(row.progress)) for (const entry of row.progress) {
      parts.push(entry.date, mdText(entry.body));
    }
  }
  if (type === 'risk') parts.push(riskTitle(row), mdText(row.desc), mdText(row.action), mdText(row.note), riskPath(row));
  if (type === 'agenda') parts.push(mdText(row.conclusion), AGENDA_TYPE[row.type]);
  const key = recordKey(type, row.id);
  for (const edge of edgesFor(key)) {
    const target = edge.from === key ? edge.to : edge.from;
    if (recordByKey(target)) parts.push(mdText(recordTitle(target)));
  }
  const result = parts.join(' ').toLowerCase();
  cache.set(row, result);
  return result;
}

function listArrowKeys(list, event) {
  if (event.isComposing || !['ArrowDown','ArrowUp'].includes(event.key)) return;
  event.preventDefault();
  const items = $$('button', list);
  const i = items.indexOf(event.target);
  const step = event.key === 'ArrowDown' ? i + 1 : (i <= 0 ? items.length : i) - 1;
  items[step % items.length]?.focus();
}

let metricOrigin = null;
function openMetricDetails(index, back = null) {
  const {metrics} = boardMetrics();
  const [label, rows, tone] = metrics[index];
  const dlg = $('#metric-details'), list = $('#metric-list');
  const stage = tone !== 'risk', type = stage ? 'stage' : 'risk';
  const statuses = stage ? STATUS_TEXT : RISK_STATUS;
  if (tone === 'danger' || tone === 'warn') rows.sort((a,b) => a.planEnd.localeCompare(b.planEnd) || a.id - b.id);
  $('#metric-title').textContent = label;
  let selected = back ? rows.findIndex(row => row.id === back.id) : 0;
  const expired = selected < 0;
  if (expired) {
    selected = rows.findIndex(row => row.id === back.next);
    if (selected < 0) selected = rows.findIndex(row => row.id === back.prev);
    if (selected < 0) selected = Math.min(rows.length - 1, back.position);
  }
  const note = expired ? '原记录已不在此指标中。' + (rows.length ? '已定位到邻近记录。' : '') : '';
  $('#metric-count').textContent = note + (rows.length ? `共 ${rows.length} 条` : '暂无记录');
  let shown = 0;
  function more(size = 24) {
    const first = shown;
    $('#metric-more')?.remove();
    const batch = rows.slice(first, first + size);
    shown += batch.length;
    list.insertAdjacentHTML('beforeend', batch.map((row, n) => {
      const name = stage ? stageName(row) : riskTitle(row);
      const path = stage ? mdText(getModule(row.moduleId)?.name) : riskPath(row);
      const overdue = stage && row.status !== 'done' && row.planEnd < todayIso();
      const tagClass = stage ? `stage ${row.status === 'done' ? 'done' : overdue ? 'overdue' : row.status}` : type;
      const tagText = stage ? (overdue ? '已逾期' : statuses[row.status]) : '风险';
      const meta = [path, row.owner, !stage || overdue ? statuses[row.status] : '', row.planEnd || row.due].filter(Boolean).join(' · ');
      return `<button class="metric-row" data-hit="${first + n}" data-hit-id="${row.id}"><span class="tag ${tagClass}">${tagText}</span>
        <span class="pk-main"><span class="pk-t">${esc(mdText(name))}</span><span class="pk-m">${esc(meta)}</span></span></button>`;
    }).join('') + (shown < rows.length ? '<button class="btn" id="metric-more">加载更多</button>' : ''));
    if (first) $(`[data-hit="${first}"]`, list)?.focus();
  }
  $('.dr-x', dlg).onclick = () => dlg.close();
  list.onclick = event => {
    if (event.target.id === 'metric-more') return more();
    const item = event.target.closest('[data-hit]');
    if (!item) return;
    const position = Number(item.dataset.hit), row = rows[position];
    metricOrigin = {index, shown, position, id:row.id, prev:rows[position-1]?.id, next:rows[position+1]?.id,
      offset:item.getBoundingClientRect().top - list.getBoundingClientRect().top};
    dlg.close();
    if (stage) openStageDrawer(row.id);
    else openBoardRecord(recordKey(type, row.id), 0);
    if (!NAV_PATH.length) metricOrigin = null;
  };
  dlg.onkeydown = event => listArrowKeys(list, event);
  dlg.onclose = () => {
    if (!dlg.open) {
      dlg.onkeydown = list.onclick = null;
      list.replaceChildren();
    }
  };
  list.replaceChildren();
  dlg.showModal();
  more(Math.max(24, back?.shown || 0, 24 * Math.ceil((selected + 1) / 24)));
  const target = $(`[data-hit="${selected}"]`, list);
  if (target) {
    list.scrollTop += target.getBoundingClientRect().top - list.getBoundingClientRect().top - (back?.offset || 0);
    target.focus({preventScroll:true});
  }
}

function returnHomeMetric() {
  const back = metricOrigin;
  metricOrigin = null;
  if (!back) return;
  // 删除或保存可能紧随关闭抽屉重绘整个看板，此时必须按最新数据重算明细。
  queueMicrotask(() => {
    if (NAV_PATH.length || $('dialog[open]')) return;
    const source = $(`[data-metric="${back.index}"]`);
    if (!source) return $('#empty-add-module')?.focus();
    source.focus({preventScroll:true});
    openMetricDetails(back.index, back);
  });
}

/* ============ 渲染：甘特图 ============ */
function ganttRange() {
  let first = '', last = '';
  for (const s of DB.stages) {
    if (!visibleOnHome(s)) continue;
    // 导入的旧阶段可能只填一端日期；不要推算另一端，也不能让时间轴反转。
    const left = s.planStart || s.planEnd, right = s.planEnd || s.planStart;
    if (left && (!first || left < first)) first = left;
    if (right && right > last) last = right;
  }
  return {
    start: first || last || addDays(todayIso(), -30), end: last || first || addDays(todayIso(), 180)
  };
}

const stageDays = s => Math.round((Date.parse(s.planEnd) - Date.parse(s.planStart)) / DAY) + 1;

// 同轨同点可能覆盖多个阶段。单目标仍直接进入，键盘不依赖鼠标坐标。
function chooseStageAtPoint(button, event) {
  if (!button.matches('.mod .bar')) return false;
  const current = getStage(Number(button.dataset.stage));
  const matches = $$('.bar', button.parentElement).filter(node => {
    if (node === button) return true;
    if (node.offsetTop !== button.offsetTop) return false;
    const other = getStage(Number(node.dataset.stage));
    if (other.planStart > current.planEnd || other.planEnd < current.planStart) return false;
    if (!event.detail) return true;
    const box = node.getBoundingClientRect();
    return event.clientX >= box.left && event.clientX < box.right;
  });
  if (matches.length < 2) return false;
  const dlg = $('#stage-choice'), list = $('#stage-choice-list');
  $('#stage-choice-note').textContent = `${mdText(getModule(current.moduleId)?.name)} · 此处有 ${matches.length} 个重叠阶段`;
  list.innerHTML = matches.map(node => {
    const s = getStage(Number(node.dataset.stage));
    const meta = [s.planStart + ' → ' + s.planEnd, stageDays(s) + ' 天', STATUS_TEXT[s.status], s.isEstimated && '推算排期'].filter(Boolean);
    return `<button type="button" class="metric-row" data-stage-choice="${s.id}">
      <span class="tag stage">${esc(STAGE_MAP[s.stageKey]?.abbr || '阶段')}</span>
      <span class="pk-main"><span class="pk-t">${mdInline(stageName(s))}</span><span class="pk-m">${esc(meta.join(' · '))}</span></span>
      </button>`;
  }).join('');
  $('.dr-x', dlg).onclick = () => dlg.close();
  dlg.onkeydown = e => listArrowKeys(list, e);
  list.onclick = e => {
    const entry = e.target.closest('[data-stage-choice]');
    if (!entry) return;
    dlg.close();
    openStageDrawer(Number(entry.dataset.stageChoice));
  };
  dlg.showModal();
  $(`[data-stage-choice="${current.id}"]`, list)?.focus();
  return true;
}

// 只在已有的两行表头内分配空间；阶段和今天线始终使用原始时间坐标。
function bindAxisLabels(sc, root, label, rail, todayX) {
  const flag = $('.today-flag', root), tip = $('#gantt-tip');
  const cells = $$('.axis-q div, .axis-m div', root).map(node => {
    const left = parseFloat(node.style.left), right = left + parseFloat(node.style.width);
    const quarter = node.parentElement.classList.contains('axis-q');
    return {node, left, right, quarter, text:node.textContent};
  });
  let last = -1;
  function place() {
    const start = sc.scrollLeft, end = start + sc.clientWidth - label - rail;
    if (last !== start) {
      last = start;
      const show = flag && todayX >= start && todayX <= end + rail;
      const center = Math.max(start + 19, Math.min(end - 19, todayX));
      if (flag) {
        flag.hidden = !show;
        flag.style.left = center + 'px';
      }
      for (const {node, left, right, quarter, text} of cells) {
        let a = Math.max(left, start), b = Math.min(right, end);
        if (quarter && show && a < center + 21 && b > center - 21) {
          if (center - a > b - center) b = center - 21;
          else a = center + 21;
        }
        const visible = b - a >= (quarter ? 32 : 29);
        node.style.visibility = visible ? '' : 'hidden';
        if (!visible) continue;
        node.style.paddingLeft = (a - left + 3) + 'px';
        const value = quarter && b - a < 56 ? text.slice(0, 4) : text;
        if (node.textContent !== value) node.textContent = value;
      }
    }
    const target = document.activeElement;
    if (!root.contains(target) || !target.matches('.bar[data-compact]:focus-visible')) {
      tip.hidden = true;
      return;
    }
    const r = target.getBoundingClientRect(), pane = sc.getBoundingClientRect();
    if (r.right < pane.left + label || r.left > pane.right || r.bottom < pane.top + 46 || r.top > pane.bottom) {
      tip.hidden = true;
      return;
    }
    if (tip.hidden) {
      tip.textContent = target.title;
      tip.hidden = false;
    }
    tip.style.left = Math.max(10, Math.min(r.left, innerWidth - tip.offsetWidth - 10)) + 'px';
    tip.style.top = (r.top > tip.offsetHeight + 10 ? r.top - tip.offsetHeight - 6 : r.bottom + 6) + 'px';
  }
  root.onfocusin = place;
  root.onfocusout = () => { tip.hidden = true; };
  sc.onscroll = place;
  place();
}

function renderGantt(range = ganttRange()) {
  if (document.body.classList.contains('no-data')) return;
  const root = $('#gantt'), sc = $('#gantt-scroll'), mods = modulesWithStages().filter(m => !m.archived);
  // 记录可视区中点所在的月份和月内位置，不沿用缩放前的像素偏移。
  const axisBefore = sc._timeAxis;
  const center = axisBefore && axisBefore.start + (sc.scrollLeft + axisBefore.viewport / 2) / axisBefore.monthWidth;
  const focused = document.activeElement;
  const attr = root.contains(focused) && ['data-stage', 'data-toggle', 'data-del-stage', 'data-add-stage']
    .find(name => focused.hasAttribute(name));
  const focusKey = attr && `${focused.closest('.stg') ? '.stg' : '.mod'} ${focused.matches('.bar') ? '.bar' : 'button:not(.bar)'}[${attr}="${CSS.escape(focused.getAttribute(attr))}"]`;
  if (!mods.length) {
    sc._timeAxis = sc.onscroll = root.onfocusin = root.onfocusout = null;
    $('#gantt-tip').hidden = true;
    root.style.width = '';
    root.innerHTML = DB.modules.length
      ? '<div class="empty-mini" style="padding:60px">所有模块均已归档。<button class="btn tiny" id="gantt-add-module">管理模块</button></div>'
      : '<div class="empty-mini" style="padding:60px">暂无模块。<button class="btn tiny" id="gantt-add-module">新增模块</button></div>';
    $('#gantt-add-module', root).onclick = () => openModuleManager();
    $('#jump-today').disabled = true;
    return;
  }

  const monthOf = v => Number(v.slice(0, 4)) * 12 + Number(v.slice(5, 7)) - 1;
  const start = monthOf(range.start), count = monthOf(range.end) - start + 1;
  const today = todayIso(), soon = addDays(today, 7);
  const label = Math.min(224, Math.max(130, Math.round(sc.clientWidth * .32)));
  const rail = Math.max(48, Math.ceil(sc.getBoundingClientRect().left + sc.clientWidth - $('#gantt-toggle').getBoundingClientRect().left) + 4);
  const width = Math.round(Math.max(sc.clientWidth - label - rail, Math.min(count * 55, 12000), 360) * zoom);
  const monthWidth = width / count;
  const xOf = (v, inclusive = false) => {
    const mo = monthOf(v);
    const days = new Date(Math.floor(mo / 12), mo % 12 + 1, 0).getDate();
    return (mo - start + (Number(v.slice(8, 10)) - (inclusive ? 0 : 1)) / days) * monthWidth;
  };
  const todayX = xOf(today);
  const inRange = todayX >= 0 && todayX < width;
  const centerToday = () => {
    if (inRange) sc.scrollLeft = Math.max(0, todayX - (sc.clientWidth - label) / 2);
  };
  $('#jump-today').disabled = !inRange;
  $('#jump-today').title = inRange ? '定位至项目今天 ' + today : '今天不在当前排期范围内';
  $('#jump-today').onclick = centerToday;
  $('#zoom-reset').textContent = Math.round(zoom * 100) + '%';
  $('#gantt-toggle').title = zoom === 1 ? '项目排期工具和图例' : `项目排期工具和图例 · 当前缩放 ${Math.round(zoom * 100)}%`;
  $('#zoom-in').disabled = zoom >= 3;
  $('#zoom-out').disabled = zoom <= .6;
  if (focused.matches('#zoom-in:disabled, #zoom-out:disabled')) $('#zoom-reset').focus({preventScroll:true});
  sc.style.setProperty('--label', label + 'px');
  root.style.width = (label + width + rail) + 'px';

  let quarters = '', months = '', grid = '';
  const stride = Math.max(1, Math.ceil(30 / monthWidth));
  for (let i = 0; i < count; i += stride) {
    const m = (start + i) % 12, year = Math.floor((start + i) / 12);
    const left = i * monthWidth;
    const cell = (span, text) => `<div style="left:${left}px;width:${Math.min(count - i, span) * monthWidth}px">${text}</div>`;
    grid += `<i class="${m % 3 === 0 ? 'q' : ''}" style="left:${left}px"></i>`;
    months += cell(stride, (m + 1) + '月');
    if (stride === 1 && (m % 3 === 0 || !i)) quarters += cell(3 - m % 3, year + ' Q' + (1 + Math.floor(m / 3)));
    if (stride > 1 && !(i % (2 * stride))) quarters += cell(2 * stride, year + '年');
  }
  const axis = `<div class="g-row g-head"><div class="g-label">模块 / 阶段<span class="cnt">已完成</span></div>
    <div class="g-track"><div class="axis-q">${quarters}</div><div class="axis-m">${months}</div>
    ${inRange ? `<span class="today-flag" style="left:${todayX}px">今天</span>` : ''}</div></div>
    <div class="grid-overlay">${grid}${inRange ? `<span class="today-line" style="left:${todayX}px"></span>` : ''}</div>`;

  // 日期按自然日排轨：同日交接共用轨道，只有跨日交叠才另起一轨。
  function plannedBar(s) {
    if (!s.planStart || !s.planEnd) return null;
    const meta = STAGE_MAP[s.stageKey] || { abbr: '?', color: '#64748b' };
    const left = xOf(s.planStart), w = Math.max(xOf(s.planEnd, true) - left, 5);
    return { s, meta, left, w, lane: 0 };
  }

  function layoutBars(stages) {
    const items = stages.map(plannedBar).filter(Boolean).sort((a, b) =>
      a.s.planStart.localeCompare(b.s.planStart) || a.s.planEnd.localeCompare(b.s.planEnd));
    const lanes = [], overlaps = new Map();
    for (const item of items) {
      const { s } = item;
      const single = s.planStart === s.planEnd;
      let lane = lanes.findIndex(row => row.endDay <= s.planStart || single);
      if (lane < 0) { lane = lanes.length; lanes.push({ items: [], endDay: '' }); }
      const row = lanes[lane];
      if (row.endDay >= s.planStart) {
        overlaps.set(lane + ':' + s.planStart, { day: s.planStart, lane });
      }
      item.lane = lane;
      item.index = row.items.length;
      row.items.push(item);
      if (s.planEnd > row.endDay) row.endDay = s.planEnd;
    }
    const overlays = [...overlaps.values()].map(({day, lane}) => {
      const left = xOf(day), w = xOf(day, true) - left;
      return `<span class="bar-overlap" style="left:${left}px;width:${w}px;top:${lane * 29 + 7}px" aria-hidden="true"></span>`;
    }).join('');
    const bars = items.map(item => {
      const row = lanes[item.lane].items, i = item.index;
      return bar(item, row[i-1], row[i+1]);
    }).join('');
    return { bars: bars + overlays, lanes: lanes.length };
  }

  function bar(item, prev, next) {
    if (!item) return '';
    const { s, meta, left, w, lane } = item;
    const days = stageDays(s);
    const done = s.status === 'done';
    const due = done ? 'done' : !metricStage(s) ? '' : s.planEnd < today ? 'overdue' : s.planEnd <= soon ? 'soon' : '';
    const desc = [STATUS_TEXT[s.status], s.isEstimated && '推算排期', due === 'overdue' && '已逾期', due === 'soon' && '7 天内到期'].filter(Boolean);
    const tip = esc(`${meta.abbr} · ${mdText(stageName(s))} · ${s.planStart} → ${s.planEnd} · ${days} 天 · ${desc.join(' · ')}`);
    const inside = w >= 12 + meta.abbr.length * 7, cap = 8 + meta.abbr.length * 7;
    const rightFits = (!prev || left + w >= prev.left + prev.w) && left + w + cap <= (next?.left ?? width + 8);
    const leftFits = left - cap >= (prev ? prev.left + prev.w : 0);
    const caption = inside ? 'bar-text' : rightFits ? 'bar-out' : leftFits ? 'bar-out flip' : '';
    const mark = done && w >= 32 + meta.abbr.length * 7 ? `<span class="bar-mark">${TICK_SVG}</span>` : '';
    return `<button class="bar ${due}${days === 1 ? ' bar-single' : ''}${s.isEstimated ? ' est' : ''}" style="left:${left}px;width:${w}px;top:${lane * 29 + 7}px;--color:${meta.color}"
      data-stage="${s.id}" ${inside ? '' : 'data-compact'} title="${tip}" aria-label="${esc(mdText(getModule(s.moduleId)?.name))} · ${tip}">
      ${caption ? `<span class="${caption}">${esc(meta.abbr)}</span>` : ''}${mark}</button>`;
  }

  function scheduleNote(s) {
    return s.planStart ? '缺截止日' : s.planEnd ? '缺开始日' : '未排期';
  }
  function children(m) {
    return m.stages.map(s => `<div class="g-row stg">
      <div class="g-label"><button class="name entry-heading" data-stage="${s.id}" title="${esc(mdText(stageName(s)))}">${mdInline(stageName(s))}</button>
        <span class="cnt">${s.planEnd ? fmtMD(s.planEnd) : '未排期'}</span>
        <button class="stage-del" data-del-stage="${s.id}" title="删除阶段" aria-label="删除阶段 ${esc(mdText(stageName(s)))}">×</button></div>
      <div class="g-track">${bar(plannedBar(s)) || '<span class="bar-note">' + scheduleNote(s) + '</span>'}</div></div>`).join('') +
      `<div class="g-row stg add-stage"><button class="g-label" data-add-stage="${m.id}">＋ 新增阶段</button></div>`;
  }

  root.innerHTML = axis + mods.map(m => {
    const open = expanded.has(m.id);
    const { bars, lanes } = layoutBars(m.stages);
    return `<div class="g-row mod" style="--lanes:${Math.max(1, lanes)}" data-mod="${m.id}">
      <button class="g-label" data-toggle="${m.id}" aria-expanded="${open}" aria-controls="children-${m.id}">
        <span class="caret" aria-hidden="true">›</span><span class="name" title="${esc(mdText(m.name))}">${mdInline(m.name)}</span>
        <span class="cnt" title="已完成 / 适用且有截止日的阶段">${m.plannedCount ? m.doneCount + '/' + m.plannedCount : '—'}</span></button>
      <div class="g-track">${bars || '<span class="bar-note">' + (m.stages.some(s=>s.planStart || s.planEnd) ? '排期不完整' : '未排期') + '</span>'}</div></div>
      <div id="children-${m.id}">${open ? children(m) : ''}</div>`;
  }).join('');

  root.onclick = event => {
    const button = event.target.closest('button');
    if (!button) return;
    const {stage, toggle, delStage, addStage} = button.dataset;
    if (stage) {
      if (!chooseStageAtPoint(button, event)) openStageDrawer(Number(stage));
      return;
    }
    if (delStage) return deleteStage(Number(delStage));
    if (addStage) return openAddStageDrawer(Number(addStage));
    if (!toggle) return;
    const id = Number(toggle), open = !expanded.has(id);
    if (open) expanded.add(id); else expanded.delete(id);
    button.setAttribute('aria-expanded', String(open));
    $('#children-' + id).innerHTML = open ? children(mods.find(m => m.id === id)) : '';
    updateExpandBtn();
  };
  updateExpandBtn();
  const viewport = sc.clientWidth - label;
  sc._timeAxis = {start, monthWidth, viewport};
  if (axisBefore) sc.scrollLeft = (center - start) * monthWidth - viewport / 2;
  else centerToday();
  bindAxisLabels(sc, root, label, rail, todayX);
  if (focusKey) {
    const target = $(focusKey, root) || sc;
    target.focus({preventScroll:true});
    if (target !== sc) target.scrollIntoView({block:'nearest', inline:'nearest'});
  }
}

function updateExpandBtn() {
  const ids = activeModules().map(m => m.id);
  const btn = $('#expand-all');
  if (!btn) return;
  const all = ids.length > 0 && ids.every(id => expanded.has(id));
  btn.textContent = all ? '收起全部' : '展开全部';
  btn.setAttribute('aria-expanded', String(all));
}

/* ============ 渲染：下方三栏 ============ */
// 同一查询重绘时按记录 ID 恢复阅读位置，而不是依赖可能已变化的行号。
function renderPanel(selector, rows, render, empty, query = '') {
  const box = $(selector);
  const same = box.dataset.query === query;
  box.dataset.query = query;
  const old = same ? $$('.mini-row', box) : [];
  const rowId = el => Number(el.dataset.task || el.dataset.risk || el.dataset.agenda);
  const opened = new Set(old.filter(el => $('details[open]', el)).map(rowId));
  const active = box.contains(document.activeElement) ? document.activeElement : null;
  const focusRow = active?.closest('.mini-row');
  const top = box.getBoundingClientRect().top;
  const anchor = box.scrollTop > 0 && old.find(el => el.getBoundingClientRect().bottom > top + 1);
  function findRow(el) {
    if (!el) return -1;
    const oldIndex = old.indexOf(el);
    for (const candidate of [el, old[oldIndex + 1], old[oldIndex - 1]]) {
      if (!candidate) continue;
      const i = rows.findIndex(item => item.id === rowId(candidate));
      if (i >= 0) return i;
    }
    return Math.min(oldIndex, rows.length - 1);
  }
  const pos = findRow(anchor), focusAt = findRow(focusRow);
  const offset = pos >= 0 && rows[pos].id === rowId(anchor) ? anchor.getBoundingClientRect().top - top : 0;
  box.innerHTML = rows.length ? '' : empty;
  if (!rows.length) {
    if (active) $('.head-actions button', box.closest('.card'))?.focus({preventScroll:true});
    return;
  }
  const more = document.createElement('button');
  more.className = 'btn tiny show-more';
  let count = 0;
  function append(size) {
    const start = count;
    const page = rows.slice(start, start + size);
    more.remove();
    box.insertAdjacentHTML('beforeend', page.map(render).join(''));
    count += page.length;
    if (count < rows.length) {
      more.textContent = `继续查看（余 ${rows.length - count} 项）`;
      box.append(more);
    }
    if (start) box.children[start].querySelector('button')?.focus();
  }
  more.onclick = () => append(12);
  append(Math.max(12, old.length, 12 * Math.ceil((Math.max(pos, focusAt) + 1) / 12)));
  for (const detail of $$('.risk-summary', box)) {
    if (opened.has(rowId(detail.closest('.mini-row')))) detail.open = true;
  }
  if (pos >= 0) box.scrollTop += box.children[pos].getBoundingClientRect().top - top - offset;
  else box.scrollTop = 0;
  if (active) {
    const target = focusAt >= 0 ? box.children[focusAt] : null;
    const controls = target && $$('button, summary, a', target);
    const i = focusRow ? $$('button, summary, a', focusRow).indexOf(active) : 0;
    const el = controls?.[i] || controls?.[0] || (more.isConnected ? more : $('button', box.children[count - 1]));
    el?.focus({preventScroll:true});
  }
}

function homeContext(row) {
  const task = row.taskId && getTask(row.taskId);
  const stage = getStage(row.stageId || task?.stageId);
  const module = getModule(row.moduleId || stage?.moduleId || task?.moduleId);
  return {task, stage, module};
}
function visibleOnHome(row) {
  return !homeContext(row).module?.archived;
}
function homePath(row) {
  const {task, stage, module} = homeContext(row);
  const path = [module?.name, stage && stageName(stage), row.owner].filter(Boolean);
  const title = [...path, task?.title].filter(Boolean).map(mdText).join(' · ');
  return `<span class="home-path" title="${esc(title)}">${path.map(mdInline).join(' · ') || '未关联'}</span>`;
}

const initialPrefs = globalThis.BoardPreferences?.get();
let keyPeriod = initialPrefs?.workScope || 'all', agendaByDue = initialPrefs?.agendaOrder === 'due';
let riskPeriod = 'all';
// 首页收起长描述；展开可阅读完整 Markdown 并使用其中的链接。
function riskSummary(r) {
  const description = String(r.desc || '').trim();
  if (!description) return '';
  const body = `<div class="mini-meta risk-description md-content">${mdBlock(description)}</div>`;
  if (description.length <= 48 && !description.includes('\n')) return body;
  return `<details class="risk-summary mini-meta"><summary>
    <span class="excerpt">${mdInline(description)}</span><span class="expand">展开</span><span class="collapse">收起描述</span>
    </summary>${body}</details>`;
}

function renderInsights() {
  const t = todayIso(), weekEnd = addDays(t, 7);
  const until = nextWeekSunday(t);
  const work = DB.tasks
    .filter(x => x.status !== 'done' && x.dueDate && x.dueDate <= until && visibleOnHome(x))
    .sort((a, b) => String(a.dueDate).localeCompare(String(b.dueDate)));
  const sunday = addDays(until, -7);
  const buckets = {all: work, late: [], week: [], next: []};
  for (const x of work) buckets[x.dueDate < t ? 'late' : x.dueDate <= sunday ? 'week' : 'next'].push(x);
  for (const button of $$('#kw-period button')) {
    const k = button.dataset.period;
    button.setAttribute('aria-pressed', String(k === keyPeriod));
    $('b', button).textContent = buckets[k].length;
  }

  const openRisks = (DB.risks || [])
    .filter(r => r.status === 'open' && visibleOnHome(r))
    .sort((a, b) => String(a.due || '9999').localeCompare(String(b.due || '9999')));
  const riskBuckets = {
    all: openRisks,
    late: openRisks.filter(r => r.due && r.due < t),
    soon: openRisks.filter(r => r.due && r.due >= t && r.due <= weekEnd)
  };
  for (const button of $$('#risk-period button')) {
    const k = button.dataset.riskPeriod;
    button.setAttribute('aria-pressed', String(k === riskPeriod));
    $('b', button).textContent = riskBuckets[k].length;
  }

  $('#kw-note').textContent = `截至 ${fmtMD(until)}`;
  $('#kw-period').title = `已逾期 / 本周 ${t} 至 ${sunday} / 下周 ${addDays(sunday,1)} 至 ${until}`;

  renderPanel('#keywork-list', buckets[keyPeriod], x => {
    const late = taskAlerts(x, t).lateDays;
    const flags = taskScheduleHtml(x, t) + taskAlertHtml(x, t);
    return `<div class="mini-row" data-task="${x.id}" title="点击编辑这条工作项">
      <span class="tag task ${esc(x.status)} mini-tag">${TASK_TEXT[x.status] || '待开始'}</span>
      <div class="mini-main">
        <button class="mini-title entry-heading">${mdInline(x.title)}</button>
        <div class="mini-meta">${homePath(x)}</div>
        ${flags ? `<div class="mini-flags">${flags}</div>` : ''}
      </div>
      <span class="mini-date ${late ? 'late' : 'plain'}">${x.dueDate ? fmtFull(x.dueDate) : '未定'}</span>
    </div>`;
  }, `<div class="empty-mini"><span>${({all:'截至下周末没有待办工作项。', late:'没有逾期工作项。', week:'本周没有即将到期的工作项。', next:'下周没有到期的工作项。'})[keyPeriod]}</span><button type="button" class="btn tiny" data-empty-add="task">＋ 新增工作项</button></div>`, keyPeriod);

  renderPanel('#risk-list', riskBuckets[riskPeriod], r => {
    const late = r.due && r.due < t;
    return `<div class="mini-row" data-risk="${r.id}" title="点击编辑这个风险点">
      <span class="pill st-open mini-tag">${RISK_STATUS.open}</span>
      <div class="mini-main">
        <button class="mini-title entry-heading">${mdInline(riskTitle(r))}</button>
        ${riskSummary(r)}
        <div class="mini-meta">${homePath(r)}</div>
      </div>
      <span class="mini-date ${late ? 'late' : 'plain'}">${r.due ? fmtFull(r.due) : '未定'}${late ? '<small>已逾期</small>' : ''}</span>
    </div>`;
  }, `<div class="empty-mini"><span>${riskPeriod === 'all' ? '没有待解决的风险点。' : '当前筛选下没有风险点。'}</span><button type="button" class="btn tiny" data-empty-add="risk">＋ 新增风险点</button></div>`, riskPeriod);

  // 待汇报 / 沟通 / 决策：只列待处理
  const pending = (DB.agenda || [])
    .filter(x => x.status !== 'done' && visibleOnHome(x))
    .sort((a, b) => (agendaByDue && String(a.dueDate || '9999~').localeCompare(String(b.dueDate || '9999~'))) || b.id - a.id);
  $('#agenda-priority').setAttribute('aria-pressed', String(agendaByDue));
  $('#agenda-count').textContent = `${pending.length} 项待处理`;
  renderPanel('#agenda-list', pending, x => {
    const self = recordKey('agenda', x.id);
    const peers = new Set(edgesFor(self).map(edge => edge.from === self ? edge.to : edge.from));
    const meta = [x.moduleId || x.stageId || x.owner ? homePath(x) : '',
      peers.size ? '关联 ' + peers.size + ' 条记录' : ''].filter(Boolean).join(' · ');
    const late = x.dueDate && x.dueDate < t;
    return `
    <div class="mini-row compact" data-agenda="${x.id}" title="点击编辑这条事项">
      <span class="tag ${esc(x.type)} mini-tag">${AGENDA_TYPE[x.type] || '事项'}</span>
      <div class="mini-main"><button class="mini-title entry-heading">${mdInline(x.title)}</button>${meta ? '<div class="mini-meta">' + meta + '</div>' : ''}</div>
      <span class="mini-date ${late ? 'late' : 'plain'}">${x.dueDate ? esc(fmtFull(x.dueDate)) : '未定'}${late ? '<small>已逾期</small>' : ''}</span>
    </div>`;
  }, '<div class="empty-mini"><span>没有待处理的事项。</span><button type="button" class="btn tiny" data-empty-add="agenda">＋ 新增事项</button></div>', agendaByDue ? 'due' : 'new');

  $$('[data-empty-add]').forEach(button => {
    button.onclick = () => {
      const kind = button.dataset.emptyAdd;
      if (kind === 'task') openTaskDrawer(null, null, { level: 1 });
      else if (kind === 'risk') openRiskDrawer(null, 1, {});
      else openAgendaDrawer(null, 1);
    };
  });
}

/* ============ 单工作区与访问路径管理 ============ */
const NAV_PATH = [];
const OPEN_REFRESH = [];
const DRAWER_BACK = [];
let wsPageSeq = 0;
let wsReturnFocus = null;
let wsCancelHide = null;
let wsHistoryPushed = false;
let wsHistoryClosing = false;
let lastMountedTop = null;

const DW = { stage: 480, task: 560, risk: 560, picker: 560, riskList: 520, agendaList: 520, agenda: 560, flow: 1200, flowMain: 1200 };

function resolveOpenLevel(level) {
  if (!NAV_PATH.length) return 0;
  if (level == null) return NAV_PATH.length;
  return Math.min(level, NAV_PATH.length);
}

function ensureEntry(n) {
  while (NAV_PATH.length <= n) {
    const idx = NAV_PATH.length;
    const host = document.createElement('div');
    host.className = 'ws-page';
    host.id = 'ws-page-' + (++wsPageSeq);
    const inner = document.createElement('div');
    inner.className = 'drawer-inner';
    inner.id = 'ws-inner-' + wsPageSeq;
    host.append(inner);
    $('#ws-current').append(host);
    NAV_PATH.push({
      n: idx, host, innerId: inner.id, width: DW.task, kind: 'detail', key: null, title: '',
      sourceCapable: false, opener: document.activeElement, isNew: false
    });
    OPEN_REFRESH[idx] = null;
    DRAWER_BACK[idx] = null;
  }
  return NAV_PATH[n];
}

const LEVELS = new Proxy([], {
  get(target, prop) {
    if (prop === 'length') return Math.max(NAV_PATH.length, 1);
    const n = Number(prop);
    if (Number.isInteger(n) && n >= 0) {
      const entry = ensureEntry(n);
      return { panel: '#workspace', inner: '#' + entry.innerId };
    }
    return target[prop];
  }
});

function setEntryMeta(n, meta) {
  const entry = ensureEntry(n);
  Object.assign(entry, meta, { metaSet: true });
}

function setDw(n, px) {
  const entry = ensureEntry(n);
  entry.width = px >= 880 ? 1200 : px;
  if (px >= 880) entry.kind = 'graph';
}

function inferEntryMeta(n) {
  const entry = ensureEntry(n);
  const inner = entry.host.querySelector(':scope > .drawer-inner');
  if (inner.querySelector('#tk-title')) entry.kind = 'task';
  else if (inner.querySelector('#rk-desc')) entry.kind = 'risk';
  else if (inner.querySelector('#ag-title')) entry.kind = 'agenda';
  else if (inner.querySelector('#tal-list, #rl-list, #fl-list')) { entry.kind = 'list'; entry.sourceCapable = true; }
  else if (inner.querySelector('[data-message-group], [data-ws-messages]')) { entry.kind = 'messages'; entry.sourceCapable = true; }
  else if (inner.querySelector('[data-graph-root], #fw-body')) { entry.kind = 'graph'; entry.sourceCapable = true; }
  else if (inner.querySelector('#stage-scroll, #ns-type')) { entry.kind = 'stage'; entry.sourceCapable = true; }
  else if (inner.querySelector('#module-add-form')) { entry.kind = 'modules'; }
  else if (inner.querySelector('#pk-list')) { entry.kind = 'picker'; }
  if (!entry.title) {
    const h2 = inner.querySelector('.dr-head h2');
    entry.title = h2 ? h2.textContent.trim() : '';
  }
}

let wsStickyObserver = null;
function updateStickyMetrics(pageHost) {
  if (!pageHost || !pageHost.isConnected) return;
  const navH = pageHost.querySelector(':scope > .ws-nav-bar')?.offsetHeight || 0;
  const syncH = pageHost.querySelector(':scope > [data-ws-sync]:not([hidden]):not(.float)')?.offsetHeight || 0;
  const roH = pageHost.querySelector(':scope > [data-ws-readonly]')?.offsetHeight || 0;
  const headH = pageHost.querySelector('.dr-scroll > .dr-head')?.offsetHeight || 0;
  pageHost.style.setProperty('--ws-sticky-h', (navH + syncH + roH + headH) + 'px');
  const footer = pageHost.querySelector(':scope > .drawer-inner > .dr-footer');
  const footH = footer && !footer.hidden ? footer.offsetHeight : 0;
  pageHost.style.setProperty('--ws-footer-h', footH + 'px');
}

function observeStickyMetrics(pageHost) {
  if (wsStickyObserver) wsStickyObserver.disconnect();
  if (!pageHost || typeof ResizeObserver === 'undefined') return;
  wsStickyObserver = new ResizeObserver(() => updateStickyMetrics(pageHost));
  ['.ws-nav-bar', '[data-ws-sync]', '[data-ws-readonly]', '.dr-scroll > .dr-head', '.dr-footer'].forEach(sel => {
    pageHost.querySelectorAll(sel).forEach(el => wsStickyObserver.observe(el));
  });
  updateStickyMetrics(pageHost);
}

function ensureFocusedFieldVisible(el) {
  const pageHost = el?.closest?.('.ws-page');
  if (!pageHost) return;
  const sc = pageHost.querySelector('.dr-scroll');
  if (!sc || !sc.contains(el)) return;
  updateStickyMetrics(pageHost);
  requestAnimationFrame(() => {
    if (!el.isConnected || document.activeElement !== el) return;
    const r = el.getBoundingClientRect();
    const scR = sc.getBoundingClientRect();
    const stickyTop = scR.top + (parseFloat(getComputedStyle(pageHost).getPropertyValue('--ws-sticky-h')) || 0);
    const footer = pageHost.querySelector(':scope > .drawer-inner > .dr-footer');
    const footTop = footer && !footer.hidden ? footer.getBoundingClientRect().top : scR.bottom;
    const gap = footTop - stickyTop;
    if (r.height <= gap - 8) {
      if (r.top < stickyTop + 4) sc.scrollTop -= (stickyTop + 8 - r.top);
      else if (r.bottom > footTop - 4) sc.scrollTop += (r.bottom - (footTop - 8));
    } else if (r.top < stickyTop + 4) {
      sc.scrollTop += (r.top - (stickyTop + 4));
    }
  });
}

function entryLabel(entry) {
  if (!entry) return '上一页';
  const map = { list: '列表', messages: '工作项提醒', graph: '关系图', stage: '阶段', modules: '管理模块', task: '工作项', risk: '风险点', agenda: '事项', picker: '选择页' };
  return entry.title && !/^新|未命名/.test(entry.title) ? entry.title : (map[entry.kind] || '上一页');
}

// 整个工作区只占用一个历史位置。抽屉层级由 NAV_PATH 管，不按层回退浏览器历史。
function pushWsHistory() {
  if (wsHistoryPushed || wsHistoryClosing) return;
  try {
    if (!history.state?.pmWs) history.pushState({ pmWs: 1 }, '');
    wsHistoryPushed = true;
  } catch (e) { /* history 不可用时仍可用页面内返回 */ }
}

function popWsHistory() {
  if (!wsHistoryPushed) return;
  wsHistoryPushed = false;
  if (!history.state?.pmWs) return;
  wsHistoryClosing = true;
  try { history.back(); } catch (e) { wsHistoryClosing = false; }
}

// 只读不等于冻结页面：保留原生滚动与历史展开，只锁定可改写、提交或跳转的控件。
function setReadOnlyRecord(inner, locked) {
  if (!locked) { inner.unlockRecord?.(); return; }
  const scroll = $('.record-editor', inner);
  if (!scroll || inner.unlockRecord) return;
  scroll.tabIndex = 0;
  scroll.setAttribute('role', 'region');
  scroll.setAttribute('aria-label', '只读记录详情');
  const lockControls = () => {
    for (const el of $$('input:enabled, textarea:enabled, select:enabled, button:enabled:not([data-tk-prog-toggle],[data-progress-prev],[data-progress-next])', inner)) {
      el.disabled = true;
      el.dataset.wsLock = 'disabled';
    }
    for (const el of $$('a[href], .more-menu, [data-risk], [contenteditable]', inner)) {
      if (el.inert) continue;
      el.inert = true;
      el.dataset.wsLock = 'inert';
    }
  };
  lockControls();
  // 展开历史进展可能插入新的按钮；仅在此只读编辑器内部观察节点变化。
  const observer = new MutationObserver(lockControls);
  observer.observe(inner, { childList: true, subtree: true });
  inner.unlockRecord = () => {
    observer.disconnect();
    for (const el of $$('[data-ws-lock]', inner)) {
      if (el.dataset.wsLock === 'disabled') el.disabled = false;
      else el.inert = false;
      delete el.dataset.wsLock;
    }
    for (const attr of ['role','aria-label','tabindex']) scroll.removeAttribute(attr);
    delete inner.unlockRecord;
  };
  scroll.focus({preventScroll:true});
}

function mountWorkspace() {
  const ws = $('#workspace');
  const src = $('#ws-source');
  const cur = $('#ws-current');
  if (!NAV_PATH.length) return;
  const root = NAV_PATH[0];
  const top = NAV_PATH[NAV_PATH.length - 1];
  const wasHidden = ws.hidden;
  wsCancelHide?.();
  wsCancelHide = null;
  wsReturnFocus ||= document.activeElement;
  ws.hidden = false;
  requestAnimationFrame(() => { if (NAV_PATH.length) ws.classList.add('open'); });
  pushWsHistory();
  const opening = wasHidden;
  if (top.compactHeader) ws.setAttribute('aria-describedby', 'ws-action');
  else ws.removeAttribute('aria-describedby');

  inferEntryMeta(top.n);
  // 同屏来源列表和详情不能共用一个标题 ID。
  for (const entry of NAV_PATH) {
    const heading = $('.dr-head h2, .ws-nav-compact h2', entry.host);
    if (heading) heading.id = entry === top ? 'ws-title' : entry.host.id + '-title';
    const action = $('.ws-nav-action', entry.host);
    if (action) action.id = entry === top ? 'ws-action' : entry.host.id + '-action';
  }
  const pairable = NAV_PATH.length > 1 && root.sourceCapable &&
    ['list', 'stage', 'messages', 'graph'].includes(root.kind);
  ws.classList.toggle('has-source', !!pairable && root.kind !== 'graph');
  ws.classList.toggle('graph-pair', !!pairable && root.kind === 'graph');
  ws.style.setProperty('--ws-w', top.width + 'px');
  $('.ws-panel', ws).style.setProperty('--ws-w', top.width + 'px');
  $('#drawer-mask').classList.add('show');
  $('main').inert = true;

  if (pairable) {
    if (root.host.parentElement !== src) src.append(root.host);
    src.hidden = false;
    root.host.classList.remove('is-child');
    $('.ws-nav-bar', root.host)?.remove();
  } else {
    src.hidden = true;
    if (top !== root) root.host.remove();
  }

  if (top.host.parentElement !== cur) cur.append(top.host);
  for (let i = 1; i < NAV_PATH.length - 1; i++) NAV_PATH[i].host.remove();

  if (NAV_PATH.length > 1) {
    top.host.classList.add('is-child');
    let bar = $('.ws-nav-bar', top.host);
    if (!bar) {
      bar = document.createElement('div');
      bar.className = 'ws-nav-bar';
      top.host.prepend(bar);
    }
    const fromEntry = NAV_PATH[NAV_PATH.length - 2];
    const backLabel = esc(entryLabel(fromEntry));
    const compact = top.compactHeader;
    bar.classList.toggle('ws-nav-compact', !!compact);
    bar.innerHTML = compact
      ? `<button type="button" data-ws-back aria-label="返回${backLabel}" title="返回${backLabel}">← 返回</button>
         <h2 id="ws-title" title="${esc(compact.record)}">${esc(compact.record)}</h2>
         <span class="ws-nav-action" id="ws-action">${esc(compact.action)}</span>`
      : `<button type="button" data-ws-back aria-label="返回${backLabel}" title="返回${backLabel}">← 返回${backLabel}</button>`;
    $('[data-ws-back]', bar).onclick = () => requestBack();
  } else {
    top.host.classList.remove('is-child');
    $('.ws-nav-bar', top.host)?.remove();
  }

  $$('.dr-x', top.host).forEach(b => {
    b.setAttribute('aria-label', NAV_PATH.length > 1 ? '返回上一页' : '关闭');
    b.onclick = () => requestBack();
  });

  const roEntry = top.readOnlyFrom != null ? NAV_PATH[top.readOnlyFrom] : null;
  const isRo = !!(roEntry && roEntry.draftApi?.isDirty?.());
  top.host.classList.toggle('is-readonly', isRo);
  let roBar = $('[data-ws-readonly]', top.host);
  if (isRo) {
    if (!roBar) {
      roBar = document.createElement('div');
      roBar.setAttribute('data-ws-readonly', '');
      const navBar = $('.ws-nav-bar', top.host);
      if (navBar) navBar.after(roBar); else top.host.prepend(roBar);
    }
    if (!roBar.firstElementChild) roBar.innerHTML = `<span>上一条有未保存的修改，当前记录只读。</span>
      <span class="controls">
        <button type="button" class="btn tiny primary" data-ws-save-a-edit-b>保存上一条并编辑当前记录</button>
        <button type="button" class="btn tiny" data-ws-back-to-a>返回上一条</button>
      </span>`;
    $('[data-ws-save-a-edit-b]', roBar).onclick = async () => {
      const ok = await roEntry.draftApi.save({ close: false });
      if (ok) {
        top.readOnlyFrom = null;
        mountWorkspace();
        OPEN_REFRESH[top.n]?.();
        // 解锁后原操作条已移除，不能让键盘焦点落到页面外。
        const heading = $('.dr-head h2', top.host);
        if (heading && NAV_PATH.at(-1) === top) {
          heading.tabIndex = -1;
          heading.focus({preventScroll:true});
        }
      }
    };
    $('[data-ws-back-to-a]', roBar).onclick = () => doBack();
  } else {
    roBar?.remove();
  }
  const topInner = top.host.querySelector(':scope > .drawer-inner');
  if (topInner) setReadOnlyRecord(topInner, isRo);
  if (!top.host.querySelector(':scope > [data-ws-sync]')) {
    const syncBar = document.createElement('div');
    syncBar.setAttribute('data-ws-sync', '');
    syncBar.hidden = true;
    const navBar = top.host.querySelector(':scope > .ws-nav-bar');
    if (navBar) navBar.after(syncBar); else top.host.prepend(syncBar);
  }

  if (opening || lastMountedTop !== top) {
    const inner = topInner;
    const scroll = $('.dr-scroll', inner);
    if (scroll && top.savedScroll) scroll.scrollTop = top.savedScroll;
    requestAnimationFrame(() => {
      if (top !== NAV_PATH.at(-1) || $('dialog[open]')) return;
      if (typeof top.pendingFocus === 'function') {
        const fn = top.pendingFocus;
        top.pendingFocus = null;
        fn();
        return;
      }
      // 父页刚恢复的触发按钮、表单校验焦点不应被下一帧的自动聚焦覆盖。
      if (top.host.contains(document.activeElement)) return;
      if (top.host.classList.contains('is-readonly')) {
        scroll?.focus({ preventScroll: true });
        return;
      }
      const autoField = top.isNew
        ? inner.querySelector('#tk-title, #rk-title, #ag-title, #ns-name, #module-name, input:not([type=hidden]):not([readonly])')
        : (inner.querySelector('#pk-q') || inner.querySelector('.dr-head h2'));
      if (autoField) {
        if (autoField.tagName === 'H2') autoField.tabIndex = -1;
        autoField.focus({ preventScroll: true });
      }
    });
  }
  lastMountedTop = top;
  renderSyncStatus();
  observeStickyMetrics(top.host);
}


function showLevel(n) {
  ensureEntry(n);
  mountWorkspace();
}

function requestBack() {
  const top = NAV_PATH[NAV_PATH.length - 1];
  if (!top || boardBusy) return;
  if (typeof window.__draftLeaveGuard === 'function' && window.__draftLeaveGuard(top, () => doBack())) return;
  doBack();
}

function discardDrawer(entry) {
  for (const box of $$('board-text',entry.host)) box.dispose();
  entry.host.remove();
  entry.onDiscard?.();
}

function returnToLevel(level) {
  const opener = NAV_PATH[level + 1]?.opener;
  dismissSyncedToast();
  NAV_PATH.splice(level + 1).forEach(discardDrawer);
  OPEN_REFRESH.length = DRAWER_BACK.length = NAV_PATH.length;
  lastMountedTop = null;
  mountWorkspace();
  if (opener?.isConnected && opener.closest('.ws-page') === NAV_PATH[level].host) {
    opener.focus({ preventScroll: true });
  }
  // The parent list can now read a fresh server snapshot; never apply a queued response.
  if (!level && syncPending && NAV_PATH[0].refreshListSnapshot) requestAnimationFrame(checkBoardSoon);
}

function doBack() {
  if (NAV_PATH.length <= 1) { doClose(); return; }
  returnToLevel(NAV_PATH.length - 2);
}

function closeLevel(n) {
  if (n <= 0 || n >= NAV_PATH.length - 1) { requestBack(); return; }
  returnToLevel(n - 1);
}

function doClose() {
  const ws = $('#workspace');
  dismissSyncedToast();
  NAV_PATH.splice(0).forEach(discardDrawer);
  OPEN_REFRESH.length = 0;
  DRAWER_BACK.length = 0;
  ws.classList.remove('open', 'has-source', 'graph-pair');
  $('#drawer-mask').classList.remove('show');
  $('main').inert = false;
  lastMountedTop = null;
  wsCancelHide?.();
  wsCancelHide = BoardOverlay.afterTransition(ws, () => {
    wsCancelHide = null;
    if (!NAV_PATH.length) ws.hidden = true;
  }, {duration:140, property:'opacity'});
  let target = wsReturnFocus;
  wsReturnFocus = null;
  // 保存或窗口变宽后甘特图与摘要会重绘，旧 DOM 已断开，按稳定的记录 ID 找回入口。
  if (target && !target.isConnected) {
    for (const key of ['add-stage', 'stage', 'task', 'risk', 'agenda']) {
      const id = target.getAttribute('data-' + key);
      if (!id) continue;
      target = $('main [data-' + key + '="' + CSS.escape(id) + '"]') || $('#gantt-toggle');
      break;
    }
  }
  if (target?.isConnected) target.focus({ preventScroll: true });
  popWsHistory();
  returnHomeMetric();
  checkBoardSoon();
}

function closeAllDrawers() {
  if (!NAV_PATH.length) return;
  doClose();
}

function refreshOpen(from) {
  for (let i = from || 0; i < NAV_PATH.length; i++) {
    const f = OPEN_REFRESH[i];
    if (typeof f === 'function') {
      try { f(); } catch (e) { console.warn(e); }
    }
  }
}


window.addEventListener('popstate', () => {
  wsHistoryPushed = false;
  if (wsHistoryClosing) {
    wsHistoryClosing = false;
    if (NAV_PATH.length) pushWsHistory(); // 关闭动画中立即打开了另一条记录。
    return;
  }
  if (!NAV_PATH.length) return;
  const top = NAV_PATH.at(-1);
  const dialog = document.activeElement?.closest('dialog[open]') || $$('dialog[open]').at(-1);
  // 弹窗、未保存确认和子页返回后工作区仍在；先补回历史位置，避免连按后退离开页面。
  if (boardBusy || dialog || NAV_PATH.length > 1 || top.draftApi?.isDirty?.()) pushWsHistory();
  if (boardBusy) return;
  if (dialog) {
    if (dialog.requestClose) dialog.requestClose();
    else if (dialog.dispatchEvent(new Event('cancel', { cancelable: true }))) dialog.close();
    return;
  }
  requestBack();
});
/* ============ 类型安全删除预览与执行 ============ */
function deletionPlan(data, target) {
  const kind = target.kind;
  const id = Number(target.id);
  const deletedModuleIds = new Set();
  const deletedStageIds = new Set();
  const deletedTaskIds = new Set();
  const deletedRiskIds = new Set();
  const deletedAgendaIds = new Set();
  let title = '';
  let actionLabel = '';

  if (kind === 'module') {
    const m = (data.modules || []).find(x => x.id === id);
    if (!m) return null;
    title = mdText(m.name);
    actionLabel = '删除模块';
    deletedModuleIds.add(id);
    (data.stages || []).forEach(s => { if (s.moduleId === id) deletedStageIds.add(s.id); });
    (data.tasks || []).forEach(t => { if (deletedStageIds.has(t.stageId)) deletedTaskIds.add(t.id); });
  } else if (kind === 'stage') {
    const s = (data.stages || []).find(x => x.id === id);
    if (!s) return null;
    title = mdText(stageName(s));
    actionLabel = '删除阶段';
    deletedStageIds.add(id);
    (data.tasks || []).forEach(t => { if (deletedStageIds.has(t.stageId)) deletedTaskIds.add(t.id); });
  } else if (kind === 'task') {
    const t = (data.tasks || []).find(x => x.id === id);
    if (!t) return null;
    title = mdText(t.title);
    actionLabel = '删除工作项';
    deletedTaskIds.add(id);
  } else if (kind === 'risk') {
    const r = (data.risks || []).find(x => x.id === id);
    if (!r) return null;
    title = mdText(riskTitle(r));
    actionLabel = '删除风险点';
    deletedRiskIds.add(id);
  } else if (kind === 'agenda') {
    const a = (data.agenda || []).find(x => x.id === id);
    if (!a) return null;
    title = mdText(a.title);
    actionLabel = '删除事项';
    deletedAgendaIds.add(id);
  } else {
    return null;
  }

  const deletedKeys = new Set();
  deletedModuleIds.forEach(x => deletedKeys.add(recordKey('module', x)));
  deletedStageIds.forEach(x => deletedKeys.add(recordKey('stage', x)));
  deletedTaskIds.forEach(x => deletedKeys.add(recordKey('task', x)));
  deletedRiskIds.forEach(x => deletedKeys.add(recordKey('risk', x)));
  deletedAgendaIds.forEach(x => deletedKeys.add(recordKey('agenda', x)));

  const deletedTasks = (data.tasks || []).filter(t => deletedTaskIds.has(t.id));
  const deletedStages = (data.stages || []).filter(s => deletedStageIds.has(s.id));
  const affectedRisks = (data.risks || []).filter(r => !deletedRiskIds.has(r.id) && (
    deletedModuleIds.has(r.moduleId) || deletedStageIds.has(r.stageId) || deletedTaskIds.has(r.taskId)
  ));
  const removedEdges = (data.recordLinks || []).filter(e => deletedKeys.has(e.from) || deletedKeys.has(e.to));
  const unclassifiedAgendas = (data.agenda || []).filter(a => !deletedAgendaIds.has(a.id) &&
    (deletedModuleIds.has(a.moduleId) || deletedStageIds.has(a.stageId)));
  const affectedAgendas = (data.agenda || []).filter(a => !deletedAgendaIds.has(a.id) && (
    (a.taskIds || []).some(x => deletedTaskIds.has(Number(x))) ||
    (a.riskIds || []).some(x => deletedRiskIds.has(Number(x))) ||
    deletedTaskIds.has(Number(a.completionTaskId))
  ));

  const deleteLines = [];
  if (kind === 'module') {
    if (deletedStages.length) deleteLines.push(`${deletedStages.length} 个阶段：${deletedStages.map(s => mdText(stageName(s))).join('、')}`);
    if (deletedTasks.length) deleteLines.push(`${deletedTasks.length} 条工作项：${deletedTasks.slice(0, 6).map(t => mdText(t.title)).join('、')}${deletedTasks.length > 6 ? ' 等' : ''}`);
  } else if (kind === 'stage') {
    if (deletedTasks.length) deleteLines.push(`${deletedTasks.length} 条工作项：${deletedTasks.slice(0, 6).map(t => mdText(t.title)).join('、')}${deletedTasks.length > 6 ? ' 等' : ''}`);
  }
  if (kind === 'task') {
    const t = (data.tasks || []).find(x => x.id === id);
    const progN = (t.progress || []).length;
    const ownRisks = affectedRisks.filter(r => r.taskId === id).length;
    const agN = affectedAgendas.length;
    const otherN = removedEdges.filter(e => e.type !== 'progress').length;
    deleteLines.push(`含 ${progN} 条进展；${ownRisks} 个风险点将失去归属；${agN} 条事项关联、${otherN} 条其他关系将解除`);
  }

  if (kind === 'risk' || kind === 'agenda') {
    const count = recordByKey(recordKey(kind,id),data).progress?.length;
    if (count) deleteLines.push(`含 ${count} 条进展`);
  }
  const unlinkLines = [];
  if (affectedRisks.length && kind !== 'task') unlinkLines.push(`${affectedRisks.length} 个风险点将失去对应归属（风险点本身保留）`);
  if (unclassifiedAgendas.length) unlinkLines.push(`${unclassifiedAgendas.length} 条事项将解除对应的模块或阶段归属（事项本身保留）`);
  if (affectedAgendas.length && kind !== 'task') unlinkLines.push(`${affectedAgendas.length} 条事项将解除失效关联`);
  if (removedEdges.length) unlinkLines.push(`解除 ${removedEdges.length} 条关系（含进展引用）`);
  const pending = affectedAgendas.filter(a => a.status === 'done' && deletedTaskIds.has(a.completionTaskId));
  if (pending.length) unlinkLines.push(`${pending.length} 条已完成事项将恢复为待补录工作项`);
  const keptCompletion = (data.agenda || []).filter(a => !deletedAgendaIds.has(a.id) &&
    a.completionTaskId && !deletedTaskIds.has(Number(a.completionTaskId)) &&
    removedEdges.some(e => e.from === recordKey('agenda', a.id) || e.to === recordKey('agenda', a.id)));
  if (keptCompletion.length) unlinkLines.push('已补录的工作项保留，仅解除关联');

  const draftLines = [];
  const selfKey = recordKey(kind, id);
  if (typeof window.activeDraftInfo === 'function') {
    const info = window.activeDraftInfo(selfKey);
    if (info && info.dirty) draftLines.push(`将放弃本条未保存的修改（${info.summary || '字段或进展变更'}）`);
  }

  return {
    kind, id, title, actionLabel, deletedKeys, deletedModuleIds, deletedStageIds, deletedTaskIds, deletedRiskIds, deletedAgendaIds,
    deleteLines, unlinkLines, draftLines,
    needsName: kind === 'module' || kind === 'stage'
  };
}

window.activeDraftInfo = key => {
  const e = NAV_PATH.find(x => x.key === key && x.draftApi);
  return e ? { dirty: e.draftApi.isDirty(), label: e.title, summary: e.draftApi.summary() } : null;
};
window.hasUnsavedDraft = () => NAV_PATH.some(e => e.draftApi?.isDirty?.());

function applyDeletionToData(next, plan) {
  next.modules = (next.modules || []).filter(m => !plan.deletedModuleIds.has(m.id));
  next.stages = (next.stages || []).filter(s => !plan.deletedStageIds.has(s.id));
  next.tasks = (next.tasks || []).filter(t => !plan.deletedTaskIds.has(t.id));
  next.risks = (next.risks || []).filter(r => !plan.deletedRiskIds.has(r.id));
  next.agenda = (next.agenda || []).filter(a => !plan.deletedAgendaIds.has(a.id));
  next.recordLinks = (next.recordLinks || []).filter(e => !plan.deletedKeys.has(e.from) && !plan.deletedKeys.has(e.to));

  next.risks.forEach(r => {
    if (plan.deletedModuleIds.has(r.moduleId)) r.moduleId = null;
    if (plan.deletedStageIds.has(r.stageId)) r.stageId = null;
    if (plan.deletedTaskIds.has(r.taskId)) r.taskId = null;
  });
  next.agenda.forEach(a => {
    if (plan.deletedModuleIds.has(a.moduleId)) a.moduleId = null;
    if (plan.deletedStageIds.has(a.stageId)) a.stageId = null;
    a.taskIds = (a.taskIds || []).filter(x => !plan.deletedTaskIds.has(Number(x)));
    a.riskIds = (a.riskIds || []).filter(x => !plan.deletedRiskIds.has(Number(x)));
    if (plan.deletedTaskIds.has(Number(a.completionTaskId))) {
      delete a.completionTaskId;
      if (a.status === 'done') a.completionTaskPending = true;
    }
  });
  for (const table of ['tasks', 'risks', 'agenda']) for (const row of next[table]) {
    if (!plan.deletedKeys.has(row.sourceProgress?.record)) continue;
    delete row.sourceProgress;
    if (table === 'tasks' && (!row.owner || !row.dueDate)) row.needInfo = true;
  }
}

function clearDeletedState(plan) {
  plan.deletedModuleIds.forEach(id => expanded.delete(id));
}

let deleteDialogReturnFocus = null;
async function confirmDeletion(target, opts = {}) {
  const plan = deletionPlan(DB, target);
  if (!plan) return Promise.resolve(false);
  try {
    const preview = await repository.request('/deletions/preview', {body:JSON.stringify({type:target.kind,id:Number(target.id)})});
    if (preview.revision !== repository.revision) {
      return toast('数据已变更，请关闭编辑，待自动同步后重新预览。', true);
    }
    if (plan.needsName) {
      plan.confirmedName = preview.name || plan.title;
      plan.title = mdText(plan.confirmedName).trim() || plan.confirmedName;
    }
    plan.transferCount = preview.requirements?.length || 0;
    const sources = preview.unlinked?.sourceProgress?.length;
    if (sources) plan.unlinkLines.push(`${sources} 条记录将保留并解除来源进展`);
  } catch (err) { toast(serverErrorText(err),true); return false; }
  const dialog = $('#delete-dialog');
  deleteDialogReturnFocus = document.activeElement;
  const listHtml = (title, lines) => lines.length
    ? `<div class="dr-sect tight"><h3>${title}</h3><ul class="del-list">${lines.map(l => `<li>${esc(l)}</li>`).join('')}</ul></div>` : '';
  dialog.innerHTML = `
    <h2 id="delete-dialog-title">${esc(plan.actionLabel)}</h2>
    <div class="delete-impacts" role="region" tabindex="0" aria-label="删除对象及影响">
    <p class="delete-target" id="delete-target">${esc(plan.title)}</p>
    <p class="small muted">删除后无法撤销。请核对以下实际影响：</p>
    ${listHtml('将删除', plan.deleteLines)}
    ${listHtml('将解除关联 / 失去归属', plan.unlinkLines)}
    ${listHtml('将放弃的草稿', plan.draftLines)}
    ${plan.transferCount ? `<label class="field"><span>将 ${plan.transferCount} 条需求及其进展、关联转移至</span>
      <select data-transfer><option value="">请选择其他模块</option>${DB.modules.filter(m=>m.id!==plan.id).map(m=>`<option value="${m.id}">${esc(mdText(m.name))}${m.archived?'（已归档）':''}</option>`).join('')}</select></label>
      ${DB.modules.length===1?'请先创建一个接收需求的模块。':''}` : ''}
    ${plan.needsName ? `
      <label class="field" style="margin-top:12px"><span>请输入上方完整名称以确认级联删除</span>
        <input type="text" data-delete-name-input data-expected-name="${esc(plan.title)}" aria-describedby="delete-target" autocomplete="off">
      </label>` : ''}
    </div>
    <div class="controls delete-actions">
      <button type="button" class="btn" data-delete-cancel>取消</button>
      <button type="button" class="btn danger" data-delete-confirm ${plan.needsName ? 'disabled' : ''}>确认${esc(plan.actionLabel)}</button>
    </div>`;
  const nameInput = $('[data-delete-name-input]', dialog);
  const confirmBtn = $('[data-delete-confirm]', dialog);
  if (nameInput) {
    const transfer = dialog.querySelector('[data-transfer]');
    nameInput.oninput = () => { confirmBtn.disabled = nameInput.value.trim() !== plan.title || !!(transfer && !transfer.value); };
    if (transfer) {
      transfer.onchange = nameInput.oninput;
      confirmBtn.textContent = '转移需求并删除模块';
    }
  }
  return new Promise(resolve => {
    const finish = ok => {
      dialog.close();
      if (deleteDialogReturnFocus && deleteDialogReturnFocus.isConnected) deleteDialogReturnFocus.focus();
      resolve(ok);
    };
    $('[data-delete-cancel]', dialog).onclick = () => finish(false);
    dialog.oncancel = e => { e.preventDefault(); finish(false); };
    confirmBtn.onclick = async () => {
      if (plan.needsName && nameInput.value.trim() !== plan.title) return;
      const next = clone(DB);
      applyDeletionToData(next, plan);
      const result = await commitCandidate(next, { skipRender:true, skipRefresh:true,
        directOp: {op:'delete', type:target.kind, id:Number(target.id), ...(plan.transferCount ? {transferTo:Number(dialog.querySelector('[data-transfer]').value)} : {})},
        acknowledgements: plan.needsName ? [{type:plan.kind, id:plan.id, name:plan.confirmedName}] : [] });
      if (!result.ok) return;
      clearDeletedState(plan);
      if (typeof opts.onDeleted === 'function') opts.onDeleted(plan);
      dialog.close();
      if (typeof opts.keepWorkspace !== 'function' || !opts.keepWorkspace(plan)) closeAllDrawers();
      renderAll();
      toast('已删除「' + plan.title + '」');
      resolve(true);
    };
    dialog.setAttribute('aria-describedby','delete-target');
    dialog.showModal();
    $('[data-delete-cancel]', dialog).focus({preventScroll:true});
  });
}

/* ============ 模块管理（D01） ============ */
const moduleManagerState = { name: '', undo: null };

function openModuleManager(focusId, focusAction) {
  const level = resolveOpenLevel(0);
  const inner = $(LEVELS[level].inner);
  const modules = modulesWithStages().filter(m => !m.archived);
  const archived = modulesWithStages().filter(m => m.archived);
  const previousScroll = $('#module-add-form', inner) ? $('.dr-scroll', inner).scrollTop : 0;
  inner.innerHTML = `
    <div class="dr-scroll">
      <div class="dr-head">
        <div><h2 id="ws-title">管理模块</h2></div>
        <button class="dr-x" type="button" aria-label="关闭">×</button>
      </div>
      <div class="dr-sect">
        <form id="module-add-form" class="module-add-row" novalidate>
          <label class="field" style="flex:1;margin-bottom:0"><span>新模块名称</span>
            <input type="text" id="module-name" value="${esc(moduleManagerState.name)}" placeholder="输入模块名称" aria-required="true" aria-describedby="module-name-err">
          </label>
          <button type="submit" class="btn primary" style="margin-top:20px">添加</button>
        </form>
        <div class="field-err" id="module-name-err" role="alert" hidden></div>
      </div>
      <div class="dr-sect">
        <div class="tl-head"><span>甘特图模块顺序</span>
          ${moduleManagerState.undo ? '<button type="button" class="btn tiny ghost" data-module-undo>撤销排序</button>' : ''}
        </div>
        <p class="small muted">所有阶段已完成后，可在「更多」中归档。归档后，模块及所属记录将从首页隐藏。</p>
        ${modules.length ? modules.map((m, index) => `
          <div class="fl-item" data-module-row="${m.id}">
            <span class="mini-title">${mdInline(m.name)}</span>
            <span class="mini-note">${m.stages.length ? `${m.completedCount}/${m.stages.length} 已完成` : '暂无阶段'}</span>
            <button type="button" class="btn tiny" data-module="${m.id}" data-action="up"
              aria-label="上移 ${esc(mdText(m.name))}" ${index === 0 ? 'disabled' : ''}>上移</button>
            <button type="button" class="btn tiny" data-module="${m.id}" data-action="down"
              aria-label="下移 ${esc(mdText(m.name))}" ${index === modules.length - 1 ? 'disabled' : ''}>下移</button>
            <details class="more-menu">
              <summary class="btn tiny ghost" aria-label="更多操作 ${esc(mdText(m.name))}">更多</summary>
              <div class="more-pop">
                <button type="button" class="btn tiny" data-module="${m.id}" data-action="archive"
                  aria-label="归档模块 ${esc(mdText(m.name))}" ${m.stages.length && m.completedCount === m.stages.length ? '' : 'disabled'}>归档模块</button>
                <button type="button" class="btn tiny danger" data-module="${m.id}" data-action="delete"
                  aria-label="删除模块 ${esc(mdText(m.name))}">删除模块</button>
              </div>
            </details>
          </div>`).join('') : '<div class="empty-mini">暂无使用中的模块。</div>'}
      </div>
      ${archived.length ? `<div class="dr-sect">
        <div class="tl-head"><span>已归档（${archived.length}）</span></div>
        ${archived.map(m=>`<div class="fl-item" data-module-row="${m.id}">
          <span class="mini-title">${mdInline(m.name)}</span>
          <span class="mini-note">${m.stages.length} 个阶段</span>
          <button type="button" class="btn tiny" data-module="${m.id}" data-action="activate"
            aria-label="重新激活 ${esc(mdText(m.name))}">重新激活</button>
        </div>`).join('')}
      </div>` : ''}
    </div>`;
  setDw(level, DW.stage);
  setEntryMeta(level, { kind: 'modules', key: 'modules', title: '管理模块', width: DW.stage });
  showLevel(level);
  OPEN_REFRESH[level] = null;
  $('.dr-scroll', inner).scrollTop = previousScroll;

  BoardText.mount($('#module-name',inner));
  $('#module-name', inner).addEventListener('input', e => {
    moduleManagerState.name = e.target.value;
    if (moduleManagerState.name.trim()) {
      e.target.removeAttribute('aria-invalid');
      const err = $('#module-name-err', inner);
      err.hidden = true;
      err.textContent = '';
    }
  });
  $('#module-add-form', inner).onsubmit = async event => {
    event.preventDefault();
    const name = $('#module-name', inner).value.trim();
    const err = $('#module-name-err', inner);
    if (!name) {
      err.hidden = false;
      err.textContent = '请填写模块名称';
      $('#module-name', inner).setAttribute('aria-invalid', 'true');
      $('#module-name', inner).focus();
      return;
    }
    err.hidden = true;
    const next = clone(DB);
    const orderNo = next.modules.reduce((max, m) => Math.max(max, Number(m.orderNo) || 0), 0) + 1;
    const module = { id: nextId(next.modules,'module'), name, orderNo };
    const projectId = next.project?.id ?? modules[0]?.projectId;
    if (projectId != null) module.projectId = projectId;
    next.modules.push(module);
    if (!(await commitCandidate(next, {skipRender:true})).ok) return;
    expanded.add(module.id);
    moduleManagerState.name = '';
    moduleManagerState.undo = null;
    renderAll();
    openModuleManager();
    $('#module-name', inner).focus();
    toast('已新增模块');
  };

  $$('[data-module][data-action]', inner).forEach(button => {
    button.onclick = async () => {
      const id = Number(button.dataset.module);
      const action = button.dataset.action;
      if (action === 'delete') {
        confirmDeletion({ kind: 'module', id }, { keepWorkspace: () => true, onDeleted: () => { moduleManagerState.undo = null; openModuleManager(); } });
      } else if (action === 'archive' || action === 'activate') {
        const next = clone(DB);
        const archive = action === 'archive';
        next.modules.find(m => m.id === id).archived = archive;
        if (!(await commitCandidate(next)).ok) return;
        moduleManagerState.undo = null;
        openModuleManager(id, archive ? 'activate' : 'more');
        toast(archive ? '模块已归档，可在管理模块中重新激活' : '模块已重新激活');
      } else if (await moveModule(id, action === 'up' ? -1 : 1)) {
        openModuleManager(id, action);
      }
    };
  });
  const undoBtn = $('[data-module-undo]', inner);
  if (undoBtn) undoBtn.onclick = async () => {
    const u = moduleManagerState.undo;
    if (u && await moveModule(u.id, u.step, true)) {
      moduleManagerState.undo = null;
      openModuleManager(u.id, u.step === -1 ? 'up' : 'down');
    }
  };

  if (focusId != null) {
    const target = `[data-module="${focusId}"]`;
    const preferred = focusAction === 'more' ? $(`[data-module-row="${focusId}"] summary`,inner)
      : $(target + `[data-action="${focusAction}"]`, inner);
    const fallback = $(target + ':not(:disabled)', inner);
    (preferred && !preferred.disabled ? preferred : fallback)?.focus({ preventScroll: !['activate','more'].includes(focusAction) });
  }
}

async function moveModule(id, step, isUndo = false) {
  if (step !== -1 && step !== 1) return false;
  const modules = clone(sortedModules());
  const from = modules.findIndex(m => m.id === id);
  let to = from + step;
  while (modules[to]?.archived) to += step;
  if (from === -1 || to < 0 || to >= modules.length) return false;
  [modules[from], modules[to]] = [modules[to], modules[from]];
  modules.forEach((m, index) => { m.orderNo = index + 1; });
  const next = clone(DB);
  next.modules = modules;
  if (!(await commitCandidate(next, {directOp: {op:'reorder', type:'module', data:{ids:modules.map(m => m.id)}}})).ok) return false;
  if (!isUndo) moduleManagerState.undo = { id, step: -step };
  return true;
}


function timelineItem(t) {
  const done = t.status === 'done';
  const late = taskAlerts(t).lateDays;
  const cls = done ? 'done' : (late ? 'late' : 'normal');
  const lateDone = done && t.actualDate && t.dueDate && t.actualDate > t.dueDate;
  const right = done
    ? `<span class="tl-tick ${lateDone ? 'late' : ''}">${TICK_SVG}<span>${t.actualDate ? '实际完成 ' + fmtFull(t.actualDate) : '计划完成 ' + fmtFull(t.dueDate)}</span></span>`
    : `<span class="tl-date">${t.dueDate ? '计划 ' + fmtFull(t.dueDate) : '未定日期'}</span>`;
  const rn = taskRisks(t.id).filter(r => r.status === 'open').length;
  const nx = linksFrom(t.id).length;
  return `<div class="tl-item ${cls}" data-task="${t.id}">
    <span class="tl-dot"></span>
    <div class="tl-body">
      <div class="tl-title"><button type="button" class="record-jump tl-open" data-open-task-title="${t.id}">${mdInline(t.title)}</button>${rn ? `<span class="tl-flag">风险 ${rn}</span>` : ''}${nx ? `<span class="tl-flag flow">下一步 ${nx}</span>` : ''}</div>
      <div class="tl-sub">${right}${taskScheduleHtml(t)}${taskAlertHtml(t)}${t.owner ? `<span class="tl-owner">${mdInline(t.owner)}</span>` : ''}</div>
    </div></div>`;
}

const stageDrafts = new Map();
function openStageDrawer(stageId) {
  const st = getStage(stageId);
  if (!st) return;
  const m = getModule(st.moduleId);
  if (!m) return;
  const meta = STAGE_MAP[st.stageKey] || { name: st.stageKey };
  const stageNameV = st.name || meta.name;
  const tasks = stageTasks(st.id);
  const doneN = tasks.filter(t => t.status === 'done').length;
  if (!stageDrafts.has(stageId)) {
    stageDrafts.set(stageId, { planStart: st.planStart || '', planEnd: st.planEnd || '', status: st.status, cleared: false });
  }
  const sd = stageDrafts.get(stageId);
  const isDirty = () => sd.planStart !== (st.planStart || '') || sd.planEnd !== (st.planEnd || '') || sd.status !== st.status;

  const inner = $(LEVELS[0].inner);
  const previous = $('#stage-scroll', inner);
  const previousScroll = previous?.dataset.stageId === String(stageId) ? previous.scrollTop : 0;
  inner.innerHTML = `
    <div class="dr-scroll" id="stage-scroll" data-stage-id="${stageId}">
      <div class="dr-head">
        <div><h3 data-stage-caption>${mdInline(m.name)} · ${esc(meta.abbr || '阶段')}${st.planStart && st.planEnd ? ' · ' + stageDays(st) + ' 天' : ''}</h3><h2 id="ws-title">${mdInline(stageNameV)}</h2></div>
        <button class="dr-x">×</button>
      </div>
      <div class="dr-sect" style="border-top:0;padding-top:0;margin-top:18px">
        <label class="field"><span>当前状态</span>
          <select id="st-status">
            ${Object.keys(STATUS_TEXT).map(k => `<option value="${k}" ${sd.status === k ? 'selected' : ''}>${STATUS_TEXT[k]}</option>`).join('')}
          </select>
        </label>
        <div class="row2">
          <label class="field"><span>计划开始</span><input type="date" id="st-start" value="${esc(sd.planStart)}"></label>
          <label class="field"><span>计划截止</span><input type="date" id="st-end" value="${esc(sd.planEnd)}"></label>
        </div>
        <div class="controls" style="margin-bottom:8px">
          ${st.planStart || st.planEnd || sd.planStart || sd.planEnd ? '<button type="button" class="btn tiny ghost" data-stage-clear-schedule>清除排期</button>' : ''}
          ${st.isEstimated ? '<span class="tag task doing">系统推算 · 修改日期并保存后转为确认值</span>' : ''}
        </div>
        <div class="field-err" id="st-date-err" role="alert" hidden></div>
      </div>
      <div class="dr-sect">
        <div class="tl-head">
          <span>工作项 <b>${tasks.length}</b> · 完成 <b>${doneN}</b></span>
          <button class="btn tiny primary" id="btn-new-task">新增工作项</button>
        </div>
        <div class="timeline">
          ${tasks.length ? tasks.map(timelineItem).join('') : '<div class="tl-empty">还没有工作项，点右上角新增</div>'}
        </div>
      </div>
    </div>
    ${isDirty() ? `
    <footer class="dr-footer controls">
      <span class="small muted" style="margin-right:auto">未保存</span>
      <button type="button" class="btn primary" id="st-save" data-ws-save>保存阶段</button>
    </footer>` : ''}`;
  setDw(0, DW.stage);
  setEntryMeta(0, { kind: 'stage', key: 'stage:' + stageId, title: mdText(stageNameV), sourceCapable: true, width: DW.stage });
  showLevel(0);
  NAV_PATH[0].draftApi = {
    isDirty,
    summary: () => '阶段状态或排期',
    discard: () => stageDrafts.delete(stageId),
    save: async () => {
      const ok = await saveStage();
      if (ok) OPEN_REFRESH[0]?.();
      return ok;
    }
  };
  OPEN_REFRESH[0] = () => openStageDrawer(stageId);

  $('#stage-scroll', inner).scrollTop = previousScroll;
  const syncStageFooter = () => {
    const dirty = isDirty();
    let footer = $('.dr-footer', inner);
    if (dirty && !footer) {
      inner.insertAdjacentHTML('beforeend', `<footer class="dr-footer controls"><span class="small muted" style="margin-right:auto">未保存</span><button type="button" class="btn primary" id="st-save" data-ws-save>保存阶段</button></footer>`);
      bindStageSave();
    } else if (!dirty && footer) {
      footer.remove();
    }
  };
  const saveStage = async () => {
    const err = $('#st-date-err', inner);
    const s = sd.cleared ? '' : $('#st-start', inner).value;
    const e = sd.cleared ? '' : $('#st-end', inner).value;
    err.hidden = true;
    $('#st-start', inner).removeAttribute('aria-invalid');
    $('#st-end', inner).removeAttribute('aria-invalid');
    if ((s && !e) || (!s && e)) {
      err.hidden = false;
      err.textContent = '计划开始与计划截止需成对填写，或点「清除排期」成对清空';
      $('#' + (s ? 'st-end' : 'st-start'), inner).setAttribute('aria-invalid', 'true');
      $('#' + (s ? 'st-end' : 'st-start'), inner).focus();
      return false;
    }
    if (s && e && e < s) {
      err.hidden = false;
      err.textContent = '计划截止不能早于计划开始';
      $('#st-end', inner).setAttribute('aria-invalid', 'true');
      $('#st-end', inner).focus();
      return false;
    }
    const next = clone(DB);
    const st2 = next.stages.find(x => x.id === st.id);
    const datesChanged = (st2.planStart || '') !== s || (st2.planEnd || '') !== e;
    st2.planStart = s || null;
    st2.planEnd = e || null;
    st2.status = $('#st-status', inner).value;
    if (datesChanged) st2.isEstimated = 0;
    if (!(await commitCandidate(next)).ok) return false;
    stageDrafts.delete(stageId);
    toast('已保存阶段');
    return true;
  };
  const bindStageSave = () => {
    const btn = $('#st-save', inner);
    if (btn) btn.onclick = async () => { if (await saveStage()) openStageDrawer(stageId); };
  };
  $('#st-status', inner).onchange = e => { sd.status = e.target.value; sd.cleared = false; syncStageFooter(); };
  $('#st-start', inner).oninput = e => { sd.planStart = e.target.value; sd.cleared = false; syncStageFooter(); };
  $('#st-end', inner).oninput = e => { sd.planEnd = e.target.value; sd.cleared = false; syncStageFooter(); };
  $('[data-stage-clear-schedule]', inner)?.addEventListener('click', () => {
    sd.planStart = ''; sd.planEnd = ''; sd.cleared = true;
    $('#st-start', inner).value = '';
    $('#st-end', inner).value = '';
    syncStageFooter();
  });
  bindStageSave();

  $('#btn-new-task', inner).onclick = () => openFromSource(0, next => openTaskDrawer(st.id, null, { level: next }));
  $$('.tl-item', inner).forEach(el => {
    el.onclick = ev => {
      if (ev.target.closest('a')) return;
      const t = getTask(Number(el.dataset.task));
      if (t) openFromSource(0, next => openTaskDrawer(st.id, t, { level: next }));
    };
  });
}

function openAddStageDrawer(moduleId) {
  const m = getModule(moduleId);
  if (!m) return;
  const stages = sortedStages(moduleId);
  const last = stages[stages.length - 1];
  const start = (last && last.planEnd) ? addDays(last.planEnd, 1) : todayIso();
  const end = addDays(start, 14);
  const first = STAGE_DEF[0];

  $(LEVELS[0].inner).innerHTML = `
    <div class="dr-scroll">
      <div class="dr-head">
        <div><h3>${mdInline(m.name)}</h3><h2 id="ws-title">新增阶段</h2></div>
        <button class="dr-x">×</button>
      </div>
      <div class="dr-sect" style="border-top:0;padding-top:0;margin-top:18px">
        <label class="field"><span>阶段类型</span>
          <select id="ns-type">
            ${STAGE_DEF.map(d => `<option value="${d.key}">${d.name}</option>`).join('')}
          </select>
        </label>
        ${mdField("ns-name", "阶段名称", first.name, { kind: "title", placeholder: "默认同类型名，可自定义" })}
        <div class="row2">
          <label class="field"><span>计划开始 <b class="req">*</b></span><input type="date" id="ns-start" value="${start}"></label>
          <label class="field"><span>计划截止 <b class="req">*</b></span><input type="date" id="ns-end" value="${end}"></label>
        </div>
        <div class="field-err" id="ns-date-err" role="alert" hidden></div>
        <label class="field"><span>状态</span>
          <select id="ns-status">
            ${Object.keys(STATUS_TEXT).map(k => `<option value="${k}">${STATUS_TEXT[k]}</option>`).join('')}
          </select>
        </label>
      </div>
    </div>
    <footer class="dr-footer controls">
      <button class="btn ghost" id="ns-cancel">取消</button>
      <button class="btn primary" id="ns-save" data-ws-save>创建阶段</button>
    </footer>`;
  setDw(0, DW.stage);
  setEntryMeta(0, { kind: 'stage', key: 'stage:new:' + moduleId, title: '新增阶段', isNew: true, width: DW.stage });
  showLevel(0);
  OPEN_REFRESH[0] = null;

  const inner = $(LEVELS[0].inner);
  mountMarkdown(inner);
  let nameTouched = false;
  $('#ns-name', inner).addEventListener('input', () => { nameTouched = true; });
  $('#ns-type', inner).onchange = () => {
    const d = STAGE_DEF.find(x => x.key === $('#ns-type', inner).value);
    const name = $('#ns-name', inner);
    if (d && (!nameTouched || !name.value.trim())) {
      name.value = d.name;
      nameTouched = false;
      name.dispatchEvent(new Event('input'));
    }
  };
  $('#ns-cancel', inner).onclick = () => closeLevel(0);
  const stageValues = () => JSON.stringify(['type','name','start','end','status'].map(k => $('#ns-' + k, inner).value));
  const initialStage = stageValues();
  const saveNewStage = async () => {
    const type = $('#ns-type', inner).value;
    const def = STAGE_DEF.find(x => x.key === type) || STAGE_DEF[0];
    const name = mdValue('ns-name', inner) || def.name;
    const startV = $('#ns-start', inner).value, endV = $('#ns-end', inner).value;
    const err = $('#ns-date-err', inner);
    err.hidden = true;
    $('#ns-start', inner).removeAttribute('aria-invalid');
    $('#ns-end', inner).removeAttribute('aria-invalid');
    if (!startV || !endV) {
      err.hidden = false;
      err.textContent = '请填写计划开始与计划截止日期';
      const bad = $('#' + (!startV ? 'ns-start' : 'ns-end'), inner);
      bad.setAttribute('aria-invalid', 'true');
      bad.focus();
      return;
    }
    if (endV < startV) {
      err.hidden = false;
      err.textContent = '计划截止不能早于计划开始';
      const bad = $('#ns-end', inner);
      bad.setAttribute('aria-invalid', 'true');
      bad.focus();
      return;
    }

    const next = clone(DB);
    const maxSeq = next.stages.filter(x => x.moduleId === moduleId)
      .reduce((mx, x) => Math.max(mx, x.seq || 0), 0);
    next.stages.push({
      id: nextId(next.stages,'stage'),
      moduleId,
      stageKey: type,
      name: name === def.name ? null : name,
      seq: maxSeq + 1,
      planStart: startV,
      planEnd: endV,
      status: $('#ns-status', inner).value,
      progress: 0,
      isEstimated: 0
    });
    if (!(await commitCandidate(next, {skipRender:true})).ok) return false;
    NAV_PATH[0].draftApi = null;
    expanded.add(moduleId);
    renderAll();
    toast('已添加阶段「' + name + '」');
    return true;
  };
  NAV_PATH[0].draftApi = {
    isDirty: () => stageValues() !== initialStage,
    summary: () => '新增阶段的名称、类型、排期或状态',
    save: saveNewStage
  };
  $('#ns-save', inner).onclick = async () => { if (await saveNewStage()) closeLevel(0); };
}

function deleteStage(stageId) {
  confirmDeletion({ kind: 'stage', id: stageId });
}

/* ============ 顺序关系（next 的兼容投影 DB.links） ============ */
function chainSet(id) {
  const out = new Map(), inn = new Map();
  (DB.links || []).forEach(l => {
    if (!out.has(l.from)) out.set(l.from, []);
    out.get(l.from).push(l.to);
    if (!inn.has(l.to)) inn.set(l.to, []);
    inn.get(l.to).push(l.from);
  });
  const set = new Set([id]);
  const walk = (start, map) => {
    const q = [start], seen = new Set([start]);
    while (q.length) {
      const n = q.shift();
      (map.get(n) || []).forEach(x => {
        if (!seen.has(x) && getTask(x)) { seen.add(x); set.add(x); q.push(x); }
      });
    }
  };
  walk(id, out); walk(id, inn);
  return set;
}

/* ============ 工作项抽屉 ============ */
function riskTitle(r) {
  if (!r) return '';
  const t = (r.title || '').trim();
  if (t) return t;
  const line = String(r.desc || '').split('\n').map(s => s.trim()).find(Boolean);
  return line ? mdText(line) : '未命名风险点';
}

function riskRowHtml(r) {
  const late = r.due && r.due < todayIso() && r.status === 'open';
  return `<div class="fl-item" data-risk="${r.id}" title="点击编辑这个风险点">
    <span class="pill st-${esc(r.status)}">${RISK_STATUS[r.status] || '待解决'}</span>
    <span class="mini-title" title="${esc(mdText(r.desc))}">${mdInline(r.title || r.desc || '未命名风险点')}</span>
    <span class="mini-note" style="${late ? 'color:var(--danger)' : ''}">${r.due ? fmtFull(r.due) : '无限期'}</span>
  </div>`;
}



function openQuickItem(item) {
  const f = item.fields || {};
  if (item.kind === 'task') {
    openTaskDrawer(f.stageId ?? null, null, {level:1, prefill:f, quickCreate:true});
    return true;
  }
  if (item.kind === 'risk') {
    openRiskDrawer(null, 1, {prefill:f});
    return true;
  }
  if (item.kind === 'agenda') {
    openAgendaDrawer(null, 1, {prefill:f});
    return true;
  }
  if (item.kind === 'requirement') {
    sessionStorage.setItem('tm-board-quick-prefill', JSON.stringify({kind:'requirement', fields:f}));
    location.href = '/requirements';
    return true;
  }
  if (item.kind === 'progress') {
    const target = f.targetKey;
    const rec = recordByKey(target);
    if (!rec) { toast('请选择有效的所属记录',true); return false; }
    if (target.startsWith('requirement:')) {
      sessionStorage.setItem('tm-board-quick-prefill', JSON.stringify({
        kind:'requirement-progress', targetKey:target, fields:{date:f.date || '', body:f.body || ''}
      }));
      location.href = '/requirements';
      return true;
    }
    const type = target.split(':')[0];
    const prefill = {date:f.date || '', body:f.body || ''};
    if (type === 'task') openTaskDrawer(rec.stageId ?? null, rec, {level:1, progressPrefill:prefill});
    else if (type === 'risk') openRiskDrawer(rec.id, 1, {progressPrefill:prefill});
    else if (type === 'agenda') openAgendaDrawer(rec.id, 1, {progressPrefill:prefill});
    return true;
  }
  return false;
}
function consumeQuickPrefill() {
  let saved = null;
  try {
    saved = JSON.parse(sessionStorage.getItem('tm-board-quick-prefill') || 'null');
    sessionStorage.removeItem('tm-board-quick-prefill');
  } catch (_err) { return; }
  if (!saved?.fields) return;
  if (saved.kind === 'task') openTaskDrawer(saved.fields.stageId ?? null, null, {level:1, prefill:saved.fields, quickCreate:true});
  else if (saved.kind === 'risk') openRiskDrawer(null, 1, {prefill:saved.fields});
  else if (saved.kind === 'agenda') openAgendaDrawer(null, 1, {prefill:saved.fields});
}
function openTaskDrawer(stageId, task, opt = {}) {
  openRecordForm('task', task?.id, opt.level, { ...opt, stageId });
}
function openRiskDrawer(id, level, preset = {}) {
  openRecordForm('risk', id, level, preset);
}
function openAgendaDrawer(id, level, preset = {}) {
  openRecordForm('agenda', id, level, preset);
}

// 同一套归类控件。工作项只保存 stageId；模块由阶段推导，不能出现两个互相矛盾的归属。
function categoryFields(prefix, v, required, locked) {
  const mid = getStage(v.stageId)?.moduleId || v.moduleId;
  const star = required ? ' <b class="req">*</b>' : '';
  return `<div class="row2 record-category">
    <label class="field"><span>模块${star}</span>
      <select id="${prefix}-module" ${locked ? 'disabled' : ''}>
        <option value="">${required ? '请选择模块' : '待归类'}</option>
        ${moduleOptionList().map(([id, name]) => `<option value="${id}" ${Number(id) === mid ? 'selected' : ''}>${esc(name)}</option>`).join('')}
      </select>
    </label>
    <label class="field"><span>阶段${star}</span>
      <select id="${prefix}-stage" ${!mid || locked ? 'disabled' : ''}>${recordStageOptions(mid, v.stageId, required)}</select>
    </label>
  </div>`;
}
function recordStageOptions(mid, sid, required) {
  const stages = mid ? sortedStages(mid) : [];
  const empty = !mid ? '请先选择模块' : !stages.length ? '该模块尚无阶段' : required ? '请选择阶段' : '待归类';
  return `<option value="">${empty}</option>` + stages.map(s =>
    `<option value="${s.id}" ${s.id === sid ? 'selected' : ''}>${esc(mdText(stageName(s)))}</option>`).join('');
}
function recordDate(id, label, date, required = false, locked = false) {
  return `<label class="field"><span>${label}${required ? ' <b class="req">*</b>' : ''}</span>
    <input id="${id}" type="date" value="${esc(date)}" ${required ? 'aria-required="true"' : ''} ${locked ? 'readonly' : ''}></label>`;
}
function recordStatus(id, label, opts, value) {
  return `<div class="field record-status"><span>${label}</span>${seg(id, opts, value)}</div>`;
}
function taskDetails(v, fromAgenda, optional) {
  return `
    ${fromAgenda ? '<input type="hidden" id="tk-status" value="done"><p class="small muted">补录已完成工作项：计划与实际完成日期保持一致。</p>'
      : recordStatus('tk-status', '状态', TASK_TEXT, v.status)}
    <div class="row2">
      ${recordDate('tk-plan-start', '计划开始日期', v.planStart)}
      ${recordDate('tk-due', '计划完成日期', v.dueDate, !optional, !!fromAgenda)}
    </div>
    <div class="small muted" data-task-schedule></div>
    ${mdField('tk-owner', '经办 / 联系人', v.owner, { kind:'contact', required:!optional })}
    ${mdField('tk-detail', '工作项描述', v.detail, { required:true, placeholder:'说明具体工作、交付物和验收要求', ai:'detail' })}
    <div id="tk-done-wrap" class="record-outcome">
      ${recordDate('tk-actual', '实际完成日期', v.actualDate, true)}
      ${mdField('tk-result', '完成结果', v.result, { required:true, placeholder:'完成了什么、产出在哪里', ai:'result' })}
    </div>`;
}
function riskDetails(v, locked) {
  return `
    ${recordStatus('rk-status', '状态', RISK_STATUS, v.status)}
    <div class="row2">
      ${recordDate('rk-due', '计划完成日期', v.due)}
      ${mdField('rk-owner', '经办 / 联系人', v.owner, { kind:'contact' })}
    </div>
    ${mdField('rk-desc', '风险描述', v.desc, {required:true, placeholder:'可能影响什么，影响有多大', ai:'desc'})}
    ${mdField('rk-action', '避险举措', v.action, {placeholder:'如何规避或应对这个风险', ai:'action'})}
    <div id="rk-resolved-wrap" class="record-outcome">
      ${recordDate('rk-resolved','<span id="rk-date-label">解决日期</span>',v.resolvedAt)}
      ${mdField('rk-note','解决说明 / 忽略原因',v.note,{placeholder:'记录处理结果或忽略原因', ai:'note'})}
    </div>
    ${locked ? '<div class="small muted">归属当前工作项，随工作项一起保存。</div>' : `
      <details class="record-owner" ${v.taskId ? 'open' : ''}>
        <summary>归属工作项（选填）</summary>
        <label class="field"><span>归属随工作项移动；普通关联请使用下方「关联记录」。</span>
          <select id="rk-task" aria-label="归属工作项"></select>
        </label>
      </details>`}`;
}
function agendaDetails(v, deferred) {
  return `
    <div class="row2 agenda-status-row">
      ${recordStatus('ag-type','事项类型',AGENDA_TYPE,v.type)}
      ${recordStatus('ag-status','状态',AGENDA_STATUS,v.status)}
    </div>
    <div class="row2">
      ${recordDate('ag-due','计划完成日期',v.dueDate)}
      ${mdField('ag-owner','经办 / 联系人',v.owner,{kind:'contact'})}
    </div>
    ${mdField('ag-detail','事项描述',v.detail,{placeholder:'背景、诉求、需要谁参与', ai:'detail'})}
    <div id="ag-reopen-note" class="record-note" hidden>改回待处理将清空完成日期和处理结论，已补录的工作项会保留。</div>
    <div id="ag-done-wrap" class="record-outcome">
      ${recordDate('ag-date','完成日期',v.doneDate,true)}
      ${mdField('ag-conclusion','处理结论',v.conclusion,{required:true, placeholder:'明确了什么、谁来跟进', ai:'conclusion'})}
      ${deferred || v.completionTaskId ? '' : `<div class="controls">
        ${v.completionTaskPending
          ? '<button type="button" class="btn tiny" id="ag-create-task">补录已完成工作项</button>'
          : '<button type="button" class="btn tiny" id="ag-resolve-add">保存并补录工作项</button>'}
      </div>`}
    </div>`;
}

function draftDependencyConfirmation(labels) {
  return new Promise(resolve => {
    const dialog = $('#dep-dialog');
    dialog.innerHTML = `<h2 id="dep-dialog-title">以下前置依赖尚未完成</h2>
      <ul>${labels.map(label=>`<li>${esc(label)}</li>`).join('')}</ul>
      <div class="controls">
        <button type="button" class="btn" data-dep-back>返回编辑</button>
        <button type="button" class="btn primary" data-dep-confirm>仍然完成</button>
      </div>`;
    const back = $('[data-dep-back]',dialog);
    back.onclick = () => { dialog.close(); resolve(false); };
    $('[data-dep-confirm]',dialog).onclick = () => { dialog.close(); resolve(true); };
    dialog.oncancel = e => { e.preventDefault(); back.click(); };
    dialog.showModal();
    back.focus();
  });
}

function progressPanel(kind, prefix) {
  const label = RECORDS[kind].label;
  return `<section class="dr-sect" data-task-rel>
      <div class="tl-head"><h3>进展 <b data-progress-count></b></h3>
        <button type="button" class="btn tiny" data-rel-add="progress" aria-expanded="false">＋ 记进展</button>
      </div>
      <div class="progress-undo" data-progress-recovery hidden>
        <span role="status"></span>
        <button type="button" class="btn tiny" data-progress-undo>撤回移除</button>
      </div>
      <form class="progress-form" data-rel-form hidden>
        <p class="small muted">保存${label}时会一并保存进展，无需先暂存。</p>
        <label class="field"><span>进展日期 <b class="req">*</b></span><input type="date" name="date" required value="${todayIso()}"></label>
        ${mdField(prefix+'-progress-body','进展内容','',{rows:3,required:true,placeholder:'记录最新进展、反馈或决定', ai:'progress'})}
        ${kind==='task'?'<label class="progress-start"><input type="checkbox" name="startNow"> 同时开始工作</label>':''}
        <div class="controls">
          <button type="submit" class="btn tiny primary">暂存本条</button>
          ${kind==='task'?'<button type="button" class="btn tiny" data-collect-ai>暂存并提取建议</button>':''}
          <button type="button" class="btn tiny" data-progress-another>再记一条</button>
          <button type="button" class="btn tiny ghost" data-rel-form-cancel>放弃本条</button>
        </div>
      </form>
      <div data-rel-progress></div>
    </section>`;
}
// 进展随所属记录一起保存。关系选择或编辑进展时不触碰已确认的 DB 快照。
function bindRecordProgress(inner, level, kind, key, v, draft, read, changed) {
  const form = $('[data-rel-form]',inner);
  const list = $('[data-rel-progress]',inner);
  const button = $('[data-rel-add=progress]',inner);
  const body = $('textarea',form);
  body.name = 'body';
  body.required = true;
  const rows = [...(v.progress||[])].reverse().sort((a,b)=>String(b.date).localeCompare(String(a.date)) || (b.createdSeq||0)-(a.createdSeq||0));
  const previewSize = 3, pageSize = 20;
  let page = -1;
  const recovery = $('[data-progress-recovery]',inner);
  const undo = $('[data-progress-undo]',recovery);
  const discarded = [];
  const fields = form.elements;
  const show = on => {
    form.hidden = !on;
    button.setAttribute('aria-expanded',String(on));
    if (on) body.focus();
  };
  const clear = () => {
    form.reset();
    body.value = '';
    body.dispatchEvent(new Event('input',{bubbles:true}));
    fields.date.value = todayIso();
    show(false);
  };
  async function collect(keep = false) {
    if (!form.reportValidity()) return false;
    if (!body.value.trim()) { toast('请填写进展内容',true); body.focus(); return false; }
    let relations = [];
    if (typeof BoardRecordCheck !== 'undefined') {
      const answer = await BoardRecordCheck.open({
        kind: 'progress',
        record: {date:fields.date.value, body:body.value.trim()},
        owner: {kind, id: v.id ?? null},
        previous: draft.progress.map(x => x.body),
        adapters: {
          apply(name, value) {
            if (name === 'date') {
              fields.date.value = value;
              fields.date.dispatchEvent(new Event('input',{bubbles:true}));
            }
          },
        },
      });
      if (answer.action !== 'confirm') return false;
      relations = answer.relations || [];
    }
    const p = {tmp:++draft.seq, date:fields.date.value, body:body.value.trim(), links:relations.map(r => ({key:r.key}))};
    draft.progress.push(p);
    if (fields.startNow?.checked && read().status === 'todo') $('[data-seg=tk-status] [data-val=doing]',inner)?.click();
    clear();
    changed();
    if (keep) show(true);
    return true;
  }
  button.onclick = () => show(true);
  // 仅保留在本编辑器中；撤回不会触发保存，也不能覆盖后来填写的正文。
  function showRecovery() {
    const last = discarded.at(-1);
    recovery.hidden = !last;
    $('span',recovery).textContent = last
      ? `已移除 ${last.date || '未定日期'} 的进展${last.pending?.length ? '及其待建关联' : ''}。保存或关闭前可撤回。` : '';
  }
  $('[data-rel-form-cancel]',form).onclick = () => {
    if (body.value.trim()) discarded.push({date:fields.date.value, body:body.value, start:fields.startNow?.checked});
    clear();changed();showRecovery();
    (recovery.hidden ? button : undo).focus();
  };
  undo.onclick = () => {
    const last = discarded.at(-1);
    if (!last) return;
    if (!last.row && (body.value.trim() || (!form.hidden && (fields.date.value!==todayIso() || fields.startNow?.checked)))) {
      toast('请先暂存正在填写的进展，再撤回移除。',true);
      body.focus();
      return;
    }
    discarded.pop();
    if (last.row) {
      draft.progress.splice(last.index,0,last.row);
      for (const {record,index} of last.pending) draft.pendingRecords.splice(index,0,record);
    } else {
      fields.date.value=last.date;
      if (fields.startNow) fields.startNow.checked=last.start;
      body.value=last.body;
      body.dispatchEvent(new Event('input',{bubbles:true}));
      show(true);
    }
    showRecovery();
    changed();
    if (last.row) $(`[data-rel-draft="${last.row.tmp}"]`,list)?.focus();
  };
  form.onsubmit = event => {event.preventDefault();collect();};
  if(kind==='task') $('[data-collect-ai]',form).onclick=async()=>{
    if(await collect()) $('[data-rel-draft] [data-extract]',list)?.click();
  };
  $('[data-progress-another]',form).onclick = () => {collect(true);};
  const pending = tmp => draft.pendingRecords.find(x=>x.tmp===tmp);
  function openProgressTask(add) {
    const sid = read().stageId;
    recordChild(level,n=>openPicker({
      level:n, title:'关联工作项到这条进展', sub:read().title || '新'+RECORDS[kind].label,
      type:'task', items:taskPickerItems(kind==='task'?v.id:null), excludeKey:key, defaultStageId:sid, create:true,
      filters:[
        {key:'moduleId',label:'模块',options:moduleOptionList()},
        {key:'stageId',label:'阶段',options:stageOptionList()},
        {key:'status',label:'状态',options:Object.entries(TASK_TEXT)}
      ],
      onSave:(keys,info)=>{
        keys.forEach(k=>add({taskId:Number(k.split(':')[1])}));
        for (const item of info.pendingItems || []) {
          const tmp = ++draft.seq;
          draft.pendingRecords.push({tmp,type:'task',title:item.title,payload:{
            title:item.title,detail:item.title,stageId:item.stageId || sid,owner:'',status:'todo',needInfo:1,
            dueDate:null,actualDate:null,result:'',createdAt:todayIso()
          }});
          add({pendingId:tmp});
        }
        changed();
      },
      onCreate:(type,{title,pickerLevel})=>{
        closeLevel(pickerLevel);
        recordChild(level,next=>openTaskDrawer(sid,null,{level:next, prefill:{title}, deferSave:payload=>{
          const tmp = ++draft.seq;
          draft.pendingRecords.push({tmp,type,title:payload.title,payload});
          add({pendingId:tmp});
          changed();
        }}));
      }
    }));
  }
  function render() {
    const total = rows.length + draft.progress.length;
    $('[data-progress-count]',inner).textContent = total;
    list.replaceChildren();
    if (!total) { list.innerHTML = '<p class="empty-mini">还没有进展。</p>'; return; }
    const addRow = (p,isDraft)=>{
      const el = document.createElement('article');
      el.tabIndex = -1;
      el.className = 'progress-entry' + (isDraft ? ' rel-draft' : '');
      if (isDraft) el.dataset.relDraft = p.tmp;
      else el.dataset.progressId = el.dataset.relEntry = p.id;
      el.innerHTML = `<time>${esc(fmtFull(p.date))}${isDraft ? ' · 待保存' : ''}</time>
        <div class="md-content">${mdBlock(p.body)}</div><div class="rel-links"></div>
        <div class="progress-generate controls">
          ${kind==='task'?'<button class="btn tiny ghost" type="button" data-extract>提取建议</button>':''}
          <button class="btn tiny ghost" type="button" data-ref-task>关联工作项</button>
          ${isDraft ? `<button class="btn tiny ghost" type="button" data-draft-remove="${p.tmp}">移除本条</button>` : `
            <select aria-label="从此进展新建">
              <option value="">从此进展新建…</option>
              <option value="task">工作项</option><option value="risk">风险项</option>
              <option value="report">待汇报事项</option><option value="communicate">沟通事项</option><option value="decide">决策事项</option>
            </select>`}
        </div>`;
      list.append(el);
      if (!isDraft && !draft.progLinks.has(p.id)) draft.progLinks.set(p.id,{adds:[],removes:new Set()});
      const links = isDraft ? p.links : draft.progLinks.get(p.id).adds;
      const refs = isDraft ? [] : edgesFor(key).filter(e=>e.type==='progress' && e.from===key && e.progressId===p.id && !draft.progLinks.get(p.id).removes.has(e.recordLink));
      const chip = (label,open,remove)=>{
        const tag = document.createElement('span');
        tag.className = 'rel-chip';
        tag.innerHTML = `<button type="button" class="rel-chip-jump">${esc(label)}</button><button type="button" class="rel-chip-x" aria-label="移除关联 ${esc(label)}">×</button>`;
        $('.rel-chip-jump',tag).onclick = open;
        $('.rel-chip-x',tag).onclick = () => {remove();changed();};
        $('.rel-links',el).append(tag);
      };
      refs.forEach(e=>chip(mdText(recordTitle(e.to)),()=>recordChild(level,n=>openBoardRecord(e.to,n)),
        ()=>draft.progLinks.get(p.id).removes.add(e.recordLink)));
      const staged = isDraft ? [] : (draft.progressSourceLinks || []).filter(l=>l.sourceProgress.progressId===p.id);
      [...links,...staged].forEach(l=>{
        const pr = pending(l.pendingId ?? l.tmp);
        const target = pr ? null : l.key || recordKey('task',l.taskId);
        if (!pr && !recordByKey(target)) return;
        chip(pr ? '待新建 · '+pendingTitleOf(pr) : (l.append?'待追加 · ':'')+mdText(recordTitle(target)),
          ()=> pr ? openPendingRecordEdit(level,pr,changed) : recordChild(level,n=>openBoardRecord(target,n)),
          ()=> {
            if (staged.includes(l)) draft.progressSourceLinks.splice(draft.progressSourceLinks.indexOf(l),1);
            else links.splice(links.indexOf(l),1);
            if (pr) draft.pendingRecords = draft.pendingRecords.filter(x=>x!==pr);
          });
      });
      if(kind==='task')$('[data-extract]',el).onclick=()=>BoardAnalysis.open({
        mode:'progress',root:v.id?key:'',text:p.body,day:p.date||''
      },choice=>{
        if(!list.isConnected)throw Error('工作项已关闭，请重新打开。');
        if(choice.action==='append'){
          const target=recordByKey(choice.target);
          if(!target || choice.target===key || !p.date || !choice.body.trim())throw Error('请核对另一条目标记录、日期和进展内容');
          if(links.some(l=>l.key===choice.target&&l.append===choice.body)||(target.progress||[]).some(item=>item.body.trim()===choice.body.trim()))throw Error('相同进展已存在');
          links.push({key:choice.target,append:choice.body,date:p.date});
          changed();
          return true;
        }
        return new Promise(resolve=>{
          let added=false;
          openPendingFromProgress(level,isDraft?null:key,p,choice.kind,draft,()=>{
            added=true;
            changed();
          },choice);
          const child=NAV_PATH[level+1];
          if(child)child.onDiscard=()=>resolve(added);
          else resolve(false);
        });
      });
      $('[data-ref-task]',el).onclick = ()=>openProgressTask(l=>{
        if (l.taskId && (refs.some(e=>e.to===recordKey('task',l.taskId)) || links.some(other=>other.taskId===l.taskId))) return;
        links.push(l);
      });
      if (isDraft) {
        $('[data-draft-remove]',el).onclick = ()=>{
          const index = draft.progress.indexOf(p);
          const pending = [];
          draft.pendingRecords = draft.pendingRecords.filter((record,at)=>{
            if (!links.some(link=>link.pendingId===record.tmp)) return true;
            pending.push({record,index:at});
            return false;
          });
          discarded.push({date:p.date,row:p,index,pending});
          draft.progress.splice(index,1);
          changed();
          showRecovery();
          undo.focus();
        };
      } else {
        $('select',el).onchange = e=>{
          const type = e.target.value;
          e.target.value = '';
          if (type) openPendingFromProgress(level,key,p,type,draft,changed);
        };
      }
    };
    [...draft.progress].reverse().forEach(p=>addRow(p,true));
    rows.slice(0,previewSize).forEach(p=>addRow(p,false));
    if (rows.length<=previewSize) return;
    const older = rows.length-previewSize;
    const nav = document.createElement('div');
    nav.className='controls progress-history';
    const start=previewSize + page*pageSize;
    const end=Math.min(start+pageSize,rows.length);
    nav.innerHTML=`<button type="button" class="btn tiny ghost" data-tk-prog-toggle aria-expanded="${page>=0}">
      ${page>=0 ? '收起更早进展' : '展开更早的 '+older+' 条进展'}</button>
      ${page>=0 && older>pageSize ? `
        <button type="button" class="btn tiny" data-progress-prev ${page?'':'disabled'}>上一页</button>
        <span class="small muted" aria-live="polite">${start+1}–${end} / ${rows.length}</span>
        <button type="button" class="btn tiny" data-progress-next ${end<rows.length?'':'disabled'}>下一页</button>` : ''}`;
    const changePage = (next,selector) => {
      page=next;
      render();
      ($(selector+':not(:disabled)',list) || $('[data-tk-prog-toggle]',list)).focus();
    };
    $('[data-tk-prog-toggle]',nav).onclick=()=>changePage(page<0?0:-1,'[data-tk-prog-toggle]');
    $('[data-progress-prev]',nav)?.addEventListener('click',()=>changePage(page-1,'[data-progress-prev]'));
    $('[data-progress-next]',nav)?.addEventListener('click',()=>changePage(page+1,'[data-progress-next]'));
    list.append(nav);
    if (page>=0) rows.slice(start,end).forEach(p=>addRow(p,false));
  }
  list.addEventListener('reveal-progress', event=>{
    const index=rows.findIndex(p=>String(p.id)===String(event.detail));
    if (index<previewSize) return;
    const target=Math.floor((index-previewSize)/pageSize);
    if (target!==page) { page=target; render(); }
  });
  function prefill(p) {
    fields.date.value = p.date || todayIso();
    body.value = p.body || '';
    body.dispatchEvent(new Event('input',{bubbles:true}));
    show(true);
  }
  return {render, dirty:()=>!!body.value.trim(), collect:()=>!body.value.trim() || collect(), prefill};
}

function bindRecordMenus() {
  const workspace = $('#workspace');
  const opened = () => $('.record-editor .more-menu[open]',workspace);
  const outside = event => {
    const menu = opened();
    if (menu && !menu.contains(event.target)) menu.open = false;
  };
  document.addEventListener('pointerdown',outside);
  document.addEventListener('focusin',outside);
  workspace.addEventListener('keydown',event => {
    if (event.defaultPrevented || event.key !== 'Escape' || event.isComposing || event.keyCode === 229 || $('dialog[open]')) return;
    const menu = opened();
    if (!menu) return;
    event.preventDefault();
    menu.open = false;
    $('summary',menu).focus({preventScroll:true});
  });
}

function openRecordForm(kind,id,level,preset={}) {
  level = resolveOpenLevel(level == null ? 1 : level);
  const inner = $(LEVELS[level].inner);
  const task = kind==='task', risk = kind==='risk', agenda = kind==='agenda';
  const {list} = RECORDS[kind];
  const label = task ? '工作项' : risk ? '风险项' : '事项';
  const prefix = task ? 'tk' : risk ? 'rk' : 'ag';
  const q = sel => $(sel,inner);
  const field = name=>q('#'+prefix+'-'+name);
  const defer = preset.deferSave || preset.deferSaveOwner;
  const linkActions = !!(preset.deferSave && preset.linkDisabled);
  const linkTypes = ['depends', 'next', 'related'];
  const from = preset.sourceAgenda;
  const stage = getStage(getTask(preset.taskId)?.stageId || preset.stageId || from?.stageId);
  const defaults = {title:'', status:task?'todo':'open', stageId:stage?.id, moduleId:stage?.moduleId || preset.moduleId || from?.moduleId,
    type:preset.type || 'report', detail:preset.detail, desc:preset.desc, sourceProgress:preset.sourceProgress, taskId:preset.taskId};
  if (from) Object.assign(defaults,{title:from.title, detail:from.detail || from.title, dueDate:from.doneDate, actualDate:from.doneDate,
    owner:from.owner,status:'done',result:from.conclusion});
  const initial = id ? byId(list,id) : {...defaults,...preset.prefill};
  if (!initial) return;
  let v = initial;
  let key = recordKey(kind,id || 'new'), draft, progress, baseline, ownersOpen, progressPrefilled = false;
  // 每个编辑器、每个 AI 字段独立保存：上次输入、上次输出、优化前内容。
  const aiState = new Map();
  const read = () => {
    const value = name=>field(name)?.value || '';
    const data = {moduleId:Number(value('module'))||null, stageId:Number(value('stage'))||null,
      title:value('title').trim(),status:value('status'),owner:value('owner')};
    if (task) Object.assign(data,{detail:value('detail'),planStart:value('plan-start')||null,
      dueDate:value('due')||null, actualDate:value('actual')||null,result:value('result')});
    else if (risk) Object.assign(data,{desc:value('desc'),action:value('action'),due:value('due')||null,
      note:value('note'),resolvedAt:value('resolved')||null,taskId:preset.deferSaveOwner?v.taskId||null:Number(value('task'))||null});
    else Object.assign(data,{type:value('type'),detail:value('detail'),dueDate:value('due')||null,
      doneDate:value('date')||null,conclusion:value('conclusion')});
    return data;
  };
  const current = ()=>({...v,...read()});
  function dirty() {
    return !!(progress?.dirty() || relDraftIsDirty(draft) || JSON.stringify(read())!==baseline);
  }
  const summary = ()=>[relDraftSummary(draft),progress?.dirty()?'进展填写中':''].filter(Boolean).join('、') || '字段修改';
  function footer() {
    if (linkActions) return;
    const f = q('.dr-footer');
    const edited = dirty();
    const supplement = agenda && q('#ag-create-task');
    if (supplement) supplement.textContent = edited ? '保存并补录工作项' : '补录已完成工作项';
    f.hidden = !!id && !edited && !q('[data-rel-form]:not([hidden])');
    q('[data-ws-dirty-text]').textContent = edited ? '未保存 · '+summary() : defer ? '随主记录一起保存' : '';
  }
  const paintRelations = ()=>{
    if (defer) return;
    const section = q('[data-record-extras]');
    paintRecordRelations(section,key,level,draft,changed,current);
  };
  function changed() {
    paintRelations();
    progress?.render();
    if (task && !defer) paintOwners();
    footer();
  }
  function ownerForm(or) {
    const f = read();
    if (!f.stageId) { toast('请先选择工作项的模块和阶段',true); field('module').focus(); return; }
    recordChild(level,n=>openRiskDrawer(null,n,{
      prefill:{...or?.payload,stageId:f.stageId,moduleId:f.moduleId,taskId:id||null},
      deferSaveOwner:payload=>{
        if (or) or.payload=payload;
        else {
          const tmp=++draft.seq;
          draft.ownerRisks.push({tmp,pendingId:tmp,payload});
          ownersOpen=q('[data-owner-block]').open=true;
        }
        changed();
      }
    }));
  }
  function paintOwners() {
    const risks = id ? taskRisks(id) : [];
    const section = q('[data-owner-block]');
    q('#tk-risk-n').textContent = risks.length+draft.ownerRisks.length;
    if (!section.ontoggle) {
      section.open = ownersOpen ?? !!(risks.length+draft.ownerRisks.length);
      section.ontoggle = () => { ownersOpen=section.open; };
    }
    const host=q('#tk-risk-list');
    host.innerHTML = risks.map(riskRowHtml).join('') + draft.ownerRisks.map(x=>`
      <div class="fl-item"><span class="mini-title">${mdInline(x.payload.title)} · 待新建</span>
      <button type="button" class="btn tiny" data-owner-edit="${x.tmp}">编辑</button>
      <button type="button" class="btn tiny" data-owner-remove="${x.tmp}">移除</button></div>`).join('');
    host.onclick=e=>{
      const row=e.target.closest('[data-risk]');
      if (row) recordChild(level,n=>openBoardRecord(recordKey('risk',+row.dataset.risk),n));
      const edit=e.target.closest('[data-owner-edit]');
      if (edit) ownerForm(draft.ownerRisks.find(x=>x.tmp===+edit.dataset.ownerEdit));
      const remove=e.target.closest('[data-owner-remove]');
      if (remove) {draft.ownerRisks=draft.ownerRisks.filter(x=>x.tmp!==+remove.dataset.ownerRemove);changed();}
    };
  }
  function updateOutcome(interactive=false) {
    const f=read();
    const complete = risk ? f.status!=='open' : f.status==='done';
    const date=field(task?'actual':risk?'resolved':'date');
    field(risk?'resolved-wrap':'done-wrap').hidden = !complete;
    if (interactive && complete && !date.value) date.value=todayIso();
    if (risk) q('#rk-date-label').textContent=f.status==='ignored'?'判定日期':'解决日期';
    if (agenda) q('#ag-reopen-note').hidden=complete || v.status!=='done';
    if (task) {
      const checkbox=q('.progress-start');
      if (checkbox) checkbox.hidden=f.status!=='todo';
      q('[data-task-alerts]').innerHTML=taskAlertHtml({...v,...f});
      q('[data-task-schedule]').textContent=taskScheduleText(f);
      const warning=q('[data-move-risks]');
      const count=id?taskRisks(id).length:0;
      warning.hidden = !count || f.stageId===v.stageId;
      if (!warning.hidden) warning.textContent=`保存后，${count} 个归属风险项将一起移到新阶段。普通关联记录的归类不变。`;
    }
  }
  function paint() {
    draft=createRecordRelDraft(key);
    progress=null;
    const optional=!!(v.needInfo || v.sourceProgress || preset.quickCreate);
    const title = (risk ? riskTitle(v) : v.title) || '新'+label;
    const created = listCreatedAt(v.createdAt);
    const required=task && (!id || !!v.stageId);
    const mode=defer?'加入草稿':(id?'保存':'创建')+label;
    inner.innerHTML=`
      <div class="dr-scroll record-editor" ${!id?`data-new-title="新${label}"`:''}>
        <div class="dr-head">
          <div class="record-identity"><h3>${id?'':'新增'}${label}${from?' · 已完成事项补录':''}</h3>
            <h2 id="ws-title" title="${esc(mdText(title))}">${mdInline(title)}</h2>
            ${task?'<div class="task-alerts" data-task-alerts></div>':''}
          </div>
          <div class="head-actions">
            ${id?`<details class="more-menu"><summary class="btn tiny ghost">更多</summary><div class="more-pop">
              <button type="button" class="btn tiny danger" id="${prefix}-del" data-delete-record="${key}">删除${label}</button></div></details>`:''}
            <button type="button" class="dr-x" aria-label="关闭">×</button>
          </div>
        </div>
        <div class="ai-live" data-ai-live role="status" aria-live="polite"></div>
        ${defer?(linkActions
          ? '<p class="record-note">填完后，点击底部的关系类型确认。新记录会随主记录一起保存。</p>'
          : '<p class="record-note">加入草稿后返回选择页；保存主记录时才会一起创建。</p>'):''}
        ${v.sourceProgress ? sourceProgressHtml(v.sourceProgress) : ''}
        <section class="record-base">
          <small class="ai-disclosure">点击 AI 会发送本字段至 DeepSeek，按量计费。空标题使用${task?"描述和进展":risk?"风险描述和避险举措":"事项描述"}。</small>
          ${mdField(prefix+'-title', label+'标题', v.title,{kind:'title',required:true,placeholder:task?'要做什么？':risk?'一句话说明风险':'要汇报、沟通或决策什么？', ai:'title'})}
          ${!id && !defer ? `<div class="local-check"><button type="button" class="btn tiny" id="${prefix}-local-check">本地查重</button><div class="small muted" role="status" data-local-check-result></div></div>` : ''}
          ${categoryFields(prefix,v,required,!!preset.deferSaveOwner)}
          ${task?'<p class="record-note" data-move-risks hidden></p>':''}
          ${task?taskDetails(v,from,optional):risk?riskDetails(v,preset.deferSaveOwner):agendaDetails(v,defer)}
        </section>
        ${defer?'':`
        ${progressPanel(kind,prefix)}
        <section class="dr-sect" data-record-extras>
          <div class="tl-head"><h3>关联记录 <b data-rel-count>0</b></h3>
            <button class="btn tiny" type="button" data-add-related ${agenda?'id="ag-link-task"':''}>＋ 关联记录</button>
          </div>
          <div data-record-relations></div>
          ${task && id?'<button type="button" id="tk-flow" class="btn tiny ghost">查看工作顺序</button>':''}
        </section>
        ${task?`<details class="record-owner" data-owner-block>
          <summary>归属风险项 · <b id="tk-risk-n">0</b></summary>
          <div id="tk-risk-list"></div>
          <button class="btn tiny" type="button" id="tk-risk-add" data-add-owner-risk>新增归属风险项</button>
        </details>`:''}`}
        ${id && !defer ? `<div class="small muted" data-record-created>${created
          ? `创建于 <time datetime="${esc(created)}">${esc(fmtFull(created))}</time>`
          : '创建日期未知'}</div>` : ''}
      </div>
      <footer class="dr-footer controls${linkActions ? ' link-confirm' : ''}">
        ${linkActions ? `<span class="small muted" data-link-form-hint>${preset.linkSelectedCount
          ? `含新建共 ${preset.linkSelectedCount+1} 条，原列表外 ${preset.linkOutsideCount || 0} 条，统一关联。`
          : '新建 1 条。'}${RELATION_DIRECTION}${Object.values(preset.linkDisabled).some(Boolean) ? '已重复的类型不可选。' : ''}</span>` :
          '<span class="small muted" data-ws-dirty-text style="margin-right:auto"></span>'}
        <button class="btn ghost" type="button" data-form-back>${defer?'返回':'关闭'}</button>
        ${linkActions ? '<div class="link-actions" role="group" aria-label="确认关联方式">' + linkTypes.map(type => {
          const reason = preset.linkDisabled[type];
          return `<button type="button" class="btn" data-rel-save="${type}"${reason ? ` disabled title="${esc(reason)}"` : ''}>${RELATION_TEXT[type]}</button>`;
        }).join('') + '</div>' : `<button type="button" class="btn primary" id="${prefix}-save" data-ws-save>${mode}</button>`}
      </footer>`;
    setDw(level,DW[kind]);
    setEntryMeta(level,{kind,key,title:mdText(title),isNew:!id,width:DW[kind]});
    showLevel(level);
    mountSeg(inner);
    mountMarkdown(inner);
    bind();
    baseline=JSON.stringify(read());
    NAV_PATH[level].draftApi={isDirty:dirty, summary, discard:()=>{},
      requireChoice:linkActions, save:linkActions ? undefined : opts=>save(opts?.close!==false)};
    OPEN_REFRESH[level]=()=>{
      if (!dirty() && id && byId(list,id) && byId(list,id)!==v) {
        v=byId(list,id);
        const offset=q('.record-editor').scrollTop;
        paint();
        q('.record-editor').scrollTop=offset;
        return;
      }
      changed();
    };
    changed();
  }
  function bindAi() {
    const live = q('[data-ai-live]');
    const status = text => { if (live && live.isConnected) live.textContent = text; };
    const domName = key => key === 'progress' ? 'progress-body' : key;
    const relatedKeys = task ? ['detail','progress'] : risk ? ['desc','action'] : ['detail'];
    for (const btn of $$('[data-ai-field]',inner)) {
      const key=btn.dataset.aiField;
      const ta=field(domName(key));
      const restore=$('[data-ai-restore]',btn.closest('.md-field'));
      BoardAnalysis.bindRestore(restore,ta,aiState,()=>{
        status('已恢复原文');
        toast('已恢复原文');
      });
      btn.onclick=()=>{
        const text=ta.value,context={};
        if(!text.trim()){
          if(key!=='title'){
            toast('请先填写'+btn.dataset.aiLabel,true);
            ta.focus();
            return;
          }
          for(const k of relatedKeys){
            const value=field(domName(k))?.value.trim();
            if(value)context[k]=value;
          }
          if(!Object.keys(context).length){
            toast('请先填写标题、描述或相关内容',true);
            field(domName(relatedKeys[0]))?.focus();
            return;
          }
        }
        const current=()=>ta.isConnected&&field(domName(key))===ta&&ta.value===text&&
          (!Object.keys(context).length||relatedKeys.every(k=>(field(domName(k))?.value.trim()||'')===(context[k]||'')));
        BoardAnalysis.open({mode:'review',kind,field:key,text:text.trim()?text:'',context},value=>{
          if(!current())throw Error('原文或参考内容已变化，未覆盖你的编辑，请重新分析。');
          aiState.set(key,{original:text,output:value});
          ta.value=value;
          ta.dispatchEvent(new Event('input',{bubbles:true}));
          status('已更新'+btn.dataset.aiLabel);
          toast('已回填'+btn.dataset.aiLabel+'，保存记录后生效');
        });
      };
    }
  }
  function bind() {
    const module=field('module'), stageSelect=field('stage');
    bindContact(field('owner'));
    const ownerTask=field('task');
    const syncOwner=chosen=>{
      if (!ownerTask) return;
      const sid=+stageSelect.value;
      ownerTask.disabled=!sid;
      ownerTask.innerHTML=`<option value="">${sid?'无归属工作项':'请先选择阶段'}</option>` +
        stageTasks(sid).map(t=>`<option value="${t.id}" ${chosen===t.id?'selected':''}>${esc(mdText(t.title))}</option>`).join('');
    };
    const syncCategoryTitles=()=>{
      for (const select of [module,stageSelect]) select.title=select.selectedOptions[0]?.textContent || '';
    };
    syncCategoryTitles();
    syncOwner(v.taskId);
    module.onchange=()=>{
      stageSelect.innerHTML=recordStageOptions(+module.value,null,task);
      stageSelect.disabled=!module.value;
      syncCategoryTitles();
      syncOwner();
      updateOutcome();
    };
    stageSelect.onchange=()=>{syncCategoryTitles();syncOwner();updateOutcome();};
    if (task && !defer) {
      q('#tk-risk-add').onclick=()=>ownerForm(null);
      if (id) q('#tk-flow').onclick=()=>recordChild(level,n=>openFlowDrawer(n,id,{
        edges:draft.edges,pendingRecords:draft.pendingRecords,onEditPending:tmp=>{
          doBack();
          const pr=draft.pendingRecords.find(x=>x.tmp===tmp);
          if (pr) openPendingRecordEdit(level,pr,changed);
        }
      }));
      if (from) field('actual').oninput=e=>{field('due').value=e.target.value;};
    }
    if (!defer) {
      q('[data-add-related]').onclick=()=>openDraftRelationPicker(level,key,current(),draft,changed);
      progress=bindRecordProgress(inner,level,kind,key,v,draft,read,changed);
      if (preset.progressPrefill && !progressPrefilled) {
        progressPrefilled = true;
        progress.prefill(preset.progressPrefill);
      }
    }
    if (q('[data-progress-source]')) q('[data-progress-source]').onclick=()=>recordChild(level,n=>openBoardRecord(v.sourceProgress.record,n,v.sourceProgress.progressId));
    field('title').oninput=e=>{q('.dr-head h2').innerHTML=mdInline(e.target.value)||'新'+label;};
    field('status').onchange=()=>updateOutcome(true);
    updateOutcome();
    if (task) for(const name of ['plan-start','due','owner']) field(name).oninput=()=>updateOutcome();
    q('.record-editor').oninput=q('.record-editor').onchange=()=>{
      const lc=q('[data-local-check-result]');
      if(lc && lc.textContent && !lc.textContent.startsWith('正在'))lc.textContent='';
      footer();
      if (q('[data-record-error]')) reconcileErrors(inspectFields().errors,false);
    };
    q('[data-form-back]').onclick=requestBack;
    if (linkActions) $$('[data-rel-save]',inner).forEach(btn=>btn.onclick=()=>save(true,false,btn.dataset.relSave));
    else field('save').onclick=()=>save(true);
    if (field('del')) field('del').onclick=()=>{
      const menu=q('.more-menu');
      menu.open=false;
      $('summary',menu).focus({preventScroll:true});
      confirmDeletion({kind,id});
    };
    if (q('#ag-resolve-add')) q('#ag-resolve-add').onclick=()=>save(true,true);
    if (q('#ag-create-task')) q('#ag-create-task').onclick=()=>dirty()?save(true,true):completeTask(v);
    const localCheck=q('#'+prefix+'-local-check');
    if (localCheck) localCheck.onclick=async()=>{
      const box=q('[data-local-check-result]');
      const f=read();
      const query=[f.title,f.detail||f.desc||'',f.action||''].map(x=>String(x||'').trim()).filter(Boolean).join(' ').trim();
      if(!query){box.textContent='请先填写标题或描述';toast('请先填写标题或描述',true);field('title').focus();return;}
      if(query.length>500){box.textContent='查重内容请控制在 500 字内';return;}
      box.textContent='正在本机查重…';
      try{
        const res=await repository.request('/knowledge/check?q='+encodeURIComponent(query));
        if(res.state!=='complete'){
          box.textContent=res.warning||'本地索引不可用，暂时无法查重';
          return;
        }
        if(!res.hits||!res.hits.length){
          box.textContent='本地未发现可能相关的旧记录（仅本地只读检索，不代表最终判断）';
          return;
        }
        box.innerHTML=`<strong>本地只读查重 · 可能相关旧记录 ${res.hits.length} 条（不阻断保存）</strong>`+
          res.hits.map(h=>`<div class="local-hit"><span>${esc(h.object_key||'')}</span> ${esc(h.title||'')}${h.date?' · '+esc(h.date):''}<div class="small muted">${esc((h.text||'').slice(0,160))}</div></div>`).join('');
      }catch(err){box.textContent=err.message||'本地查重暂不可用';}
    };
    bindAi();
  }
  function completeTask(item) {
    openTaskDrawer(item.stageId || null,null,{level:NAV_PATH.length,sourceAgenda:item});
  }
  function inspectFields() {
    const f=read();
    const errors=[];
    if (!f.title) errors.push(['title','请填写'+label+'标题']);
    if (f.owner.trim() && f.owner!==v.owner && !field('owner').validContact(f.owner))
      errors.push(['owner','请从下拉名单选择联系人']);
    if (task) {
      if ((!id || v.stageId || f.moduleId) && !getStage(f.stageId)) errors.push([f.moduleId?'stage':'module','请选择工作项所属模块和阶段']);
      if (!f.detail.trim() && (!id || v.detail)) errors.push(['detail','请填写工作项描述']);
      const later=!!(v.sourceProgress||v.needInfo||preset.quickCreate);
      if (!later && !f.dueDate && (!id || v.dueDate)) errors.push(['due','请填写计划完成日期']);
      if (!later && !f.owner.trim() && (!id || v.owner)) errors.push(['owner','请填写经办 / 联系人']);
      if (f.planStart && f.dueDate && f.planStart>f.dueDate) errors.push(['plan-start','计划开始日期不能晚于计划完成日期']);
      if (f.status==='done') {
        if (!f.actualDate) errors.push(['actual','请填写实际完成日期']);
        if (!f.result.trim()) errors.push(['result','请填写完成结果']);
      } else f.actualDate=null;
      if (later && (!f.dueDate || !f.owner.trim())) f.needInfo=1;
      if (!id || !Object.hasOwn(v,'moduleId')) delete f.moduleId;
    } else if (risk) {
      if (!f.desc.trim()) errors.push(['desc','请填写风险描述']);
      f.resolvedAt=f.status==='open'?null:(f.resolvedAt||todayIso());
    } else if (agenda) {
      if (f.status==='done') {
        if (!f.doneDate) errors.push(['date','请填写完成日期']);
        if (!f.conclusion.trim()) errors.push(['conclusion','请填写处理结论']);
      } else {f.doneDate=null; f.conclusion='';}
      f.completionTaskPending=f.status==='done' && !v.completionTaskId && (v.status!=='done' || !!v.completionTaskPending);
    }
    return {f,errors};
  }
  function reconcileErrors(errors,submitted) {
    const pending=new Map(errors);
    for (const el of $$('[data-record-error]',inner)) {
      const name=el.dataset.recordError;
      if (pending.has(name)) {
        if (el.textContent!==pending.get(name)) el.textContent=pending.get(name);
        pending.delete(name);
        continue;
      }
      const input=field(name);
      input.removeAttribute('aria-invalid');
      input.removeAttribute('aria-describedby');
      el.remove();
    }
    if (!submitted) return;
    for (const [name,message] of pending) {
      const input=field(name);
      const error=document.createElement('div');
      error.id=input.id+'-err';
      error.dataset.recordError=name;
      error.className='field-err';
      error.setAttribute('role','alert');
      error.textContent=message;
      input.setAttribute('aria-invalid','true');
      input.setAttribute('aria-describedby',error.id);
      input.closest('.field').append(error);
    }
  }
  function validated() {
    const {f,errors}=inspectFields();
    reconcileErrors(errors,true);
    if (errors.length) {
      const first=field(errors[0][0]);
      first.focus({preventScroll:true});
      ensureFocusedFieldVisible(first.rich?.input || first);
      return null;
    }
    if (!id) {
      f.createdAt=v.createdAt || todayIso();
      if (v.sourceProgress) f.sourceProgress=v.sourceProgress;
    }
    return f;
  }
  function applySuggestedField(name, value) {
    const domName = {planStart:'plan-start', dueDate:'due', moduleId:'module', stageId:'stage'}[name] || name;
    if (name === 'moduleId') {
      const select = field('module');
      select.value = String(value);
      select.dispatchEvent(new Event('change',{bubbles:true}));
      changed();
      return;
    }
    if (name === 'stageId') {
      const stage = getStage(Number(value));
      if (!stage) throw new Error('阶段不存在');
      const moduleSelect = field('module');
      if (moduleSelect && String(moduleSelect.value) !== String(stage.moduleId)) {
        moduleSelect.value = String(stage.moduleId);
        moduleSelect.dispatchEvent(new Event('change',{bubbles:true}));
      }
      const select = field('stage');
      select.value = String(value);
      select.dispatchEvent(new Event('change',{bubbles:true}));
      changed();
      return;
    }
    if (name === 'type' && agenda) {
      const hidden = field('type');
      const seg = hidden?.closest('.seg');
      const button = seg ? [...seg.querySelectorAll('.seg-btn')].find(b => b.dataset.val === String(value)) : null;
      if (button) { button.click(); return; }
    }
    const target = field(domName);
    if (!target) throw new Error('找不到可填写的字段');
    target.value = String(value);
    target.dispatchEvent(new Event('input',{bubbles:true}));
    target.dispatchEvent(new Event('change',{bubbles:true}));
    changed();
  }
  function displaySuggestedField(name, value) {
    if (name === 'moduleId') return mdText(getModule(Number(value))?.name || '');
    if (name === 'stageId') return stageName(getStage(Number(value)));
    if (name === 'type') return AGENDA_TYPE[value] || '';
    return value;
  }
  function buildCheckRecord(f) {
    if (task) return {
      title:f.title || '', detail:f.detail || '', owner:f.owner || '',
      planStart:f.planStart || '', dueDate:f.dueDate || '',
      stageId:f.stageId ?? null, moduleId:f.moduleId ?? getStage(f.stageId)?.moduleId ?? null,
      status:f.status || 'todo',
    };
    if (risk) return {
      title:f.title || '', desc:f.desc || '', action:f.action || '', owner:f.owner || '',
      due:f.due || '', stageId:f.stageId ?? null, moduleId:f.moduleId ?? null,
      status:f.status || 'open',
    };
    return {
      title:f.title || '', detail:f.detail || '', type:f.type || 'report',
      owner:f.owner || '', dueDate:f.dueDate || '', status:f.status || 'open',
    };
  }
  function applySuggestedRelations(relations) {
    if (!relations?.length) return;
    for (const rel of relations) {
      if (!rel?.key || rel.key === key || !recordByKey(rel.key)) continue;
      if (!['depends','next','related'].includes(rel.type)) continue;
      const from = rel.direction === 'old_to_new' ? rel.key : key;
      const to = rel.direction === 'old_to_new' ? key : rel.key;
      if (draft.edges.some(e => !e.removed && e.from === from && e.to === to && e.type === rel.type)) continue;
      draft.edges.push({ref:null, from, to, type:rel.type, removed:false, pendingId:null, notes:[]});
    }
    changed();
  }
  async function save(close=true,thenComplete=false,relation=null) {
    if (linkActions && (!linkTypes.includes(relation) || preset.linkDisabled[relation])) return null;
    let payload=validated();
    if (!payload || (progress && !(await progress.collect()))) return null;
    if (!id && typeof BoardRecordCheck !== 'undefined') {
      const linkedKeys = new Set();
      for (const e of draft.edges || []) {
        if (e.removed) continue;
        linkedKeys.add(e.from);
        linkedKeys.add(e.to);
      }
      if (preset.linkSourceKey) linkedKeys.add(preset.linkSourceKey);
      if (from) linkedKeys.add('agenda:' + from.id);
      if (risk && payload.taskId) linkedKeys.add('task:' + payload.taskId);
      if (payload.sourceProgress?.record) linkedKeys.add(payload.sourceProgress.record);
      const answer = await BoardRecordCheck.open({
        kind,
        record: buildCheckRecord(payload),
        linkedKeys: [...linkedKeys],
        adapters: {apply: applySuggestedField, display: displaySuggestedField},
      });
      if (answer.action !== 'confirm') return null;
      applySuggestedRelations(answer.relations);
      payload = validated();
      if (!payload) return null;
    }
    if (defer) {
      if (linkActions) return defer(payload,relation) ? -1 : null;
      NAV_PATH[level].draftApi=null;
      defer(payload);
      if (close) closeLevel(level);
      toast('已加入草稿，保存主记录后生效');
      return -1;
    }
    if (task) payload.status=read().status;
    const next=clone(DB);
    const uid=id || nextId(next[list],kind);
    const self=recordKey(kind,uid);
    if (task) {
      if (!id || v.stageId!==payload.stageId) {
        payload.orderNo=next.tasks.reduce((n,t)=>t.stageId===payload.stageId?Math.max(n,Number(t.orderNo)||0):n,-1)+1;
        if (id) for (const r of next.risks) {
          if (r.taskId===id) {r.stageId=payload.stageId;r.moduleId=getStage(payload.stageId)?.moduleId || null;}
        }
      }
      if (!id) payload.isRisk=0;
      if (from) {
        const original=recordByKey(recordKey('agenda',from.id),next);
        if (original?.status==='done') {
          original.taskIds=[...new Set([...(original.taskIds||[]),uid])];
          original.completionTaskPending=false;
          original.completionTaskId=uid;
        }
      }
    }
    if (!id) next[list].push({id:uid,...(agenda?{taskIds:[],riskIds:[]}:{}),...payload});
    else {
      const target=recordByKey(self,next);
      Object.assign(target,payload);
      if (agenda && payload.status==='open') delete target.completionTaskId;
      if (task && payload.owner && payload.dueDate) delete target.needInfo;
    }
    try {
      const keys=materializePendingRecords(next,draft,self);
      applyRecordRelDraft(next,self,draft,keys);
      if (payload.sourceProgress) linkSourceProgress(self,payload.sourceProgress,next);
    } catch (err) {toast(err.message,true);return null;}
    const acks=[];
    // 在临时 ID 已解析后检查全部新增、改为已完成的工作项，包含关联草稿。
    const checked=new Map();
    for (const edge of next.recordLinks || []) {
      if (edge.type!=='depends' || !edge.from.startsWith('task:')) continue;
      const source=recordByKey(edge.from,next), target=recordByKey(edge.to,next);
      if (!source || source.status!=='done' || getTask(source.id)?.status==='done' || !target || ['done','resolved','ignored'].includes(target.status)) continue;
      if (!checked.has(source.id)) checked.set(source.id,new Set());
      checked.get(source.id).add(RECORDS[edge.to.split(':')[0]].label+' · '+mdText(recordTitle(edge.to,target)));
    }
    if (checked.size) {
      if (!await draftDependencyConfirmation([...checked.values()].flatMap(s=>[...s]))) return null;
      for (const tid of checked.keys()) acks.push({type:'dependencies',id:tid});
    }
    const result=await commitCandidate(next,{entryLevel:level,acknowledgements:acks,onCommitted:()=>{
      id=uid; key=self; v=byId(list,id);
      draft=createRecordRelDraft(key);
      baseline=JSON.stringify(read());
    }});
    if (!result.ok) return null;
    if (close) {NAV_PATH[level].draftApi=null;closeLevel(level);}
    else paint();
    if (thenComplete && v.status==='done' && !v.completionTaskId) completeTask(v);
    if (preset.afterSave) preset.afterSave(id);
    toast('已保存到服务版');
    return id;
  }
  paint();
}

/* ============ 选择器（多选关联） ============ */
function moduleOptionList() {
  return sortedModules().map(m => [String(m.id), mdText(m.name)]);
}
function stageOptionList(mid) {
  if (mid != null) return sortedStages(mid).map(s => [String(s.id), mdText(stageName(s))]);
  return sortedModules().flatMap(m => sortedStages(m.id).map(s =>
    [String(s.id), mdText(m.name) + ' · ' + mdText(stageName(s))]));
}
function taskPickerItems(excludeId) {
  return DB.tasks.filter(t => t.id !== excludeId).map(t => {
    const s = getStage(t.stageId);
    return {
      id: t.id,
      text: t.title,
      meta: [taskPath(t), mdText(t.owner)].filter(Boolean).join(' · '),
      moduleId: s ? s.moduleId : '',
      stageId: t.stageId,
      status: t.status,
      tag: TASK_TEXT[t.status] || ''
    };
  });
}
function riskPickerItems() {
  return (DB.risks || []).map(r => ({
    id: r.id,
    text: r.title || r.desc || '未命名风险点',
    search: r.desc,
    meta: [riskPath(r), mdText(r.owner)].filter(Boolean).join(' · '),
    moduleId: r.moduleId || '',
    stageId: r.stageId || '',
    status: r.status,
    tag: RISK_STATUS[r.status] || ''
  }));
}
function agendaPickerItems() {
  return (DB.agenda || []).map(a => ({
    id: a.id,
    text: a.title || '未命名事项',
    search: a.detail,
    meta: [AGENDA_TYPE[a.type] || '', AGENDA_STATUS[a.status] || ''].filter(Boolean).join(' · '),
    type: a.type || '',
    status: a.status || '',
    tag: AGENDA_TYPE[a.type] || ''
  }));
}

function openPicker(o) {
  const n = resolveOpenLevel(o.level);
  const inner = o.dialog || $(LEVELS[n].inner);
  const tabs = o.tabs && o.tabs.length > 1 ? o.tabs : null;
  const singleType = o.type || (o.tabs && o.tabs[0]?.type) || 'task';
  const entry = o.dialog ? null : NAV_PATH[n];
  if (entry && entry.pickerState && entry.pickerState.forTitle === o.title) {
    // 完整子表单取消返回时复用原选择页状态
  } else {
    const perTab = {};
    const allTabs = tabs || [{ type: singleType, items: o.items || [], filters: o.filters || [] }];
    allTabs.forEach(t => {
      const f = {};
      (t.filters || []).forEach(fd => { f[fd.key] = String(fd.initial ?? 'all'); });
      perTab[t.type] = { q: '', f, scroll: 0 };
    });
    const sel = new Map();
    (o.selectedKeys || []).forEach(k => {
      const [type, id] = k.split(':');
      sel.set(k, { key: k, type, id: Number(id), title: mdText(recordTitle(k)) });
    });
    (o.selected || []).forEach(id => {
      const k = recordKey(singleType, id);
      sel.set(k, { key: k, type: singleType, id: Number(id), title: mdText(recordTitle(k)) });
    });
    const st = { tab: singleType, sel, perTab, review: false, seq: 0, forTitle: o.title };
    if (entry) entry.pickerState = st;
  }
  const st = entry ? entry.pickerState : { tab: singleType, sel: new Map(), perTab: { [singleType]: { q: '', f: {}, scroll: 0 } }, review: false, seq: 0 };
  const curConf = () => (tabs || [{ type: singleType, items: o.items || [], filters: o.filters || [] }]).find(t => t.type === st.tab);
  const curState = () => st.perTab[st.tab] || (st.perTab[st.tab] = { q: '', f: {}, scroll: 0 });

  const tabsHtml = tabs ? `<div class="seg pk-type" role="group" aria-label="记录类型">
      ${tabs.map(t => `<button type="button" class="seg-btn ${t.type === st.tab ? 'on' : ''}" data-pk-tab="${esc(t.type)}" aria-pressed="${t.type === st.tab}">${esc(t.label)}</button>`).join('')}
    </div>` : '';

  inner.innerHTML = `
    <div class="dr-scroll">
      <div class="dr-head">
        <div><h3>${mdInline(o.sub || '')}</h3><h2 id="ws-title">${esc(o.title)}</h2></div>
        <button class="dr-x" type="button" aria-label="取消选择">×</button>
      </div>
      <div class="dr-sect tight" style="border-top:0;padding-top:0">
        ${tabsHtml}
        <div class="filter-bar">
          <label class="field span-all"><span>搜索记录</span>
            <input type="text" id="pk-q" placeholder="搜索标题、路径、经办人；输入新标题可快速新建" value="${esc(curState().q)}"></label>
          <span id="pk-filters" class="filter-bar span-all" style="display:contents"></span>
        </div>
      </div>
      <div class="dr-sect tight" id="pk-existing-list">
        <div class="tl-head" style="margin-bottom:10px">
          <span>已选 <b id="pk-n">0</b> 项 · 当前 <b id="pk-total">0</b> 项</span>
          <button class="btn tiny ghost" id="pk-clear" type="button">清空本次选择</button>
        </div>
        <div id="pk-review" hidden></div>
        <div id="pk-list"></div>
        <div id="pk-create-row" style="margin-top:10px"></div>
      </div>
    </div>
    <footer class="dr-footer controls">
      <span class="small muted" style="margin-right:auto">已选 <b id="pk-foot-n">0</b> · <button type="button" class="btn tiny ghost" data-pk-review>查看</button></span>
      <button class="btn ghost" id="pk-cancel" data-ws-pk-cancel type="button">取消</button>
      <button class="btn primary" id="pk-save" data-ws-pk-add type="button">加入草稿（0）</button>
    </footer>`;
  if (o.dialog) o.dialog.showModal();
  else {
    setDw(n, DW.picker);
    setEntryMeta(n, { kind: 'picker', key: null, title: o.title, width: DW.picker });
    showLevel(n);
    OPEN_REFRESH[n] = null;
  }

  if (o.create) BoardText.mount($('#pk-q',inner));
  const paintSelection = () => {
    $('#pk-n', inner).textContent = st.sel.size;
    $('#pk-foot-n', inner).textContent = st.sel.size;
    const saveBtn = $('#pk-save', inner);
    saveBtn.textContent = `加入草稿（${st.sel.size}）`;
    saveBtn.disabled = st.sel.size === 0;
    const review = $('#pk-review', inner);
    review.hidden = !st.review;
    $('#pk-list', inner).hidden = st.review;
    $('#pk-create-row', inner).hidden = st.review;
    if (st.review) {
      review.innerHTML = st.sel.size ? [...st.sel.values()].map(item => `
        <div class="fl-item" data-review-key="${esc(item.key)}">
          <span class="tag">${RECORDS[item.type].label}</span>
          <span class="mini-title">${mdInline(item.title)}</span>
          ${item.pending ? '<span class="tag task todo">待新建</span>' : ''}
          <button type="button" class="btn tiny ghost" data-review-remove="${esc(item.key)}">移除</button>
        </div>`).join('') : '<div class="empty-mini">本次尚未选择记录。</div>';
      $$('[data-review-remove]', review).forEach(btn => {
        btn.onclick = () => { st.sel.delete(btn.dataset.reviewRemove); paint(); };
      });
    }
  };

  const paintFilters = () => {
    const box = $('#pk-filters', inner);
    if (!box) return;
    const cs = curState();
    box.innerHTML = (curConf().filters || []).map(f => `
      <label class="field"><span>${esc(f.label)}</span>
        <select data-fk="${esc(f.key)}">
          <option value="all">全部</option>
          ${f.options.map(op => `<option value="${esc(op[0])}" ${String(op[0]) === String(cs.f[f.key]) ? 'selected' : ''}>${esc(op[1])}</option>`).join('')}
        </select>
      </label>`).join('');
    $$('select[data-fk]', box).forEach(sel => {
      sel.onchange = () => { cs.f[sel.dataset.fk] = sel.value; cs.scroll = 0; paint(); };
    });
  };

  const setTab = type => {
    const sc = $('.dr-scroll', inner);
    curState().scroll = sc.scrollTop;
    st.tab = type;
    $('#pk-q', inner).value = curState().q;
    $$('[data-pk-tab]', inner).forEach(btn => {
      const active = btn.dataset.pkTab === type;
      btn.classList.toggle('on', active);
      btn.setAttribute('aria-pressed', String(active));
    });
    paintFilters();
    paint();
    sc.scrollTop = curState().scroll || 0;
  };

  const paint = () => {
    const cs = curState();
    const q = mdText(cs.q).trim().toLowerCase();
    const list = (curConf().items || []).filter(it => {
      if (o.excludeKey && recordKey(st.tab, it.id) === o.excludeKey) return false;
      for (const f of curConf().filters || []) {
        if (cs.f[f.key] && cs.f[f.key] !== 'all' && String(it[f.key]) !== String(cs.f[f.key])) return false;
      }
      if (q && ![mdText(it.text), it.meta, mdText(it.search)].join(' ').toLowerCase().includes(q)) return false;
      return true;
    }).sort((a, b) => {
      if (o.defaultStageId) {
        const as = String(a.stageId) === String(o.defaultStageId) ? 0 : 1;
        const bs = String(b.stageId) === String(o.defaultStageId) ? 0 : 1;
        if (as !== bs) return as - bs;
      }
      return 0;
    });
    $('#pk-total', inner).textContent = list.length;
    paintSelection();

    $('#pk-list', inner).innerHTML = list.length ? list.map(it => {
      const key = recordKey(st.tab, it.id);
      const info = o.existingFor ? o.existingFor(key, st.tab) : null;
      const blocked = !!info?.blocked;
      const checked = st.sel.has(key);
      return `<div class="pk-item" data-pk-key="${esc(key)}">
        <label style="display:flex;align-items:center;gap:10px;flex:1;min-width:0;cursor:${blocked ? 'default' : 'pointer'}">
          <input type="checkbox" data-id="${esc(it.id)}" data-pk-check="${esc(key)}" ${checked ? 'checked' : ''} ${blocked ? 'disabled' : ''}>
          <span class="pk-main">
            <span class="pk-t">${mdInline(it.text || '（未命名）')}</span>
            <span class="pk-m">${esc(it.meta)}${info?.labels?.length ? ' · ' + esc(info.labels.join('、')) : ''}</span>
          </span>
        </label>
        ${blocked ? '<span class="tag">已关联</span>' : (it.tag ? `<span class="mini-note">${esc(it.tag)}</span>` : '')}
      </div>`;
    }).join('') : '<div class="empty-mini">没有符合条件的记录，可在下方新建。</div>';

    $$('#pk-list input[type=checkbox]', inner).forEach(cb => {
      cb.onchange = () => {
        const key = cb.dataset.pkCheck || recordKey(st.tab, Number(cb.dataset.id));
        if (cb.checked) st.sel.set(key, { key, type: st.tab, id: Number(cb.dataset.id), title: mdText(recordTitle(key)) });
        else st.sel.delete(key);
        paintSelection();
      };
    });

    const createRow = $('#pk-create-row', inner);
    if (o.create && cs.q.trim()) {
      const title = cs.q.trim();
      createRow.innerHTML = `<button type="button" class="btn ghost" data-pk-create style="width:100%;justify-content:flex-start">＋ 新建「${mdInline(title)}」</button>
        ${o.onCreate ? `<button type="button" class="btn tiny ghost" data-pk-full-form style="margin-top:4px">填写完整表单…</button>` : ''}`;
      $('[data-pk-create]', createRow).onclick = () => {
        if (st.tab === 'task' && !o.defaultStageId) {
          createRow.innerHTML = `<div class="quick-stage-gate">
            <span class="small">先为「${mdInline(title)}」选择所属阶段：</span>
            <div class="controls" style="margin-top:6px">
              <select data-pk-quick-stage style="flex:1"><option value="">请选择模块 / 阶段</option>${stageOptionList().map(([v, l]) => `<option value="${v}">${esc(l)}</option>`).join('')}</select>
              <button type="button" class="btn tiny primary" data-pk-quick-stage-confirm disabled>确定</button>
            </div>
          </div>`;
          const stageSel = $('[data-pk-quick-stage]', createRow);
          const okBtn = $('[data-pk-quick-stage-confirm]', createRow);
          stageSel.onchange = () => { okBtn.disabled = !stageSel.value; };
          okBtn.onclick = () => {
            const chosenStage = Number(stageSel.value);
            if (!chosenStage || !getStage(chosenStage)) return;
            if (o.onQuickCreate && st.sel.size === 0) {
              close();
              o.onQuickCreate(title, chosenStage);
              return;
            }
            const tmpKey = 'new:' + (++st.seq);
            st.sel.set(tmpKey, { key: tmpKey, type: 'task', title, pending: true, stageId: chosenStage });
            st.review = true;
            paint();
          };
          stageSel.focus();
          return;
        }
        if (o.onQuickCreate && st.sel.size === 0 && st.tab === 'task' && o.defaultStageId) {
          close();
          o.onQuickCreate(title, o.defaultStageId);
          return;
        }
        const tmpKey = 'new:' + (++st.seq);
        st.sel.set(tmpKey, { key: tmpKey, type: st.tab, title, pending: true });
        st.review = true;
        paint();
      };
      $('[data-pk-full-form]', createRow)?.addEventListener('click', () => {
        const type = st.tab;
        o.onCreate(type, { title, pickerLevel: n });
      });
    } else {
      createRow.innerHTML = '';
    }
  };

  $$('[data-pk-tab]', inner).forEach(btn => { btn.onclick = () => setTab(btn.dataset.pkTab); });
  $('#pk-q', inner).oninput = e => { curState().q = e.target.value; paint(); };
  $('#pk-clear', inner).onclick = () => { st.sel.clear(); paint(); };
  $('[data-pk-review]', inner).onclick = () => { st.review = !st.review; paintSelection(); };
  const close = () => {
    if (o.dialog) o.dialog.close(); else closeLevel(n);
    o.onClose?.();
  };
  $('.dr-x', inner).onclick = close;
  $('#pk-cancel', inner).onclick = close;
  $('#pk-save', inner).onclick = () => {
    const items = [...st.sel.values()];
    const byType = {};
    const pendingItems = [];
    items.forEach(it => {
      if (it.pending) pendingItems.push(it);
      else (byType[it.type] ||= []).push(it.id);
    });
    close();
    o.onSave(items.filter(i => !i.pending).map(i => i.key), { byType, pendingItems, type: st.tab });
  };
  paintFilters();
  paint();
  if (!o.dialog) requestAnimationFrame(() => $('#pk-q', inner)?.focus());
}

/* ============ 三类记录共享的草稿关系引擎 ============ */
function createRecordRelDraft(selfKey) {
  const d = { edges: [], incoming: [], progress: [], progLinks: new Map(), pendingRecords: [], ownerRisks: [], seq: 0 };
  if (!selfKey || !recordByKey(selfKey)) return d;
  // 兼容旧事项的 taskIds/riskIds：作为已提交的边呈现，不因打开抽屉就改写源记录。
  for (const edge of edgesFor(selfKey)) {
    if (edge.type === 'progress') {
      if (edge.from === selfKey) {
        if (!d.progLinks.has(edge.progressId)) d.progLinks.set(edge.progressId, {adds:[], removes:new Set()});
      } else d.incoming.push({ref:edge.recordLink,removed:false});
      continue;
    }
    const {from,to,type,legacyAgenda} = edge;
    const ref = edge.recordLink || {from,to,type};
    const other = from.startsWith('task:') ? from : to;
    const completion = legacyAgenda?.field==='taskIds' &&
      byId('agenda',legacyAgenda.id)?.completionTaskId===Number(other.split(':')[1]);
    d.edges.push({ref,from,to,type,legacyAgenda,completion,notes:ref.notes||[],removed:false,pendingId:null});
  }
  return d;
}

function relDraftIsDirty(d) {
  if (d.progress.length || d.pendingRecords.length || d.ownerRisks.length) return true;
  if (d.edges.some(e => !e.ref || e.removed || e.type !== e.ref.type || e.from !== e.ref.from || e.to !== e.ref.to)) return true;
  if (d.incoming.some(i => i.removed)) return true;
  for (const x of d.progLinks.values()) if (x.adds.length || x.removes.size) return true;
  return false;
}

function relDraftSummary(d) {
  const parts = [];
  if (d.progress.length) parts.push(d.progress.length + ' 条进展');
  const eCount = d.edges.filter(e => !e.ref || e.removed || e.type !== e.ref.type || e.from !== e.ref.from || e.to !== e.ref.to).length +
    d.incoming.filter(i => i.removed).length;
  if (eCount) parts.push(eCount + ' 条关系');
  const newCount = d.pendingRecords.length + d.ownerRisks.length;
  if (newCount) parts.push(newCount + ' 个新记录');
  return parts.join('、');
}

function materializePendingRecords(next, d, selfKey) {
  const usedTmp = new Set();
  d.edges.forEach(e => { if (!e.removed && e.pendingId != null) usedTmp.add(e.pendingId); });
  d.progress.forEach(p => (p.links || []).forEach(l => { if (l.pendingId != null) usedTmp.add(l.pendingId); }));
  d.progLinks.forEach(x => x.adds.forEach(l => { if (l.pendingId != null) usedTmp.add(l.pendingId); }));
  d.ownerRisks.forEach(r => { if (r.pendingId != null) usedTmp.add(r.pendingId); });
  (d.progressSourceLinks || []).forEach(l => usedTmp.add(l.tmp));
  const pendingKeys = new Map();
  d.pendingRecords.filter(pr => usedTmp.has(pr.tmp)).forEach(pr => {
    if (pr.type === 'task' && !next.stages.some(s => s.id === pr.payload.stageId)) {
      throw new Error('待新建工作项缺少有效阶段，已阻止保存');
    }
    if (pr.type === 'risk') {
      const p = { ...pr.payload, id: nextId(next.risks,'risk') };
      next.risks.push(p);
      pendingKeys.set(pr.tmp, recordKey('risk', p.id));
    } else if (pr.type === 'agenda') {
      const p = { ...pr.payload, id: nextId(next.agenda,'agenda'), taskIds: pr.payload.taskIds || [], riskIds: pr.payload.riskIds || [] };
      next.agenda.push(p);
      pendingKeys.set(pr.tmp, recordKey('agenda', p.id));
    } else {
      const p = { ...pr.payload, id: nextId(next.tasks,'task'), isRisk: 0, orderNo: next.tasks.filter(t => t.stageId === pr.payload.stageId).length };
      if (!p.owner || !p.dueDate) p.needInfo = 1;
      next.tasks.push(p);
      pendingKeys.set(pr.tmp, recordKey('task', p.id));
    }
  });
  d.ownerRisks.forEach(or => {
    const task = recordByKey(selfKey, next);
    const st = task ? next.stages.find(s => s.id === task.stageId) : null;
    const p = {
      ...or.payload,
      id: nextId(next.risks,'risk'),
      taskId: task ? task.id : (or.payload.taskId || null),
      stageId: st ? st.id : (or.payload.stageId || null),
      moduleId: st ? st.moduleId : (or.payload.moduleId || null)
    };
    next.risks.push(p);
    if (or.pendingId != null) pendingKeys.set(or.pendingId, recordKey('risk', p.id));
  });
  (d.progressSourceLinks || []).forEach(l => {
    const resolved = pendingKeys.get(l.tmp);
    if (resolved) linkSourceProgress(resolved, l.sourceProgress, next);
  });
  return pendingKeys;
}

function applyRecordRelDraft(next, selfKey, d, pendingKeys) {
  const links = next.recordLinks ||= [];
  const resolveToken = k => {
    if (!k || k === selfKey.split(':')[0] + ':new') return selfKey;
    if (k.startsWith('pending:')) return pendingKeys.get(Number(k.split(':')[1]));
    return k;
  };
  const resolveProgLink = l => l.pendingId != null ? pendingKeys.get(l.pendingId) : (l.key || recordKey('task', l.taskId));
  const additions = [];
  for (const e of d.edges) {
    const prior = e.ref;
    if (prior) {
      if (e.completion || (!e.removed && prior.type===e.type && prior.from===e.from && prior.to===e.to)) continue;
      if (prior.type==='related') removeRelatedEverywhere(next, prior.from, prior.to);
      else {
        const idx = links.findIndex(l=>relationSignature(l)===relationSignature(prior));
        if (idx>=0) links.splice(idx,1);
      }
    }
    if (e.removed) continue;
    let from = resolveToken(e.from), to = resolveToken(e.to);
    if (!from || !to || from === to) throw new Error('所选关联无效，请重新选择记录。');
    if (e.type==='related' && from>to) [from,to] = [to,from];
    additions.push({...prior, from, to, type:e.type});
  }
  // 先移除再追加，支持同一批次解除、改向、重新关联，保留旧边的附加信息。
  additions.forEach(edge => upsertRelation(links, edge));
  d.incoming.forEach(item => {
    if (!item.removed) return;
    const i = links.findIndex(l => relationSignature(l) === relationSignature(item.ref));
    if (i >= 0) links.splice(i, 1);
  });

  const rec = recordByKey(selfKey, next);
  if (rec) {
    function appendRelated(l) {
      if(!l.append)return;
      const target=recordByKey(l.key,next);
      if(!target || (target.progress||[]).some(item=>item.body.trim()===l.append.trim()))throw Error('目标不存在或已有相同进展');
      (target.progress||=[]).push({id:uid(),date:l.date,body:l.append,createdSeq:Date.now()});
    }
    d.progress.forEach(p => {
      (p.links||[]).forEach(appendRelated);
      if (!p.body || !p.body.trim()) return;
      const entry = { id: uid(), date: p.date || todayIso(), body: p.body.trim(), createdSeq: Date.now() + p.tmp };
      (rec.progress ||= []).push(entry);
      for(const l of p.links||[]) if(l.derived){
        const target=recordByKey(resolveProgLink(l),next);
        if(target)target.sourceProgress={record:selfKey,progressId:entry.id};
      }
      (p.links || []).forEach(l => upsertRelation(links, { from: selfKey, to: resolveProgLink(l), type: 'progress', progressId: entry.id }));
    });
    d.progLinks.forEach((x, pid) => {
      x.removes.forEach(edge => {
        const i = links.findIndex(l => relationSignature(l) === relationSignature(edge));
        if (i >= 0) links.splice(i, 1);
      });
      x.adds.forEach(appendRelated);
      x.adds.forEach(l => upsertRelation(links, { from: selfKey, to: resolveProgLink(l), type: 'progress', progressId: pid }));
    });
  }
}

/* ============ 全部工作项 / 风险 / 事项 ============ */

function taskSelectOptions(options) {
  return options.map(([value, label]) => `<option value="${esc(value)}">${esc(label)}</option>`).join('');
}

function listCreatedAt(value) {
  // 部分旧工作项的 createdAt 并非日期；只用于展示、分组、排序，不回写历史数据。
  if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?$/.test(value)) return '';
  const day = value.slice(0,10), time = Date.parse(value);
  if (!Number.isFinite(time) || new Date(day).toISOString().slice(0,10) !== day) return '';
  return value;
}

/* 三类列表共享一套排序、分组、分页及来源定位；筛选状态随抽屉关闭自然释放。 */
function openTaskList() { openRecordList('task', 'tal', '工作项', TASK_TEXT); }
function openRiskList() { openRecordList('risk', 'rl', '风险', RISK_STATUS); }
function openAgendaList() { openRecordList('agenda', 'fl', '事项', AGENDA_STATUS); }

function recordListItems(kind) {
  const cache = boardView().listItems ??= {};
  if (cache[kind]) return cache[kind];
  const modules = new Map(sortedModules().map((m, i) => [m.id, { index: i, name: mdText(m.name) }]));
  const stages = new Map(DB.stages.map(s => [s.id, { ...s, label: mdText(stageName(s)) }]));
  return cache[kind] = DB[RECORDS[kind].list].map(record => {
    const stage = stages.get(record.stageId);
    const mid = stage?.moduleId ?? record.moduleId;
    const module = modules.get(mid);
    const path = [module?.name || '未归类', stage?.label || '未分阶段'].join(' / ');
    const created = listCreatedAt(record.createdAt);
    return {
      record, key: recordKey(kind, record.id), path,
      module: module ? String(mid) : 'unknown', moduleName: module?.name || '未归类',
      stage: stage ? String(stage.id) : 'unknown',
      order: module?.index ?? Infinity, seq: stage?.seq ?? Infinity,
      due: (kind === 'risk' ? record.due : record.dueDate) || '',
      created, month: created.slice(0, 7) || 'unknown', time: created ? Date.parse(created) : null
    };
  });
}

function recordListCompare(mode) {
  const date = (a, b, desc) => {
    if (!a || !b) return Number(!a) - Number(!b); // 任一方向都把未知日期放在最后。
    return desc ? b.localeCompare(a) : a.localeCompare(b);
  };
  return (a, b) => {
    const due = date(a.due, b.due, mode === 'due-desc');
    const stage = a.order - b.order || a.seq - b.seq;
    const byId = a.record.id - b.record.id;
    if (mode === 'stage') return stage || due || byId;
    if (mode.startsWith('created')) {
      const desc = mode === 'created-desc';
      return Number(!a.created) - Number(!b.created) || (desc ? b.time - a.time : a.time - b.time) || (desc ? -byId : byId);
    }
    if (mode === 'status') {
      const priority = {todo:0, doing:0, open:0, resolved:1, done:1, ignored:2};
      return priority[a.record.status] - priority[b.record.status] || due || stage || byId;
    }
    return due || stage || byId;
  };
}

function recordListRow(item, kind, statuses, creationSort) {
  const { record: r, key, path, due, created } = item;
  const status = statuses[r.status] || '状态未知';
  const badge = kind === 'risk' ? 'pill st-' + r.status : 'tag task ' + r.status;
  const overdue = due && due < todayIso() && ['todo', 'doing', 'open'].includes(r.status);
  const extra = kind === 'agenda' ? `<span class="tag ${esc(r.type)}">${esc(AGENDA_TYPE[r.type])}</span>` : '';
  const links = edgesFor(key).length;
  const detail = [];
  if (r.owner) detail.push(mdText(r.owner));
  if (r.progress?.length) detail.push(`进展 ${r.progress.length}`);
  if (kind === 'risk' && r.taskId && getTask(r.taskId)) detail.push(mdText(getTask(r.taskId).title));
  if (kind === 'agenda' && r.status === 'done' && r.doneDate) detail.push(`完成 ${fmtFull(r.doneDate)}`);
  if (links) detail.push(`关联 ${links}`);
  if (creationSort) detail.push(created ? `创建 ${fmtFull(created)}` : '创建日期未知');
  const alerts = kind === 'task' ? taskScheduleHtml(r) + taskAlertHtml(r)
    : kind === 'agenda' && r.completionTaskPending ? '<span class="tag task doing">待补录</span>' : '';
  return `<button type="button" class="record-row list-row" data-${kind}="${r.id}" data-list-key="${key}">
    <span class="record-title">${mdInline(recordTitle(key, r))}</span>
    <span class="record-date${overdue ? ' is-overdue' : ''}" title="计划完成时间">${due ? esc(fmtFull(due)) : '未定日期'}</span>
    <span class="record-context"><span class="${esc(badge)}">${esc(status)}</span>${extra}
      <span class="record-classification" title="${esc(path)}">${esc(path)}</span>${alerts}
      ${detail.length ? `<span class="record-supplement">${esc(detail.join(' · '))}</span>` : ''}</span>
  </button>`;
}

function openRecordList(kind, prefix, label, statuses) {
  const inner = $(LEVELS[0].inner), title = '全部' + label;
  const control = name => $(`#${prefix}-${name}`, inner);
  const pageSize = 10;
  const field = (name, caption, content) => `<label class="field"><span>${caption}</span>
      <select id="${prefix}-${name}" name="${name}">${content}</select></label>`;
  const choices = options => taskSelectOptions(Object.entries(options));
  const sortChoices = {
    'due': '计划完成 ↑', 'due-desc': '计划完成 ↓',
    'created-desc': '创建时间 ↓', 'created': '创建时间 ↑',
    'stage': '默认阶段顺序', 'status': '未完成优先'
  };
  inner.innerHTML = `
    <div class="dr-scroll record-list">
      <div class="dr-head">
        <div class="record-list-head">
          <h2 id="ws-title">${title}</h2>
          <span id="${prefix}-count" aria-live="polite"></span>
          <button type="button" class="btn tiny ghost" data-clear-filters hidden>清除筛选</button>
          <button type="button" class="dr-x" aria-label="关闭">×</button>
        </div>
        <div class="record-list-tools">
          <button type="button" class="btn" id="${prefix}-adv-toggle" aria-expanded="false" aria-controls="${prefix}-adv">
            搜索和筛选<span data-filter-count hidden></span>
          </button>
          <button type="button" class="btn" id="${prefix}-group" aria-pressed="false" aria-controls="${prefix}-list">按模块分组</button>
          <select id="${prefix}-sort" aria-label="排序方式" title="排序方式：↑ 从早到晚，↓ 从晚到早">${choices(sortChoices)}</select>
        </div>
        <button type="button" class="filter-summary" data-filter-summary aria-controls="${prefix}-adv" hidden><span></span><small></small></button>
      </div>
      <form id="${prefix}-adv" class="filter-bar record-filters" role="search" aria-label="${title}搜索和筛选" hidden>
        <label class="field span-all"><span>搜索</span>
          <input type="text" id="${prefix}-q" name="q" data-list-q placeholder="搜索标题、内容、模块、阶段、经办人" autocomplete="off"></label>
        ${field('module', '模块', '')}${field('stage', '阶段', '')}
        ${field('status', '状态', choices({all:'全部状态', ...statuses}))}
        ${field('month', '创建月份', '')}
        <label class="field"><span>计划完成起</span><input type="date" name="from" id="${prefix}-from"></label>
        <label class="field"><span>计划完成止</span><input type="date" name="to" id="${prefix}-to"></label>
        ${kind === 'agenda' ? field('type', '事项类型', choices({all:'全部类型', ...AGENDA_TYPE})) +
          `<label class="record-pending"><input type="checkbox" name="pending" id="fl-pending" data-agenda-pending> 仅看待补录</label>` : ''}
      </form>
      <div class="field-err" id="${prefix}-range-err" role="alert" hidden>计划完成起不能晚于计划完成止。</div>
      <div id="${prefix}-list"></div>
      <button type="button" class="btn record-more" id="${prefix}-more" hidden>加载更多</button>
    </div>
    <footer class="dr-footer controls">
      <button type="button" class="btn primary" id="${prefix}-add">新增${label}</button>
    </footer>`;
  const list = control('list'), more = control('more'), count = control('count');
  const scroll = $('.dr-scroll', inner), form = control('adv'), toggle = control('adv-toggle');
  const clear = $('[data-clear-filters]', inner), active = $('[data-filter-count]', inner);
  const filterSummary = $('[data-filter-summary]',inner);
  filterSummary.onclick=()=>toggle.click();
  const group = control('group'), sort = control('sort'), rangeError = control('range-err');
  let ungroupedSort = sort.value;
  const module = control('module'), stage = control('stage'), month = control('month');
  const selectedId = el => el.selectedOptions[0]?.disabled ? null : Number(el.value) || null;
  const isGrouped = () => group.getAttribute('aria-pressed') === 'true';
  let rows = [], displayed = [], bucket = list, limit = pageSize, expanded = null;
  let selected = null, selectedIndex = -1;

  function options(select, html, keepMissing) {
    if (select.innerHTML === html) return;
    const prior = select.value, caption = select.selectedOptions[0]?.textContent;
    select.innerHTML = html;
    if (!prior) return;
    if (![...select.options].some(o => o.value === prior)) {
      if (!keepMissing) return;
      // A removed filter must yield zero matches, not silently widen the query or prefill a new record.
      const missing = new Option(caption.replace(/（暂无匹配）$/, '') + '（暂无匹配）', prior);
      missing.disabled = true;
      select.add(missing);
    }
    select.value = prior;
  }
  function updateStages(keepMissing = false) {
    const stages = module.value === 'unknown' || module.selectedOptions[0]?.disabled ? [] : stageOptionList(selectedId(module));
    options(stage, taskSelectOptions([['', '全部阶段'], ...stages, ['unknown', '未分阶段']]), keepMissing);
  }
  function updateOptions(keepMissing = false) {
    options(module, taskSelectOptions([['', '全部模块'], ...moduleOptionList(), ['unknown', '未归类']]), keepMissing);
    updateStages(keepMissing);
    const months = [...new Set(recordListItems(kind).map(item => item.month))].filter(m => m !== 'unknown').sort().reverse();
    options(month, taskSelectOptions([['', '全部月份'], ...months.map(m => [m, m]), ['unknown','日期未知']]), keepMissing);
  }
  function filterRows() {
    const q = control('q').value.trim().toLowerCase();
    const status = control('status').value;
    const from = control('from').value, to = control('to').value;
    const type = control('type')?.value || 'all', pending = !!control('pending')?.checked;
    const mid = module.value, sid = stage.value, m = month.value;
    const chosen = el=>el.selectedOptions[0]?.textContent;
    const filters = [
      q && '搜索：'+control('q').value.trim(), pending && '仅看待补录',
      sid && '阶段：'+chosen(stage), mid && '模块：'+chosen(module),
      status!=='all' && '状态：'+chosen(control('status')), type!=='all' && '类型：'+chosen(control('type')),
      m && '创建月份：'+chosen(month), from && '计划完成起：'+from, to && '计划完成止：'+to
    ].filter(Boolean);
    const n=filters.length;
    filterSummary.hidden = !form.hidden || !n;
    $('span',filterSummary).textContent = filters[0] || '';
    $('small',filterSummary).textContent = n>1 ? `另 ${n-1} 项` : '';
    filterSummary.title = filters.join(' · ');
    filterSummary.setAttribute('aria-label','展开筛选：'+filterSummary.title);
    active.textContent = n;
    active.setAttribute('aria-label', `已应用 ${n} 个筛选条件`);
    active.hidden = clear.hidden = !n;
    const invalidRange = !!(from && to && from > to);
    rangeError.hidden = !invalidRange;
    for (const input of [control('from'),control('to')]) {
      if (invalidRange) {
        input.setAttribute('aria-invalid','true');
        input.setAttribute('aria-describedby',rangeError.id);
      } else {
        input.removeAttribute('aria-invalid');
        input.removeAttribute('aria-describedby');
      }
    }
    if (invalidRange) return [];
    return recordListItems(kind).filter(({record: r, module, stage, month, due, path}) => {
      if ((mid && module !== mid) || (sid && stage !== sid) || (m && month !== m)) return false;
      if ((status !== 'all' && r.status !== status) || (type !== 'all' && r.type !== type)) return false;
      if (pending && !r.completionTaskPending) return false;
      if ((from && due < from) || (to && (!due || due > to))) return false;
      return !q || searchable(r, kind).includes(q) || path.toLowerCase().includes(q);
    }).sort(recordListCompare(sort.value));
  }
  let frame = null;
  function append(start, patch = false) {
    const end = Math.min(limit, displayed.length);
    const html = displayed.slice(start, end).map(item => recordListRow(item, kind, statuses, sort.value.startsWith('created'))).join('');
    if (patch) {
      // Keep the actual focused button (and unchanged neighbours) whenever its position is stable.
      const incoming = document.createElement('template');
      incoming.innerHTML = html;
      const current = $$(':scope > [data-list-key]', bucket);
      [...incoming.content.children].forEach((row, i) => {
        const old = current[i];
        if (!old) bucket.append(row);
        else if (old.dataset.listKey !== row.dataset.listKey) old.replaceWith(row);
        else if (old.innerHTML !== row.innerHTML) old.replaceChildren(...row.childNodes);
      });
      current.slice(end).forEach(el => el.remove());
    } else {
      more.remove();
      bucket.insertAdjacentHTML('beforeend', html);
    }
    more.hidden = end >= displayed.length;
    if (bucket.lastElementChild !== more) bucket.append(more);
    const caption = isGrouped() ? `共 ${rows.length} 项` : `已显示 ${end} / ${rows.length} 项`;
    if (count.textContent !== caption) count.textContent = caption;
  }
  function render(restore = false, reading = null) {
    const offset = scroll.scrollTop;
    let shell = '';
    displayed = rows;
    if (!rangeError.hidden) {
      frame = null;
      list.replaceChildren();
      more.hidden = true;
      count.textContent = '筛选待修正';
      return;
    }
    if (!rows.length) {
      shell = `<div class="empty-mini">${!clear.hidden ? '没有匹配记录，可调整或清除筛选。' : `暂无${label}，点下方「新增${label}」创建。`}</div>`;
    } else if (isGrouped()) {
      const groups = new Map();
      for (const item of rows) {
        if (!groups.has(item.module)) groups.set(item.module, []);
        groups.get(item.module).push(item);
      }
      const modules = [...groups.values()].sort((a,b) => a[0].order - b[0].order);
      if (expanded !== '' && !groups.has(expanded)) expanded = modules[0][0].module;
      shell = modules.map(items => {
        const {module:id, moduleName} = items[0], open = id === expanded;
        return `<button type="button" class="record-group" data-list-group="${id}"
          aria-expanded="${open}" aria-controls="${prefix}-panel-${id}">
          <span>${esc(moduleName)}</span><small>${items.length} 项</small>
        </button><div id="${prefix}-panel-${id}" ${open ? '' : 'hidden'}></div>`;
      }).join('');
      displayed = groups.get(expanded) || [];
    }
    const patch = reading && frame === shell;
    if (!patch) list.innerHTML = shell;
    frame = shell;
    bucket = isGrouped() && displayed.length ? control('panel-' + expanded) : list;
    if (restore && selected) {
      const index = displayed.findIndex(i => i.key === selected);
      if (index < 0) {
        selected = displayed[Math.min(selectedIndex, displayed.length - 1)]?.key || null;
        toast('该记录已移出当前列表或分组');
      }
      if (index >= limit) limit = Math.ceil((index + 1) / pageSize) * pageSize;
    }
    // A new earlier item may have pushed the reading anchor just beyond the last loaded page.
    for (const key of reading || []) {
      const index = displayed.findIndex(item => item.key === key);
      if (index >= limit) limit = Math.ceil((index + 1) / pageSize) * pageSize;
    }
    append(0, patch);
    if (restore) {
      scroll.scrollTop = offset || NAV_PATH[0].savedScroll || 0;
      const row = $('[data-list-key="' + selected + '"]', list);
      row?.classList.add('is-selected');
      if (selectedIndex >= 0) NAV_PATH[0].pendingFocus = () => {
        const target = row?.isConnected ? row : toggle;
        target.focus({ preventScroll: true });
        target.scrollIntoView({ block: 'nearest' });
      };
    }
  }
  function refresh(restore = false) {
    rows = filterRows();
    if (!restore) {
      limit = pageSize;
      selected = null;
      selectedIndex = -1;
      if (!expanded) expanded = null;
    } else if (selected) {
      expanded = rows.find(item => item.key === selected)?.module || expanded;
    }
    render(restore);
  }
  // Refresh only the list body. Keep the form (including IME/caret), sort, accordion and page limit.
  // Restoring a detail is a different operation: it follows the selected item, not the reading position.
  function refreshListSnapshot() {
    const entries = () => $$('[data-list-key],[data-list-group]', list);
    const key = el => el.dataset.listKey || 'group:' + el.dataset.listGroup;
    const before = entries(), focus = document.activeElement;
    const offset = scroll.scrollTop, top = $('.dr-head', scroll).getBoundingClientRect().bottom;
    const bottom = scroll.getBoundingClientRect().bottom;
    const visible = el => {
      const rect = el.getBoundingClientRect();
      return rect.bottom > top && rect.top < bottom;
    };
    const anchor = before.includes(focus) && visible(focus) ? focus : before.find(visible);
    const y = anchor?.getBoundingClientRect().top;
    const focusInList = list.contains(focus);
    updateOptions(true);
    rows = filterRows();
    render(false, [anchor?.dataset.listKey, focus.dataset?.listKey].filter(Boolean));

    const after = entries(), byKey = new Map(after.map(el => [key(el), el]));
    const resolve = el => byKey.get(key(el)) || after[Math.min(before.indexOf(el), after.length - 1)];
    if (selected) {
      selectedIndex = displayed.findIndex(item => item.key === selected);
      if (selectedIndex < 0) selected = null;
      else byKey.get(selected)?.classList.add('is-selected');
    }
    if (focusInList && (focus !== document.activeElement || focus.hidden)) {
      const target = focus === more ? (more.hidden ? after.at(-1) : more) : resolve(focus);
      (target || toggle).focus({preventScroll:true});
    }
    const current = anchor && resolve(anchor);
    if (current && (offset > 0 || anchor === focus)) scroll.scrollTop += current.getBoundingClientRect().top - y;
    else scroll.scrollTop = offset;
    NAV_PATH[0].savedScroll = scroll.scrollTop;
  }
  function changeGroup(button) {
    const id = button.dataset.listGroup;
    expanded = expanded === id ? '' : id;
    limit = pageSize;
    selected = null;
    selectedIndex = -1;
    render();
    const next = $(`[data-list-group="${id}"]`, list);
    next.focus({preventScroll:true});
    next.scrollIntoView({block:'nearest'});
  }
  function loadMore() {
    if (limit >= displayed.length) return;
    const start = limit, focus = document.activeElement === more;
    limit += pageSize;
    append(start);
    if (focus) bucket.children[start]?.focus();
  }
  more.onclick = loadMore;
  scroll.onscroll = () => {
    if (!more.hidden && scroll.scrollTop > 0 && more.getBoundingClientRect().top <= scroll.getBoundingClientRect().bottom + 28) loadMore();
  };
  list.onclick = event => {
    const header = event.target.closest('[data-list-group]');
    if (header) return changeGroup(header);
    const row = event.target.closest('[data-list-key]');
    if (!row) return;
    const item = displayed.find(item => item.key === row.dataset.listKey);
    if (!item) return;
    openFromSource(0, next => {
      selected = item.key;
      selectedIndex = displayed.indexOf(item);
      NAV_PATH[0].savedScroll = scroll.scrollTop;
      $$('.is-selected', list).forEach(el => el.classList.remove('is-selected'));
      row.classList.add('is-selected');
      openBoardRecord(item.key, next);
    });
  };
  toggle.onclick = () => {
    form.hidden = !form.hidden;
    filterSummary.hidden = !form.hidden || active.hidden;
    toggle.setAttribute('aria-expanded', String(!form.hidden));
    scroll.scrollTop = 0;
    if (!form.hidden) {
      if (rangeError.hidden) control('q').focus({preventScroll:true});
      else control('from').focus();
    }
  };
  clear.onclick = () => {
    form.reset();
    updateOptions();
    refresh();
    scroll.scrollTop = 0;
    (form.hidden ? toggle : control('q')).focus({preventScroll:true});
  };
  form.onsubmit = event => event.preventDefault();
  control('q').oninput = () => refresh();
  form.onchange = event => {
    if (event.target === control('q')) return;
    if (event.target === module) updateStages();
    if (event.target === stage && selectedId(stage)) {
      module.value = String(getStage(selectedId(stage)).moduleId);
      updateStages();
    }
    refresh();
  };
  sort.onchange = () => {
    scroll.scrollTop = 0;
    refresh();
  };
  group.onclick = () => {
    const enabled = !isGrouped();
    group.setAttribute('aria-pressed', String(enabled));
    sort.setAttribute('aria-label', enabled ? '组内排序方式' : '排序方式');
    if (enabled) {
      ungroupedSort = sort.value;
      sort.value = 'due';
    } else sort.value = ungroupedSort;
    expanded = null;
    scroll.scrollTop = 0;
    refresh();
  };
  control('add').onclick = () => openFromSource(0, next => {
    const stageId = selectedId(stage), moduleId = selectedId(module) || (isGrouped() && Number(expanded)) || null;
    if (kind === 'task') openTaskDrawer(stageId, null, { level: next, moduleId });
    if (kind === 'risk') openRiskDrawer(null, next, {moduleId, stageId});
    if (kind === 'agenda') {
      const type = control('type').value;
      openAgendaDrawer(null, next, {type: type === 'all' ? 'report' : type, moduleId, stageId});
    }
  });
  const width = kind === 'agenda' ? DW.agendaList : DW.riskList;
  setDw(0, width);
  setEntryMeta(0, {kind:'list', key:'list:' + kind, title, sourceCapable:true, width, refreshListSnapshot});
  updateOptions();
  refresh();
  showLevel(0);
  OPEN_REFRESH[0] = () => { updateOptions(); refresh(true); };
}

/* ============ 流程关系图 ============ */
function detectNextCycles(nextEdges) {
  const adj = new Map();
  nextEdges.forEach(e => {
    if (!adj.has(e.from)) adj.set(e.from, []);
    adj.get(e.from).push(e.to);
  });
  const cycles = [];
  const state = new Map();
  const stack = [];
  const visit = u => {
    state.set(u, 1);
    stack.push(u);
    for (const v of adj.get(u) || []) {
      if (state.get(v) === 1) {
        const idx = stack.indexOf(v);
        cycles.push([...stack.slice(idx), v]);
      } else if (!state.get(v)) {
        visit(v);
      }
    }
    stack.pop();
    state.set(u, 2);
  };
  [...adj.keys()].forEach(k => { if (!state.get(k)) visit(k); });
  return cycles;
}

function buildGraphDataset(gs, draftPreview) {
  const titles = new Map();
  Object.entries(RECORDS).forEach(([type, meta]) => {
    (DB[meta.list] || []).forEach(rec => titles.set(recordKey(type, rec.id), mdText(recordTitle(recordKey(type, rec.id), rec))));
  });
  const committed = recordRelations().map(e => ({ ...e, draftFlag: null }));
  let edges = committed;
  const pendingNodes = new Map();
  if (draftPreview) {
    const removedSigs = new Set();
    draftPreview.edges.forEach(e => {
      if (e.ref && (e.removed || e.type !== e.ref.type || e.from !== e.ref.from || e.to !== e.ref.to)) {
        removedSigs.add(relationSignature(e.ref));
      }
    });
    edges = committed.map(e => removedSigs.has(relationSignature(e)) ? { ...e, draftFlag: 'remove' } : e);
    draftPreview.edges.filter(e => !e.removed && (!e.ref || removedSigs.has(relationSignature(e.ref)))).forEach(e => {
      edges.push({ from: e.from, to: e.to, type: e.type, draftFlag: 'add', pendingId: e.pendingId });
    });
    (draftPreview.pendingRecords || []).forEach(pr => {
      const k = 'pending:' + pr.tmp;
      titles.set(k, pendingTitleOf(pr));
      pendingNodes.set(k,pr.type);
    });
  }
  // 工作顺序只显示任务；跨类型的前后关系保留在“全部关系”中。
  const task = k=>k.startsWith('task:') || pendingNodes.get(k)==='task';
  const taskLinks = edges.filter(e=>e.type==='next' && task(e.from) && task(e.to));
  const taskKeys = new Set([...titles.keys()].filter(task));
  if (gs.scope==='chain' && gs.originTaskId) {
    const peers = new Map([...taskKeys].map(k=>[k,[]]));
    for (const {from,to} of taskLinks) {
      peers.get(from)?.push(to);
      peers.get(to)?.push(from);
    }
    taskKeys.clear();
    taskKeys.add('task:'+gs.originTaskId);
    for (const k of taskKeys) for (const peer of peers.get(k)||[]) taskKeys.add(peer);
  }
  return {titles, edges, pendingNodes, taskKeys, taskLinks:taskLinks.filter(e=>taskKeys.has(e.from)&&taskKeys.has(e.to))};
}

function openRelationGraph(level, opts = {}) {
  level = resolveOpenLevel(level);
  const entry = ensureEntry(level);
  const inner = $(LEVELS[level].inner);
  if (!entry.graphState) {
    entry.graphState = {
      mode: opts.mode || 'flow',
      originTaskId: opts.originTaskId || null,
      scope: opts.originTaskId ? 'chain' : 'all',
      query: '', matchIdx: 0,
      view: window.innerWidth < 768 ? 'list' : 'canvas',
      scrollTop: 0, scrollLeft: 0, selectedKey: null
    };
  }
  const gs = entry.graphState;
  if (opts.draftPreview) gs.draftPreview = opts.draftPreview;
  const draftPreview = gs.draftPreview || null;

  const paint = () => {
    const data = buildGraphDataset(gs, draftPreview);
    const cycles = detectNextCycles(data.taskLinks.filter(e => e.draftFlag !== 'remove'));
    inner.innerHTML = `
      <div class="dr-scroll graph-workspace">
        <div class="dr-head">
          <div><h3>关系图</h3><h2 id="ws-title">${gs.mode === 'flow' ? '工作顺序' : '全部关系'}</h2></div>
          <button class="dr-x" type="button" aria-label="关闭">×</button>
        </div>
        <div class="graph-toolbar">
          <div class="seg" role="group" aria-label="图形模式">
            <button type="button" class="seg-btn ${gs.mode === 'flow' ? 'on' : ''}" data-graph-mode="flow" aria-pressed="${gs.mode === 'flow'}">工作顺序</button>
            <button type="button" class="seg-btn ${gs.mode === 'all' ? 'on' : ''}" data-graph-mode="all" aria-pressed="${gs.mode === 'all'}">全部关系</button>
          </div>
          ${gs.mode === 'flow' && gs.originTaskId ? `
            <div class="seg" role="group" aria-label="范围">
              <button type="button" class="seg-btn ${gs.scope === 'chain' ? 'on' : ''}" data-graph-scope="chain">当前链路</button>
              <button type="button" class="seg-btn ${gs.scope === 'all' ? 'on' : ''}" data-graph-scope="all">全部工作项</button>
            </div>` : ''}
          <div class="seg" role="group" aria-label="展示方式">
            <button type="button" class="seg-btn ${gs.view === 'canvas' ? 'on' : ''}" data-graph-view="canvas">图形</button>
            <button type="button" class="seg-btn ${gs.view === 'list' ? 'on' : ''}" data-graph-view="list">关系列表</button>
          </div>
        </div>
        ${gs.mode === 'all' ? `
          <div class="graph-search-bar">
            <label class="field" style="flex:1;margin-bottom:0"><span>查找记录</span>
              <input type="text" data-graph-search placeholder="搜索标题，保留邻近关系并突出命中项" value="${esc(gs.query)}"></label>
            <span class="graph-match-nav">
              <b data-graph-match-count aria-live="polite"></b>
              <button type="button" class="btn tiny" data-graph-prev aria-label="上一个命中">上一个</button>
              <button type="button" class="btn tiny" data-graph-next aria-label="下一个命中">下一个</button>
            </span>
          </div>` : ''}
        ${cycles.length && gs.mode === 'flow' ? `<details class="graph-cycle">
          <summary>循环关系 · ${cycles.length} 条</summary>
          <ol>${cycles.map(c=>`<li>${c.map(k=>esc(data.titles.get(k) || k)).join(' → ')}</li>`).join('')}</ol>
        </details>` : ''}
        <div id="fw-body" data-graph-root style="margin-top:12px"></div>
        <div class="flow-legend">
          ${gs.mode==='all' ? '<span>前置依赖 → 指向先完成的记录</span><span>下一步 → 指向后续记录</span><span>其他 · 不分方向</span>' : `
          <span><i style="background:#b9c1cd"></i>待开始</span>
          <span><i style="background:var(--doing,#2563eb)"></i>进行中</span>
          <span><i style="background:#16a34a"></i>已完成</span>`}
          ${draftPreview ? '<span><i style="background:#d97706"></i>草稿拟变更</span>':''}
        </div>
      </div>`;
    $('.dr-x', inner).onclick = () => requestBack();
    for (const key of ['mode','scope','view']) {
      const attr = 'data-graph-' + key;
      $$('[' + attr + ']',inner).forEach(btn => {
        const value = btn.getAttribute(attr);
        btn.setAttribute('aria-pressed',String(gs[key] === value));
        btn.onclick = () => {
          if (gs[key] === value) return;
          gs[key] = value;
          if (key === 'mode') gs.matchIdx = 0;
          paint();
          $(`[${attr}="${value}"]`,inner)?.focus({preventScroll:true});
        };
      });
    }
    const searchInput = $('[data-graph-search]', inner);
    if (searchInput) {
      searchInput.oninput = e => { gs.query = e.target.value; gs.matchIdx = 0; paintBody(); };
    }
    $('[data-graph-prev]', inner)?.addEventListener('click', () => stepMatch(-1));
    $('[data-graph-next]', inner)?.addEventListener('click', () => stepMatch(1));
    paintBody(data);
  };

  const currentMatches = data => {
    const q = gs.query.trim().toLowerCase();
    if (!q || gs.mode !== 'all') return [];
    return [...data.titles.keys()].filter(k => (data.titles.get(k) || '').toLowerCase().includes(q));
  };

  let matches = [];
  const stepMatch = delta => {
    if (!matches.length) return;
    gs.matchIdx = (gs.matchIdx + delta + matches.length) % matches.length;
    const curKey = matches[gs.matchIdx];
    const box = $('#fw-body',inner);
    $('.is-match-current',box)?.classList.remove('is-match-current');
    $('[data-end][aria-current]',box)?.removeAttribute('aria-current');
    $('[data-graph-match-count]',inner).textContent = `${gs.matchIdx+1} / ${matches.length}`;
    const node = $(`[data-graph-record="${curKey}"], [data-end="${curKey}"]`,box);
    if (gs.view==='list') node?.setAttribute('aria-current','true');
    else node?.classList.add('is-match-current');
    node?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  };

  const openNode = key => {
    if (key.startsWith('pending:')) {
      const tmp = Number(key.split(':')[1]);
      gs.draftPreview?.onEditPending?.(tmp);
      return;
    }
    const rec = recordByKey(key);
    if (!rec) return;
    gs.selectedKey = key;
    openFromSource(level, next => {
      if (key.startsWith('task:')) openTaskDrawer(rec.stageId, rec, { level: next });
      else openBoardRecord(key, next);
    });
  };

  const paintBody = (data=buildGraphDataset(gs, draftPreview)) => {
    const box = $('#fw-body', inner);
    if (!box) return;
    matches = currentMatches(data);
    gs.matchIdx = Math.min(gs.matchIdx,Math.max(0,matches.length-1));
    const counter = $('[data-graph-match-count]', inner);
    for (const btn of $$('[data-graph-prev],[data-graph-next]',inner)) btn.disabled = matches.length < 2;
    if (counter) counter.textContent = matches.length ? `${Math.min(gs.matchIdx + 1, matches.length)} / ${matches.length}` : (gs.query.trim() ? '0 / 0' : '');
    const currentMatchKey = matches.length ? matches[Math.min(gs.matchIdx, matches.length - 1)] : null;

    if (gs.view === 'list') {
      renderGraphRelationList(box, gs, data, openNode, matches, currentMatchKey);
      return;
    }
    if (gs.mode === 'flow') {
      renderFlowCanvas(box, gs, data, currentMatchKey, openNode);
    } else {
      renderAllRelationsCanvas(box, gs, data, matches, currentMatchKey, openNode);
    }
  };

  setDw(level, DW.flowMain);
  setEntryMeta(level, { kind: 'graph', key: 'graph:' + (opts.originTaskId ? 'task:' + opts.originTaskId : 'root'), title: '关系图', sourceCapable: true, width: DW.flowMain });
  showLevel(level);
  OPEN_REFRESH[level] = () => { if (inner.isConnected && inner.querySelector('#fw-body')) paintBody(); };
  paint();
}

function renderGraphRelationList(box, gs, data, openNode, matches, currentMatchKey) {
  const searching = gs.mode === 'all' && !!gs.query.trim();
  const hits = new Set(matches);
  let edges = gs.mode === 'flow' ? data.taskLinks : data.edges;
  if (searching) edges = edges.filter(e => hits.has(e.from) || hits.has(e.to));
  const linked = new Set(edges.flatMap(e => [e.from,e.to]));
  const isolated = matches.filter(key => !linked.has(key));
  const labelOf = e => graphEdgeLabel(e);
  const caption = key => {
    const item = recordByKey(key);
    const meta = item ? RECORDS[key.split(':')[0]].label + ' · ' + relationPath(item) : '待新建';
    return '<small>' + esc(meta) + '</small><span>' + esc(data.titles.get(key) || key) + '</span>';
  };
  box.innerHTML = edges.length || isolated.length ? `<div class="graph-rel-list">${edges.map((e, i) => `
    <div class="graph-rel-row" data-rel-list-row="${i}">
      <button type="button" class="record-jump" data-end="${esc(e.from)}">${caption(e.from)}</button>
      <span class="rel-sentence">${e.type === 'related' ? '—' : '→'} ${esc(labelOf(e))} ${e.type === 'related' ? '—' : '→'}</span>
      <button type="button" class="record-jump" data-end="${esc(e.to)}">${caption(e.to)}</button>
    </div>`).join('')}
    ${isolated.map(key => `<div class="graph-rel-row">
      <button type="button" class="record-jump" data-end="${esc(key)}">${caption(key)}</button>
      <span class="small muted">未关联记录</span>
    </div>`).join('')}</div>` : `<div class="empty-mini">${searching ? '没有找到匹配的记录。' : '当前范围暂无关系。'}</div>`;
  let marked = false;
  $$('[data-end]', box).forEach(btn => {
    const key = btn.dataset.end;
    if (hits.has(key)) btn.classList.add('is-match');
    if (!marked && currentMatchKey === key) {
      btn.setAttribute('aria-current','true');
      marked = true;
    }
    btn.onclick = () => openNode(key);
  });
}

function renderFlowCanvas(box, gs, data, currentMatchKey, openNode) {
  const keys = [...data.taskKeys], links = data.taskLinks;
  if (!keys.length) { box.innerHTML = '<div class="empty-mini">没有可展示的工作项。</div>'; return; }

  const indeg = {}, adj = {}, lvl = {};
  keys.forEach(k => { indeg[k] = 0; adj[k] = []; lvl[k] = 0; });
  links.forEach(l => {
    if (l.draftFlag === 'remove') return;
    adj[l.from].push(l.to);
    indeg[l.to] = (indeg[l.to] || 0) + 1;
  });
  const queue = keys.filter(k => !indeg[k]);
  const done = new Set();
  while (queue.length) {
    const n = queue.shift();
    if (done.has(n)) continue;
    done.add(n);
    adj[n].forEach(t => {
      lvl[t] = Math.max(lvl[t], lvl[n] + 1);
      indeg[t]--;
      if (indeg[t] === 0) queue.push(t);
    });
  }
  const cols = {};
  keys.forEach(k => { (cols[lvl[k]] = cols[lvl[k]] || []).push(k); });
  const colKeys = Object.keys(cols).map(Number).sort((a, b) => a - b);
  const NW = 210, NH = 62, GX = 84, GY = 18, PAD = 16;
  let maxRows = 1;
  colKeys.forEach(k => {
    cols[k].sort((a, b) => String(recordByKey(a)?.dueDate || '9999').localeCompare(String(recordByKey(b)?.dueDate || '9999')));
    maxRows = Math.max(maxRows, cols[k].length);
  });
  const W = PAD * 2 + colKeys.length * NW + Math.max(colKeys.length - 1, 0) * GX;
  const H = PAD * 2 + maxRows * NH + Math.max(maxRows - 1, 0) * GY;
  const pos = {};
  colKeys.forEach((k, ci) => {
    const col = cols[k];
    const colH = col.length * NH + (col.length - 1) * GY;
    const top = PAD + (H - PAD * 2 - colH) / 2;
    col.forEach((key, ri) => { pos[key] = { x: PAD + ci * (NW + GX), y: top + ri * (NH + GY) }; });
  });
  const pairSeen = new Map();
  const paths = links.map(l => {
    const a = pos[l.from], b = pos[l.to];
    if (!a || !b) return '';
    const pk = [l.from, l.to].sort().join('|');
    const n = pairSeen.get(pk) || 0;
    pairSeen.set(pk, n + 1);
    const off = (n % 2 ? -1 : 1) * Math.ceil(n / 2) * 14;
    const x1 = a.x + NW, y1 = a.y + NH / 2, x2 = b.x, y2 = b.y + NH / 2;
    const mx = (x1 + x2) / 2;
    const stroke = l.draftFlag === 'add' ? '#d97706' : l.draftFlag === 'remove' ? '#b91c1c' : 'var(--flow-edge,#8b96a8)';
    const dash = l.draftFlag ? 'stroke-dasharray="5,4"' : '';
    return `<path d="M${x1},${y1} C${mx},${y1 + off} ${mx},${y2 + off} ${x2},${y2}" fill="none" stroke="${stroke}" stroke-width="1.6" ${dash} marker-end="url(#fw-arrow)"/>`;
  }).join('');
  const nodes = keys.map(key => {
    const t = recordByKey(key);
    const p = pos[key];
    const isPend = key.startsWith('pending:');
    const title = data.titles.get(key);
    const matchCls = currentMatchKey === key ? ' is-match-current' : '';
    return `<button type="button" class="flow-node ${t ? esc(t.status) : 'todo'}${key === 'task:' + gs.originTaskId ? ' cur' : ''}${matchCls}${isPend ? ' is-pending' : ''}"
      data-id="${t ? t.id : ''}" data-graph-record="${esc(key)}" style="left:${p.x}px;top:${p.y}px;min-height:${NH}px"
      title="${esc(title)}">
      <span class="fn-t">${esc(title)}</span>
      <span class="fn-m">${isPend ? '待新建 · 点击返回草稿' : (taskPath(t) || '未关联阶段') + ' · ' + (TASK_TEXT[t.status] || '')}</span>
    </button>`;
  }).join('');
  box.innerHTML = `<div class="flow-wrap" tabindex="0" aria-label="工作顺序图，可横向滚动">
    <div class="flow-canvas" style="width:${W}px;height:${H}px">
      <svg class="flow-lines" width="${W}" height="${H}">
        <defs><marker id="fw-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
          <path d="M0,1 L9,5 L0,9 z" fill="var(--flow-edge,#8b96a8)"/></marker></defs>
        ${paths}
      </svg>
      ${nodes}
    </div></div>`;
  const wrap = $('.flow-wrap', box);
  wrap.scrollLeft = gs.scrollLeft || 0;
  wrap.scrollTop = gs.scrollTop || 0;
  wrap.onscroll = () => { gs.scrollLeft = wrap.scrollLeft; gs.scrollTop = wrap.scrollTop; };
  $$('.flow-node', box).forEach(el => { el.onclick = () => openNode(el.dataset.graphRecord); });
}

function renderAllRelationsCanvas(box, gs, data, matches, currentMatchKey, openNode) {
  const { titles, edges } = data;
  const neighbors = new Map([...titles.keys()].map(key => [key, []]));
  edges.forEach(edge => {
    if (!neighbors.has(edge.from) || !neighbors.has(edge.to)) return;
    neighbors.get(edge.from).push(edge);
    neighbors.get(edge.to).push(edge);
  });
  const seen = new Set();
  const clusters = [];
  const isolated = [];
  for (const key of titles.keys()) {
    if (seen.has(key)) continue;
    seen.add(key);
    if (!neighbors.get(key).length) { isolated.push(key); continue; }
    const keys = [key];
    const lines = new Set();
    for (const current of keys) {
      for (const edge of neighbors.get(current)) {
        lines.add(edge);
        const other = edge.from === current ? edge.to : edge.from;
        if (!seen.has(other)) { seen.add(other); keys.push(other); }
      }
    }
    clusters.push({ keys, edges: [...lines] });
  }
  box.replaceChildren();
  const query = gs.query.trim().toLowerCase();
  const matchesFn = key => !query || (titles.get(key) || '').toLowerCase().includes(query);
  const button = key => {
    const node = document.createElement('button');
    node.type = 'button';
    node.className = 'graph-node' + (matches.includes(key) ? ' is-match' : '') + (currentMatchKey === key ? ' is-match-current' : '');
    node.dataset.graphRecord = key;
    const label = document.createElement('small');
    const record = recordByKey(key);
    label.textContent = record ? RECORDS[key.split(':')[0]].label + ' · ' + relationItem(key.split(':')[0],record).status : '待新建';
    const text = document.createElement('span');
    text.textContent = titles.get(key);
    node.title = [titles.get(key),record && relationPath(record)].filter(Boolean).join(' · ');
    node.append(label, text);
    node.onclick = () => openNode(key);
    return node;
  };
  clusters.filter(cluster => !query || cluster.keys.some(matchesFn))
    .forEach(cluster => box.append(drawRelationCluster(cluster, button, titles)));
  const rest = isolated.filter(matchesFn);
  if (rest.length) {
    const section = document.createElement('section');
    section.className = 'graph-isolated';
    const heading = document.createElement('h3');
    heading.textContent = '未关联记录（' + rest.length + '）';
    const list = document.createElement('div');
    list.append(...rest.map(button));
    section.append(heading, list);
    box.append(section);
  }
  if (!box.childElementCount) box.textContent = query ? '没有找到匹配的记录' : '暂无记录';
}

function openFlowDrawer(level, taskId, draftPreview) {
  openRelationGraph(level, { mode: 'flow', originTaskId: taskId || null, draftPreview });
}

/* ============ 进展与通用记录入口 ============ */
const RECORDS = {
  task: { list: 'tasks', label: '工作项' },
  risk: { list: 'risks', label: '风险项' },
  agenda: { list: 'agenda', label: '事项' }
};
const recordKey = (type, id) => type + ':' + id;

function recordByKey(key, data = DB) {
  const [type, id] = String(key).split(':');
  if (!Object.hasOwn(RECORDS, type) || key !== recordKey(type, Number(id))) return null;
  const table = RECORDS[type].list;
  return (data === DB ? byId(table, Number(id)) : data[table].find(record => record.id === Number(id))) || null;
}

function recordTitle(key, record = recordByKey(key)) {
  return key.startsWith('risk:') ? riskTitle(record) : (record.title || '未命名');
}

/* 从进展生成记录时，回写一条 progress 关系，让原进展下列出关联项。 */
function linkSourceProgress(newKey, source, data = DB) {
  if (!source || !recordByKey(source.record, data)) return;
  const owner = recordByKey(source.record, data);
  if (!(owner.progress || []).some(item => item.id === source.progressId)) return;
  const links = data.recordLinks ||= [];
  upsertRelation(links, { from: source.record, to: newKey, type: 'progress', progressId: source.progressId });
}

function recordChild(level, open) {
  const curEntry = NAV_PATH[level];
  const scroll = curEntry ? $('.dr-scroll', curEntry.host)?.scrollTop : 0;
  if (curEntry) {
    curEntry.savedScroll = scroll || 0;
    curEntry.lastFocus = document.activeElement;
  }
  const fromDirty = !!(curEntry?.draftApi?.isDirty?.());
  open(level + 1);
  const child = NAV_PATH[level + 1];
  if (fromDirty && child && !child.isNew && ['task', 'risk', 'agenda'].includes(child.kind)) {
    child.readOnlyFrom = level;
    mountWorkspace();
  }
}

function openFromSource(sourceLevel, openFn) {
  // 不要在来源列表切换主记录时静默丢弃二级选择页或新建子表单。
  if (NAV_PATH.slice(sourceLevel+2).some(e=>e.draftApi?.isDirty?.())) {
    toast('请先处理当前草稿，再切换记录。', true);
    return;
  }
  const detail = NAV_PATH[sourceLevel + 1];
  const switchNow = () => {
    while (NAV_PATH.length > sourceLevel + 1) {
      discardDrawer(NAV_PATH.pop());
      OPEN_REFRESH.pop();
      DRAWER_BACK.pop();
    }
    openFn(sourceLevel + 1);
  };
  if (detail?.draftApi?.isDirty?.()) {
    openLeaveDialog(detail, 'switch', switchNow);
    return;
  }
  switchNow();
}

let leaveDialogReturnFocus = null;
function openLeaveDialog(entry, intent, proceed, onCancel) {
  const dialog = $('#leave-dialog');
  const api = entry.draftApi;
  const summary = api?.summary?.() || '字段修改';
  const isSwitch = intent === 'switch';
  leaveDialogReturnFocus = entry.host.contains(document.activeElement) ? document.activeElement
    : entry.lastFocus?.isConnected ? entry.lastFocus : document.activeElement;
  dialog.innerHTML = `
    <h2 id="leave-dialog-title">${api?.requireChoice ? '放弃本次关联操作？' : `保存对『${esc(entry.title || '当前记录')}』的修改？`}</h2>
    <p class="leave-summary">${api?.requireChoice ? '若要保留这次选择或填写的内容，请继续编辑，然后点击关系类型确认。' : `本次未保存：${esc(summary)}`}</p>
    <div class="leave-actions">
      <button type="button" class="btn ghost" data-leave-stay>继续编辑</button>
      <button type="button" class="btn" data-leave-discard>放弃修改</button>
      ${api?.requireChoice ? '' : `<button type="button" class="btn primary" data-leave-save>${isSwitch ? '保存并切换' : '保存并返回'}</button>`}
    </div>`;
  const restore = () => {
    dialog.close();
    if (leaveDialogReturnFocus && leaveDialogReturnFocus.isConnected) leaveDialogReturnFocus.focus({ preventScroll: true });
    onCancel?.();
  };
  $('[data-leave-stay]', dialog).onclick = restore;
  dialog.oncancel = e => { e.preventDefault(); restore(); };
  $('[data-leave-discard]', dialog).onclick = () => {
    dialog.close();
    api?.discard?.();
    proceed();
  };
  const saveAction = $('[data-leave-save]', dialog);
  if (saveAction) saveAction.onclick = async () => {
    if (!api?.save) { dialog.close(); proceed(); return; }
    const ok = await api.save({ close: false });
    if (!ok) {
      dialog.close();
      if (entry.readOnlyFrom != null) {
        while (NAV_PATH.length > entry.readOnlyFrom + 1) discardDrawer(NAV_PATH.pop());
        mountWorkspace();
      }
      // 原生模态窗内执行校验时，底层表单还处于 inert，关闭后才能真正聚焦。
      entry.host.querySelector('[aria-invalid="true"]')?.focus();
      onCancel?.();
      return;
    }
    dialog.close();
    proceed();
  };
  dialog.showModal();
  $('[data-leave-stay]', dialog).focus();
}

window.__draftLeaveGuard = (entry, proceed, onCancel) => {
  const closingAll = entry === NAV_PATH[0];
  if (!closingAll) {
    if (entry?.draftApi?.isDirty?.()) {
      openLeaveDialog(entry, 'back', proceed, onCancel);
      return true;
    }
    return false;
  }
  const dirtyEntry = [...NAV_PATH].reverse().find(e => e.draftApi?.isDirty?.());
  if (!dirtyEntry) return false;
  openLeaveDialog(dirtyEntry, 'back', proceed, onCancel);
  return true;
};

window.addEventListener('beforeunload', e => {
  if (boardBusy || window.hasUnsavedDraft()) {
    e.preventDefault();
    e.returnValue = '';
  }
});

function locateProgressInHost(host, progressId) {
  if (!host || !progressId) return;
  $('[data-rel-progress]',host)?.dispatchEvent(new CustomEvent('reveal-progress',{detail:progressId}));
  const entry = $$('[data-rel-entry], [data-progress-id]', host).find(item =>
    item.dataset.relEntry === String(progressId) || item.dataset.progressId === String(progressId));
  if (!entry) return;
  let parent = entry.parentElement;
  while (parent && parent !== host) {
    if (parent.tagName === 'DETAILS') parent.open = true;
    if (parent.hasAttribute('data-progress-older') || parent.hasAttribute('data-collapsed')) {
      parent.hidden = false;
      const toggle = host.querySelector(`[data-progress-toggle="${parent.id}"]`);
      if (toggle) toggle.setAttribute('aria-expanded', 'true');
    }
    parent = parent.parentElement;
  }
  $$('.progress-target', host).forEach(el => el.classList.remove('progress-target'));
  entry.classList.add('progress-target');
  entry.tabIndex = -1;
  requestAnimationFrame(() => {
    entry.focus({ preventScroll: true });
    ensureFocusedFieldVisible(entry);
  });
}

function openBoardRecord(key, level, progressId) {
  const record = recordByKey(key);
  if (!record) return;
  const existingIdx = NAV_PATH.findIndex(e => e.key === key);
  if (existingIdx >= 0) {
    const reused = NAV_PATH[existingIdx];
    if (NAV_PATH.slice(existingIdx + 1).some(entry => entry.draftApi?.isDirty?.())) {
      toast('请先保存或放弃当前草稿，再返回此记录。', true);
      return;
    }
    returnToLevel(existingIdx);
    if (progressId) requestAnimationFrame(() => locateProgressInHost(reused.host, progressId));
    return;
  }
  const targetLevel = NAV_PATH.length ? Math.max(level, NAV_PATH.length) : 0;
  if (key.startsWith('task:')) openTaskDrawer(record.stageId, record, { level: targetLevel });
  else if (key.startsWith('risk:')) openRiskDrawer(record.id, targetLevel);
  else openAgendaDrawer(record.id, targetLevel);
  if (progressId) {
    const entry = ensureEntry(targetLevel);
    requestAnimationFrame(() => locateProgressInHost(entry.host, progressId));
  }
}

function sourceProgressHtml(source) {
  if (!source) return '';
  const record = recordByKey(source.record);
  const progress = record?.progress?.find(item => item.id === source.progressId);
  if (!progress) return '<div class="small muted">来源进展已移除</div>';
  return '<button type="button" class="btn tiny" data-progress-source>来源进展 · ' +
    esc(fmtFull(progress.date) + ' · ' + mdText(recordTitle(source.record, record))) + '</button>';
}



function openPendingFromProgress(level, sourceKey, entry, type, draft, onDone, suggestion) {
  const prefill=suggestion?{title:suggestion.title,[type==='risk'?'desc':'detail']:suggestion.body}:{};
  const record = sourceKey ? recordByKey(sourceKey) : null;
  const stage = record ? getStage(record.stageId) : null;
  const sourceProgress = sourceKey ? { record: sourceKey, progressId: entry.id } : null;
  recordChild(level, next => {
    const deferSave = payload => {
      const tmp = ++draft.seq;
      draft.pendingRecords.push({ tmp, type: ['report','communicate','decide'].includes(type) ? 'agenda' : type, title: payload.title || '', payload });
      if (!sourceKey) entry.links.push({pendingId:tmp,derived:true});
      if (sourceProgress) draft.progressSourceLinks = [...(draft.progressSourceLinks || []), { tmp, sourceProgress }];
      onDone?.();
    };
    if (type === 'task') openTaskDrawer(stage?.id ?? null, null, { level: next, deferSave, sourceProgress, prefill, detail: entry.body });
    else if (type === 'risk') openRiskDrawer(null, next, { deferSave, sourceProgress, prefill, desc: entry.body, stageId: stage?.id, moduleId: stage?.moduleId });
    else openAgendaDrawer(null, next, { deferSave, sourceProgress, prefill, detail: entry.body, type, stageId:stage?.id, moduleId:stage?.moduleId });
  });
}


function openDraftRelationPicker(level,key,record,draft,onDone) {
  showRelationComposer(level,key,record,draft,onDone);
}
/* 三类记录的关联统一本地暂存。选择器和子表单只编辑草稿，始终由父记录一次提交。 */


function relationPath(row) {
  const stage = getStage(row.stageId);
  const module = getModule(stage?.moduleId || row.moduleId);
  return [module && mdText(module.name), stage && mdText(stageName(stage))].filter(Boolean).join(' · ') || '未归类';
}

function relationItem(type, record) {
  const key = recordKey(type, record.id);
  const title = mdText(recordTitle(key, record));
  const status = (type === 'task' ? TASK_TEXT : type === 'risk' ? RISK_STATUS : AGENDA_STATUS)[record.status];
  const meta = [relationPath(record), type === 'agenda' && AGENDA_TYPE[record.type], mdText(record.owner || '')]
    .filter(Boolean).join(' · ');
  return {key, type, title, status, meta, stageId:record.stageId, moduleId:getStage(record.stageId)?.moduleId || record.moduleId,
    search:[title,meta,record.detail,record.desc,status].filter(Boolean).join(' ').toLowerCase()};
}

const RELATION_DIRECTION = '前置：所选先做；下一步：当前先做；其他：不分先后。';
function showRelationComposer(level, key, record, draft, onDone) {
  const source = record || recordByKey(key) || {};
  const selfTitle = mdText(recordTitle(key, source)) || '当前记录';
  const sourceModule = getStage(source.stageId)?.moduleId || source.moduleId;
  const linked = new Map(), signatures = new Set();
  for (const edge of draft.edges) {
    if (edge.removed) continue;
    signatures.add(relationSignature(edge));
    const other = edge.from === key ? edge.to : edge.from;
    const labels = linked.get(other) || [];
    labels.push((edge.from === key ? RELATION_TEXT : REVERSE_RELATION)[edge.type]);
    linked.set(other, labels);
  }

  recordChild(level, n => {
    const entry = ensureEntry(n);
    const inner = $(LEVELS[n].inner);
    const state = {tab:'task', selected:new Map(), all:new Map(), count:25, manualFilter:false};
    const kinds = ['depends','next','related'];
    const duplicate = (other,type) => signatures.has(relationSignature({from:key,to:other,type}));
    const complete = other => kinds.every(type=>duplicate(other,type));
    const hints = {depends:'当前记录依赖所选记录，所选记录应先完成。', next:'当前记录之后，继续处理所选记录。', related:'双向关联，不限定先后顺序。'};
    const typeName = type => type === 'risk' ? '风险项' : RECORDS[type].label;
    const buttons = (items, attr) => items.map(([id, label]) =>
      `<button type="button" class="seg-btn" data-${attr}="${id}">${esc(label)}</button>`).join('');
    inner.innerHTML = `
      <div class="dr-scroll link-picker">
        <div class="link-tabs">
          <div class="seg" role="group" aria-label="记录类型">
            ${buttons(Object.keys(RECORDS).map(t=>[t,typeName(t)]),'pk-tab')}
          </div>
          <button type="button" class="btn tiny" data-pk-full-form></button>
        </div>
        <div class="filter-bar cols-2">
          <input type="text" class="span-all" id="pk-q" aria-label="搜索已有记录" placeholder="搜索已有记录的标题、内容或经办人">
          <select aria-label="按模块筛选" data-fk="moduleId"><option value="all">全部模块</option>
            ${moduleOptionList().map(([id,name])=>`<option value="${id}">${esc(name)}</option>`).join('')}</select>
          <select aria-label="按阶段筛选" data-fk="stageId"></select>
        </div>
        <div class="link-picked" data-picked hidden></div>
        <div class="link-results"><span class="small muted" data-hit-count></span>
          <button type="button" class="btn tiny ghost" data-reset-filter>重置筛选</button></div>
        <div id="pk-list"></div>
        <button type="button" class="btn tiny ghost" data-pk-more hidden>显示更多</button>
      </div>
      <footer class="dr-footer controls link-confirm">
        <span class="small muted" data-rel-hint id="link-hint" aria-live="polite"></span>
        <button type="button" class="btn ghost" id="pk-cancel" data-ws-pk-cancel>取消</button>
        <div class="link-actions" role="group" aria-label="关联方式" aria-describedby="link-hint">
          ${kinds.map(kind=>`<button type="button" class="btn" data-rel-kind="${kind}" disabled>${RELATION_TEXT[kind]}</button>`).join('')}
        </div>
      </footer>`;
    const find = sel => $(sel, inner);
    const search = find('#pk-q'), module = find('[data-fk="moduleId"]'), stage = find('[data-fk="stageId"]');
    const list = find('#pk-list'), picked = find('[data-picked]'), add = find('[data-pk-full-form]');
    const stages = () => {
      const opts = stageOptionList(module.value === 'all' ? null : Number(module.value));
      stage.innerHTML = '<option value="all">全部阶段</option>' + opts.map(([id,name])=>
        `<option value="${id}">${esc(name)}</option>`).join('');
    };
    const reasons = () => {
      const keys = [...state.selected.keys()];
      return Object.fromEntries(kinds.map(kind => {
        const count = keys.filter(other=>duplicate(other,kind)).length;
        return [kind, count ? `${count} 条已有「${RELATION_TEXT[kind]}」` : ''];
      }));
    };
    const selection = () => {
      const total = state.selected.size;
      picked.hidden = !total;
      picked.innerHTML = [...state.selected.values()].map(item =>
        `<button type="button" data-remove-picked="${esc(item.key)}" aria-label="移除${typeName(item.type)}：${esc(mdText(item.title))}" title="移除：${esc(mdText(item.title))}">
          <span>${typeName(item.type)} · ${esc(item.title)}</span> ×</button>`).join('');
      const blocked = reasons();
      const conflicts = Object.values(blocked).filter(Boolean);
      const hint = find('[data-rel-hint]');
      hint.classList.toggle('has-conflict', conflicts.length>0);
      state.outsideCount = total - $$('[data-pk-check]:checked',list).length;
      hint.textContent = !total ? ''
        : `已选 ${total} 条，当前列表外 ${state.outsideCount} 条。${RELATION_DIRECTION}` +
          (conflicts.length ? conflicts.join('，')+'。可移除重复项。' : '随主记录保存。');
      for (const btn of $$('[data-rel-kind]',inner)) {
        const kind = btn.dataset.relKind;
        btn.disabled = !total || !!blocked[kind];
        btn.title = blocked[kind] || hints[kind];
      }
    };
    const paint = (reset=true) => {
      if (reset) state.count = 25;
      const query = search.value.trim().toLowerCase();
      if (!state.all.has(state.tab)) {
        const items = DB[RECORDS[state.tab].list]
          .filter(obj=>recordKey(state.tab,obj.id) !== key)
          .map(obj=>relationItem(state.tab,obj));
        const rank = item => item.stageId && item.stageId === source.stageId ? 0 : item.moduleId && item.moduleId === sourceModule ? 1 : 2;
        items.sort((a,b)=>rank(a)-rank(b));
        state.all.set(state.tab, items);
      }
      const filtered = state.all.get(state.tab).filter(item =>
        (module.value==='all'||String(item.moduleId)===module.value) &&
        (stage.value==='all'||String(item.stageId)===stage.value) && (!query || item.search.includes(query)));
      find('[data-hit-count]').textContent = `已有${typeName(state.tab)} · ${filtered.length} 条`;
      list.innerHTML = filtered.slice(0,state.count).map(item => {
        const labels = linked.get(item.key);
        return `<label class="pk-item" data-pk-key="${item.key}">
          <input type="checkbox" data-pk-check="${item.key}" ${complete(item.key)?'disabled':''} ${state.selected.has(item.key)?'checked':''}>
          <span class="pk-main"><span class="pk-t" title="${esc(mdText(item.title))}">${mdInline(item.title)}</span>
          <span class="pk-m" title="${esc(item.meta)}">${esc(item.meta)}</span></span>
          <span class="mini-note">${labels?'已关联 · '+esc(labels.join('、')):esc(item.status)}</span>
        </label>`;
      }).join('') || `<div class="empty-mini">没有匹配的${typeName(state.tab)}。可调整筛选或新建。</div>`;
      const more = find('[data-pk-more]');
      more.hidden = filtered.length <= state.count;
      more.textContent = `显示更多（剩余 ${Math.max(0,filtered.length-state.count)} 条）`;
      selection();
    };
    const activate = () => {
      for (const el of $$('[data-pk-tab]',inner)) {
        const on = el.dataset.pkTab === state.tab;
        el.classList.toggle('on',on);
        el.setAttribute('aria-pressed',String(on));
      }
      add.textContent = '＋ 新建' + typeName(state.tab);
      if (!state.manualFilter) {
        module.value = state.tab==='task' && sourceModule ? String(sourceModule) : 'all';
        stages();
      }
      paint();
    };
    $$('[data-pk-tab]',inner).forEach(el=>el.onclick=()=>{ state.tab=el.dataset.pkTab; activate(); });
    find('[data-reset-filter]').onclick = () => {
      state.manualFilter=true; search.value=''; module.value='all'; stages(); paint();
    };
    find('[data-pk-more]').onclick = () => {
      const start = list.children.length;
      state.count+=25;
      paint(false);
      const added = $$('[data-pk-check]',list).slice(start).find(input=>!input.disabled);
      (added || (find('[data-pk-more]').hidden ? search : find('[data-pk-more]'))).focus();
    };
    module.onchange = () => { state.manualFilter=true; stages(); paint(); };
    stage.onchange = () => { state.manualFilter=true; paint(); };
    search.oninput = () => paint();
    list.onchange = e => {
      const input = e.target.closest('[data-pk-check]');
      if (!input || input.disabled) return;
      const itemKey = input.dataset.pkCheck;
      const item = state.all.get(state.tab).find(x=>x.key===itemKey);
      if (!item || itemKey===key || complete(itemKey)) return;
      if (input.checked) state.selected.set(itemKey,item); else state.selected.delete(itemKey);
      selection();
    };
    picked.onclick = e => {
      const btn=e.target.closest('[data-remove-picked]');
      if (!btn) return;
      const index = [...picked.children].indexOf(btn);
      const other = btn.dataset.removePicked;
      state.selected.delete(other);
      paint(false);
      const adjacent = picked.children[index] || picked.lastElementChild;
      (adjacent || find(`[data-pk-check="${other}"]:not(:disabled)`) || search).focus();
    };
    const apply = kind => {
      if (!kinds.includes(kind) || !state.selected.size || reasons()[kind]) return false;
      for (const item of state.selected.values()) {
        let other = item.key, pendingId = null;
        if (item.payload) {
          pendingId = ++draft.seq;
          draft.pendingRecords.push({tmp:pendingId,type:item.type,title:item.title,payload:item.payload});
          other = 'pending:'+pendingId;
        }
        draft.edges.push({from:key,to:other,type:kind,pendingId,ref:null,notes:[],removed:false});
      }
      state.selected.clear();
      onDone?.();
      closeLevel(n);
      return true;
    };
    add.onclick = () => {
      const type = state.tab;
      const sid = Number(stage.value) || (module.value==='all' || Number(module.value)===sourceModule ? source.stageId : null);
      const prefill = {stageId:sid||null,moduleId:getStage(sid)?.moduleId || Number(module.value) || sourceModule || null};
      if (search.value.trim()) prefill.title = search.value.trim();
      recordChild(n, sub => {
        // 子表单与已勾选的现有记录共享同一种关系；未选择类型时不创建任何记录。
        const deferSave = (payload,kind) => {
          const tmp = 'new:'+type;
          state.selected.set(tmp, {key:tmp,type,title:mdText(recordTitle(recordKey(type,'new'),payload)),payload});
          if (apply(kind)) return true;
          state.selected.delete(tmp);
          return false;
        };
        const options = {deferSave,prefill,linkSourceKey:key,linkDisabled:reasons(),linkSelectedCount:state.selected.size,linkOutsideCount:state.outsideCount};
        if (type==='task') openTaskDrawer(sid||null,null,{level:sub,...options});
        else if (type==='risk') openRiskDrawer(null,sub,options);
        else openAgendaDrawer(null,sub,options);
      });
    };
    entry.draftApi = {
      requireChoice:true,
      isDirty:()=>state.selected.size>0,
      summary:()=>state.selected.size+' 条待关联记录',
      discard:()=>state.selected.clear()
    };
    $$('[data-rel-kind]',inner).forEach(btn=>btn.onclick=()=>apply(btn.dataset.relKind));
    find('#pk-cancel').onclick = () => { state.selected.clear(); closeLevel(n); };
    setEntryMeta(n,{kind:'picker',key:null,title:'关联记录',width:DW.picker,
      compactHeader:{record:selfTitle,action:'关联记录'}});
    activate();
    showLevel(n);
  });
}

/* ============ 跨记录关联 ============ */
const RELATION_TEXT = {
  related: '其他', depends: '前置依赖', next: '下一步', progress: '进展引用'
};
const REVERSE_RELATION = {
  related: '其他', depends: '被依赖', next: '上一步', progress: '关联进展'
};

function graphEdgeLabel(edge) {
  let text = RELATION_TEXT[edge.type] || edge.type;
  if (edge.type === 'progress' && edge.progressId) {
    const date = recordByKey(edge.from)?.progress?.find(p => p.id === edge.progressId)?.date;
    if (date) text += ' · ' + date;
  }
  if (edge.draftFlag === 'add') text += ' · 拟新增';
  else if (edge.draftFlag === 'remove') text += ' · 拟解除';
  return text;
}

function recordRelations(data = DB) {
  if (data === DB && boardView().relations) return view.relations;
  const edges = [];
  const bySig = new Map();
  const manual = data.recordLinks || [];
  const add = (from, to, type, origin, recordLink) => {
    if (from === to || !recordByKey(from, data) || !recordByKey(to, data)) return null;
    const signature = relationSignature({ from, to, type, progressId: recordLink?.progressId });
    if (bySig.has(signature)) return bySig.get(signature);
    const entry = { from, to, type, progressId: recordLink?.progressId || null, origin, recordLink };
    bySig.set(signature, entry);
    edges.push(entry);
    return entry;
  };
  manual.forEach(edge => add(edge.from, edge.to, edge.type,
    edge.notes && edge.notes.length ? 'migrated' : 'manual', edge));
  // 风险归属在「归属」区单独呈现，不重复生成一条「其他相关」。
  data.agenda.forEach(item => {
    const from = recordKey('agenda', item.id);
    const attach = (to, field) => {
      const entry = add(from, to, 'related', 'legacy', null);
      if (entry) entry.legacyAgenda = { id: item.id, field };
    };
    (item.taskIds || []).forEach(id => attach(recordKey('task', id), 'taskIds'));
    (item.riskIds || []).forEach(id => attach(recordKey('risk', id), 'riskIds'));
  });
  if (data === DB) boardView().relations = edges;
  return edges;
}

// 关联标题检索按端点索引，避免为每条事项重建全项目关系。
function edgesFor(key) {
  const index = boardView();
  if (!index.edgesFor) {
    index.edgesFor = new Map();
    for (const edge of recordRelations()) {
      for (const endpoint of [edge.from, edge.to]) {
        if (!index.edgesFor.has(endpoint)) index.edgesFor.set(endpoint, []);
        index.edgesFor.get(endpoint).push(edge);
      }
    }
  }
  return index.edgesFor.get(key) || [];
}

function taskAlerts(task, today = todayIso()) {
  const done = task.status === 'done';
  const overdue = !done && task.dueDate && task.dueDate < today;
  const shouldStart = task.status === 'todo' && task.planStart && task.planStart <= today;
  const pending = !done && (task.sourceProgress || task.needInfo) && (!task.owner || !task.dueDate);
  // UTC 仅用于计算两个本地日历日期的天数，避免夏令时影响。
  const lateDays = overdue ? (Date.parse(today) - Date.parse(task.dueDate)) / DAY : 0;
  return { lateDays, shouldStart, pending };
}

function taskAlertLabels(task, today) {
  const alerts = taskAlerts(task, today);
  return [
    alerts.lateDays && '已逾期 ' + alerts.lateDays + ' 天',
    alerts.shouldStart && '应开工',
    alerts.pending && '待补信息'
  ].filter(Boolean);
}

function taskAlertHtml(task, today) {
  return taskAlertLabels(task, today).map(label =>
    '<span class="task-alert' + (label === '待补信息' ? ' pending' : '') + '">' + esc(label) + '</span>').join('');
}

function taskScheduleText(task, today = todayIso()) {
  if (task.status === 'done' || !task.planStart) return '';
  if (task.dueDate && task.dueDate < today) return '';
  // 待开始且已到开工日时，保留“应开工”提醒，不再并列“计划进行中”。
  if (task.status === 'todo' && task.planStart <= today) return '';
  return today < task.planStart ? '计划未开始' : '计划进行中';
}

function taskScheduleHtml(task, today) {
  const text = taskScheduleText(task, today);
  return text ? '<span class="task-plan">' + text + '</span>' : '';
}

function renderMessageCount() {
  const today = todayIso();
  let count = 0;
  for (const task of DB.tasks) {
    if (!visibleOnHome(task)) continue;
    const a = taskAlerts(task, today);
    if (a.lateDays || a.shouldStart || a.pending) count++;
  }
  $('#board-message-count').textContent = count || '';
  $('#board-messages').title = '角标按工作项去重，不含风险或已发送邮件';
  $('#board-messages').setAttribute('aria-label', `工作项提醒，${count} 项`);
}

const msgState = { filter: 'all', undo: null };

function collectMessageItems() {
  return DB.tasks.filter(visibleOnHome).map(task => ({ task, alerts: taskAlerts(task) }))
    .filter(x => x.alerts.lateDays || x.alerts.shouldStart || x.alerts.pending)
    .sort((a, b) => b.alerts.lateDays - a.alerts.lateDays ||
      String(a.task.planStart || '9999-12-31').localeCompare(String(b.task.planStart || '9999-12-31')) ||
      a.task.id - b.task.id);
}

function openBoardMessages() {
  const level = resolveOpenLevel(0);
  const inner = $(LEVELS[level].inner);
  const paint = () => {
    const items = collectMessageItems();
    const counts = {
      all: items.length,
      late: items.filter(x => x.alerts.lateDays).length,
      start: items.filter(x => x.alerts.shouldStart).length,
      pending: items.filter(x => x.alerts.pending).length
    };
    const shown = items.filter(x => msgState.filter === 'all' ||
      (msgState.filter === 'late' && x.alerts.lateDays) ||
      (msgState.filter === 'start' && x.alerts.shouldStart) ||
      (msgState.filter === 'pending' && x.alerts.pending));
    const hasDraft = window.hasUnsavedDraft();
    inner.innerHTML = `
      <div class="dr-scroll">
      <div class="dr-head">
        <div><h2 id="ws-title">工作项提醒 · ${items.length} 项</h2></div>
        <button class="dr-x" type="button" aria-label="关闭">×</button>
      </div>
      ${msgState.undo ? `<div class="undo-bar" role="status">已将「${esc(msgState.undo.title)}」标记为进行中 <button type="button" class="btn tiny" data-msg-undo>撤销</button></div>` : ''}
      <div class="dr-sect tight" data-ws-messages>
        <div class="seg" role="group" aria-label="消息筛选" style="margin-bottom:12px">
          ${[['all', '全部'], ['late', '已逾期'], ['start', '应开工'], ['pending', '待补信息']].map(([k, label]) =>
            `<button type="button" class="seg-btn ${msgState.filter === k ? 'on' : ''}" data-msg-filter="${k}" aria-pressed="${msgState.filter === k}">${label} ${counts[k]}</button>`).join('')}
        </div>
        <div data-msg-list>
          ${shown.length ? shown.map(({ task, alerts }) => {
            const reasons = taskAlertLabels(task);
            const sub = [
              alerts.shouldStart ? '计划开始 ' + fmtFull(task.planStart) : '',
              alerts.pending ? [!task.owner && '经办人未定', !task.dueDate && '计划完成日期未定'].filter(Boolean).join(' · ') : '',
              taskPath(task), task.owner ? mdText(task.owner) : ''
            ].filter(Boolean).join(' · ');
            return `<div class="msg-row" data-msg-row="task:${task.id}" data-message-task="${task.id}" data-msg-open="${task.id}">
              <div class="msg-main">
                <span class="record-jump msg-title">${mdInline(task.title)}</span>
                <div class="task-alerts">${reasons.map(r => `<span class="task-alert${r === '待补信息' ? ' pending' : ''}">${esc(r)}</span>`).join('')}</div>
                <div class="small muted">${esc(sub)}</div>
              </div>
              <div class="controls msg-actions">
                ${task.status === 'todo' && alerts.shouldStart ? `<button type="button" class="btn tiny primary" data-msg-start="task:${task.id}" ${hasDraft ? 'disabled title="请先处理未保存草稿"' : ''}>开始工作</button>` : ''}
                ${alerts.pending ? `<button type="button" class="btn tiny" data-msg-fill="task:${task.id}">补信息</button>` : ''}
              </div>
            </div>`;
          }).join('') : '<div class="empty-mini">当前筛选下没有提醒。</div>'}
        </div>
      </div>
      </div>`;
    $('.dr-x', inner).onclick = () => closeLevel(level);
    $$('[data-msg-filter]', inner).forEach(btn => {
      btn.onclick = () => { msgState.filter = btn.dataset.msgFilter; paint(); };
    });
    $('[data-msg-undo]', inner)?.addEventListener('click', async () => {
      const u = msgState.undo;
      if (!u) return;
      const next = clone(DB);
      const t = next.tasks.find(x => x.id === u.id);
      if (t) t.status = u.prevStatus;
      if (!(await commitCandidate(next)).ok) return;
      msgState.undo = null;
      paint();
      toast('已撤销开工');
    });
    $$('[data-msg-start]', inner).forEach(btn => {
      btn.onclick = async () => {
        if (window.hasUnsavedDraft()) { toast('请先保存或放弃当前未保存修改', true); return; }
        const id = Number(btn.dataset.msgStart.split(':')[1]);
        const next = clone(DB);
        const t = next.tasks.find(x => x.id === id);
        if (!t || t.status !== 'todo') return;
        t.status = 'doing';
        if (!(await commitCandidate(next)).ok) return;
        msgState.undo = { id, prevStatus: 'todo', title: mdText(t.title) };
        paint();
        toast('已开始工作');
      };
    });
    $$('[data-msg-fill]', inner).forEach(btn => {
      btn.onclick = () => {
        const id = Number(btn.dataset.msgFill.split(':')[1]);
        const task = getTask(id);
        if (!task) return;
        openFromSource(0, next => {
          openTaskDrawer(task.stageId, task, { level: next });
          NAV_PATH[next].pendingFocus = () => {
            const target = !task.owner ? $('#tk-owner') : $('#tk-due');
            if (target) { target.focus(); target.scrollIntoView({ block: 'center' }); }
          };
          mountWorkspace();
        });
      };
    });
    $$('[data-msg-open]', inner).forEach(row => {
      row.onclick = event => {
        if (event.target.closest('.msg-actions, button')) return;
        openFromSource(0, next => openBoardRecord(recordKey('task', Number(row.dataset.msgOpen)), next));
      };
    });
  };
  setDw(level, DW.task);
  setEntryMeta(level, { kind: 'messages', key: 'messages', title: '工作项提醒', sourceCapable: true, width: DW.task });
  paint();
  showLevel(level);
  OPEN_REFRESH[level] = paint;
}

function mergedDraftRelations(key, draft) {
  const groups = new Map();
  const add = edge => {
    if (edge.removed) return;
    const other = edge.from === key ? edge.to : edge.from;
    if (!groups.has(other)) groups.set(other, {other,types:[],notes:new Set(),
      pending:draft.pendingRecords.find(p=>'pending:'+p.tmp===other)});
    const group=groups.get(other);
    group.types.push(edge);
    (edge.notes || []).forEach(note => group.notes.add(note));
  };
  draft.edges.forEach(add);
  draft.incoming.filter(item=>!item.removed).forEach(item=>add(item.ref));
  return [...groups.values()];
}

function paintRecordRelations(section, key, level, draft, onChange, currentRecord) {
  const box = $('[data-record-relations]',section);
  if (!box || !draft) return;
  const groups = mergedDraftRelations(key, draft);
  const count = $('[data-rel-count]',section);
  if (count) count.textContent = String(groups.length);
  const title = g => g.pending ? pendingTitleOf(g.pending) : mdText(recordTitle(g.other));
  box.innerHTML = groups.length ? groups.map((g,i)=>{
    const type = g.pending?.type || g.other.split(':')[0];
    const row = g.pending?.payload || recordByKey(g.other);
    const item = relationItem(type,row);
    const tags = g.types.map((edge,ti)=>{
      const label = (edge.from === key ? RELATION_TEXT : REVERSE_RELATION)[edge.type];
      if (edge.completion || edge.type === 'progress') return `<span class="tag">${edge.completion?'事项补录':esc(label)}</span>`;
      return `<button class="rel-tag rel-tag-${edge.type}" type="button" data-rel-edge="${i}:${ti}"
        title="编辑关联" aria-label="编辑与${esc(title(g))}的关联：${esc(label)}">${esc(label)} <span aria-hidden="true">▾</span></button>`;
    }).join('');
    return `<div class="record-link rel-row" data-ag-task-row="${esc(g.other)}">
      <button class="record-jump" type="button" ${g.pending?`data-pend-edit="${g.pending.tmp}"`:`data-open-record="${esc(g.other)}"`}>
        <span class="pk-main">
          <span class="pk-t" title="${esc(title(g))}">${esc(title(g))}</span>
          <span class="pk-m">${g.pending?'待新建 · ':''}${esc(type==='risk'?'风险项':RECORDS[type].label)} · ${esc(item.meta)} · ${esc(item.status)}</span>
        </span>
      </button><span class="rel-tags">${tags}</span>
    </div>` + [...g.notes].map(note=>`<div class="small muted rel-note">${esc(note)}</div>`).join('');
  }).join('') : '<div class="link-empty small muted">可关联已有记录，或新建记录并关联。</div>';

  const changed = () => onChange ? onChange() : paintRecordRelations(section,key,level,draft,null,currentRecord);
  box.onclick = event => {
    const jump = event.target.closest('[data-open-record]');
    if (jump) {
      const k=jump.dataset.openRecord;
      const progressId=groups.find(g=>g.other===k)?.types.find(edge=>edge.type==='progress')?.progressId;
      recordChild(level,n=>openBoardRecord(k,n,progressId));
      return;
    }
    const pending = event.target.closest('[data-pend-edit]');
    if (pending) {
      const item = draft.pendingRecords.find(p=>p.tmp === Number(pending.dataset.pendEdit));
      if (item) openPendingRecordEdit(level,item,changed);
      return;
    }
    const tag = event.target.closest('[data-rel-edge]');
    if (!tag) return;
    const [i,ti] = tag.dataset.relEdge.split(':').map(Number);
    const g = groups[i], edge = g.types[ti];
    const record = (typeof currentRecord==='function' ? currentRecord() : currentRecord) || recordByKey(key) || {};
    editRecordRelation(key, edge, draft, mdText(recordTitle(key,record)), title(g), changed);
  };
}

function editRecordRelation(key, edge, draft, self, name, onChange) {
  const dialog = $('#record-relation-dialog');
  const other = edge.from===key ? edge.to : edge.from;
  self = self || '当前记录';
  const options = [
    ['depends:out','前置依赖',self+' 依赖 '+name],
    ['next:out','下一步',self+' 的下一步是 '+name],
    ['related','其他',self+' 与 '+name+' 相互关联'],
    ['depends:in','被依赖',name+' 依赖 '+self],
    ['next:in','上一步',name+' 的下一步是 '+self]
  ];
  dialog.innerHTML = `<form>
    <div class="dr-head"><h2>编辑关联</h2><button type="button" class="dr-x" aria-label="取消">×</button></div>
    <label class="field"><span>关联方式</span><select name="relation" data-relation-sentence>
      ${options.map(([value,label])=>`<option value="${value}">${label}</option>`).join('')}</select>
    </label>
    <p class="link-summary" aria-live="polite"></p>
    <div class="controls">
      <button class="btn ghost danger" type="button" data-remove-relation>${edge.pendingId!=null?'移除待新建记录':'解除关联'}</button>
      <button class="btn primary" type="submit" data-relation-apply>应用到草稿</button>
    </div>
  </form>`;
  const form = $('form',dialog), select = form.elements.relation;
  select.value = edge.type==='related' ? 'related' : edge.type+(edge.from===key?':out':':in');
  const desired = () => {
    const [type,direction] = select.value.split(':');
    const [from,to] = type==='related' ? [edge.from,edge.to] : (direction==='in'?[other,key]:[key,other]);
    return {type,from,to};
  };
  select.onchange = () => {
    const dup = draft.edges.some(e=>!e.removed && e!==edge && relationSignature(e)===relationSignature(desired()));
    $('[data-relation-apply]',form).disabled = dup;
    $('.link-summary',form).textContent = dup ? '该关联已存在，请选择其他方式。' : options.find(o=>o[0]===select.value)[2];
  };
  select.onchange();
  $('.dr-x',form).onclick = () => dialog.close();
  $('[data-remove-relation]',form).onclick = () => {
    if (edge.ref) edge.removed = true;
    else {
      if (!draft.edges.includes(edge)) return;
      draft.edges.splice(draft.edges.indexOf(edge),1);
      if (edge.pendingId!=null) draft.pendingRecords=draft.pendingRecords.filter(p=>p.tmp!==edge.pendingId);
    }
    dialog.close();
    onChange();
  };
  form.onsubmit = event => {
    event.preventDefault();
    if ($('[data-relation-apply]',form).disabled) return;
    Object.assign(edge,desired());
    dialog.close();
    onChange();
  };
  dialog.showModal();
}

function pendingTitleOf(pr) {
  return mdText(pr.title).trim() || (pr.type === 'risk' ? (mdText(pr.payload.desc) || '新风险点') : pr.type === 'agenda' ? '新事项' : '新工作项');
}

function openPendingRecordEdit(level, pr, onDone) {
  recordChild(level, next => {
    const deferSave = payload => { pr.title = payload.title || ''; pr.payload = { ...pr.payload, ...payload }; onDone?.(); };
    if (pr.type === 'risk') openRiskDrawer(null, next, { deferSave, prefill: pr.payload });
    else if (pr.type === 'agenda') openAgendaDrawer(null, next, { deferSave, prefill: pr.payload });
    else openTaskDrawer(pr.payload.stageId, null, { level: next, deferSave, prefill: pr.payload });
  });
}


/* ============ 项目关系图 ============ */
function openProjectRelations() {
  openRelationGraph(0, { mode: 'all' });
}

// CSS handles DOM and SVG. Repaint only Canvas pixels, even on temporarily detached
// drawer pages; never remount editors, reset scroll, or keep closed graphs alive.
const relationPainters = new WeakMap();
window.addEventListener('boardthemechange', () => {
  for (const {host} of NAV_PATH) {
    for (const canvas of $$('.graph-plot canvas', host)) relationPainters.get(canvas)?.();
  }
});

function drawRelationCluster(cluster, button, titles) {
  const columns = [];
  const levels = new Map();
  const predecessors = new Map(cluster.keys.map(key => [key, []]));
  const followers = new Map(cluster.keys.map(key => [key, []]));
  cluster.edges.filter(edge => edge.type !== 'related').forEach(edge => {
    predecessors.get(edge.to).push(edge.from);
    followers.get(edge.from).push(edge.to);
  });
  const queue = cluster.keys.filter(key => !predecessors.get(key).length);
  for (const key of queue) {
    if (!levels.has(key)) levels.set(key, 0);
    for (const next of followers.get(key)) {
      levels.set(next, Math.max(levels.get(next) || 0, levels.get(key) + 1));
      const parents = predecessors.get(next);
      parents.splice(parents.indexOf(key), 1);
      if (!parents.length) queue.push(next);
    }
  }
  const hasDirection = cluster.edges.some(edge => edge.type !== 'related');
  cluster.keys.forEach((key, i) => {
    const column = hasDirection && levels.has(key) ? Math.min(levels.get(key), 5) : i % 3;
    (columns[column] ||= []).push(key);
  });
  const w = 166, h = 56, gapX = 108, gapY = 29, pad = 16;
  const rows = Math.max(...columns.filter(Boolean).map(column => column.length));
  const width = columns.length * (w + gapX) - gapX + pad * 2;
  const height = rows * (h + gapY) - gapY + pad * 2;
  const container = document.createElement('div');
  container.className = 'graph-cluster';
  container.tabIndex = 0;
  container.setAttribute('role', 'group');
  container.setAttribute('aria-label', '关联记录图');
  const plot = document.createElement('div');
  plot.className = 'graph-plot';
  plot.style.width = width + 'px';
  plot.style.height = height + 'px';
  const canvas = document.createElement('canvas');
  const scale = Math.min(window.devicePixelRatio || 1, 2, 12000 / Math.max(width, height));
  canvas.width = Math.ceil(width * scale);
  canvas.height = Math.ceil(height * scale);
  canvas.style.width = width + 'px';
  canvas.style.height = height + 'px';
  canvas.setAttribute('aria-hidden', 'true');
  plot.append(canvas);
  const positions = new Map();
  columns.forEach((column, col) => column.forEach((key, row) => {
    const x = pad + col * (w + gapX);
    const y = pad + row * (h + gapY);
    positions.set(key, { x, y });
    const node = button(key);
    Object.assign(node.style, { left: x + 'px', top: y + 'px', width: w + 'px', height: h + 'px' });
    plot.append(node);
  }));
  const context = canvas.getContext('2d');
  context.scale(scale, scale);
  context.font = '12px system-ui, sans-serif';
  context.textBaseline = 'middle';
  const list = document.createElement('ul');
  list.className = 'graph-text';
  list.setAttribute('aria-label', '连线');
  const portCounts = new Map();
  const labels = [], paths = [];
  for (const edge of cluster.edges) {
    const a = positions.get(edge.from), b = positions.get(edge.to);
    const horizontal = a.x !== b.x;
    const outKey = edge.from + (horizontal ? (a.x < b.x ? 'r' : 'l') : 'v');
    const inKey = edge.to + (horizontal ? (a.x < b.x ? 'l' : 'r') : 'v');
    const nextPort = key => {
      const count = portCounts.get(key) || 0;
      portCounts.set(key, count + 1);
      return ((count % 7) - 3) * 6;
    };
    const shiftFrom = nextPort(outKey), shiftTo = nextPort(inKey);
    const sign = a.x < b.x ? 1 : -1;
    const verticalSign = a.y < b.y ? 1 : -1;
    const x1 = a.x + (horizontal ? (sign > 0 ? w : 0) : w / 2 + shiftFrom);
    const x2 = b.x + (horizontal ? (sign > 0 ? 0 : w) : w / 2 + shiftTo);
    const y1 = a.y + (horizontal ? h / 2 + shiftFrom : verticalSign > 0 ? h : 0);
    const y2 = b.y + (horizontal ? h / 2 + shiftTo : verticalSign > 0 ? 0 : h);
    const routeX = horizontal ? x1 + sign * gapX / 2 : Math.min(a.x + w + 10, width - 4);
    const bend = horizontal ? 0 : (verticalSign > 0 ? 10 : -10);
    const xB = horizontal ? x2 - sign * gapX / 3 : routeX;
    const line = new Path2D();
    line.moveTo(x1, y1);
    line.bezierCurveTo(routeX, y1 + bend, xB, y2 - bend, x2, y2);
    const arrow = edge.type !== 'related' ? new Path2D() : null;
    if (arrow) {
      const angle = Math.atan2(bend, x2 - xB);
      arrow.moveTo(x2, y2);
      for (const tail of [-0.47, 0.47]) arrow.lineTo(x2 - 8 * Math.cos(angle + tail), y2 - 8 * Math.sin(angle + tail));
      arrow.closePath();
    }
    paths.push({line, arrow, draft:edge.draftFlag});
    const text = graphEdgeLabel(edge);
    const midX = (x1 + 3 * routeX + 3 * xB + x2) / 8;
    labels.push({ text, x: midX, y: (y1 + y2) / 2 });
    const item = document.createElement('li');
    item.textContent = titles.get(edge.from) + ' · ' + text + ' · ' + titles.get(edge.to);
    list.append(item);
  }
  container.dataset.edgeLabels = JSON.stringify(labels.map(l => l.text));
  const placed = [];
  labels.forEach(({ text, x, y }) => {
    const tw = context.measureText(text).width + 10;
    const labelX = Math.min(width - tw - 2, Math.max(2, x - tw / 2));
    while (y + 16 < height && placed.some(p => Math.abs(p.x - labelX) < tw && Math.abs(p.y - y) < 15)) y += 15;
    placed.push({ x: labelX, y, tw, text });
  });
  const paint = () => {
    const styles = getComputedStyle(document.documentElement);
    const directed = styles.getPropertyValue('--graph-edge').trim() || '#315b9d';
    const caption = styles.getPropertyValue('--graph-caption').trim() || '#39465a';
    context.clearRect(0, 0, width, height);
    for (const {line, arrow, draft} of paths) {
      context.strokeStyle = draft === 'add' ? '#d97706' : draft === 'remove' ? '#b91c1c' : (arrow ? directed : '#697487');
      context.lineWidth = draft ? 2 : 1.5;
      context.setLineDash(draft ? [6, 4] : (arrow ? [] : [4, 3]));
      context.stroke(line);
      if (arrow) {
        context.fillStyle = context.strokeStyle;
        context.fill(arrow);
      }
    }
    for (const {x, y, tw, text} of placed) {
      context.fillStyle = '#fff';
      context.fillRect(x, y - 8, tw, 16);
      context.fillStyle = caption;
      context.fillText(text, x + 5, y);
    }
  };
  relationPainters.set(canvas, paint);
  paint();
  container.append(plot, list);
  return container;
}

/* ============ 启动 ============ */
function renderAll() {
  renderMessageCount();
  const date = $('#project-date');
  date.textContent = date.dateTime = todayIso();
  date.title = '项目日期 · ' + repository.zone;

  if (!DB.modules.length && !DB.tasks.length && !DB.risks.length && !DB.agenda.length) {
    $('#stats').innerHTML = '';
    $('#gantt').innerHTML = `
      <div class="empty-start">
        <h2>还没有数据</h2>
        <p>从原看板导出最新版 <code>项目进展.json</code>，到「配置 → 数据管理」预检并确认导入。</p>
        <div class="empty-actions">
          <button class="btn primary" id="empty-add-module">新增模块</button>
          <a class="btn ghost" id="empty-import" href="/settings#data">前往导入 JSON</a>
        </div>
        <p class="empty-hint">服务版的改动保存在本机 SQLite，不会写回原 JSON。</p>
      </div>`;
    $('#keywork-list').innerHTML = '<div class="empty-mini">—</div>';
    $('#risk-list').innerHTML = '<div class="empty-mini">—</div>';
    $('#agenda-list').innerHTML = '<div class="empty-mini">—</div>';
    $('#kw-note').textContent = '';
    $('#agenda-count').textContent = '';
    $('#gantt').style.width = '';
    $('#gantt-scroll')._timeAxis = $('#gantt-scroll').onscroll = null;
    $('#gantt-tip').hidden = true;
    $('#stats').onclick = $('#gantt').onclick = null;
    $('#empty-add-module').onclick = () => openModuleManager();
    document.body.classList.add('no-data');
    return;
  }

  document.body.classList.remove('no-data');
  renderStats();
  renderGantt();
  renderInsights();
}

function bindToolMenus() {
  const groups = $$('.action-group, .gantt-tools').map(root => ({
    root, toggle: root.firstElementChild, panel: root.lastElementChild, gantt: root.classList.contains('gantt-tools')
  }));
  const menu = $$('.board-actions > .action-group, .board-actions > .action-direct').map(el =>
    groups.find(g => g.root === el) || {toggle:el});
  let current = null, timer = 0, clicked = false;
  function close(restore = false) {
    clearTimeout(timer);
    if (!current) return;
    const { panel, toggle } = current;
    current = null;
    clicked = false;
    toggle.setAttribute('aria-expanded', 'false');
    if (restore || panel.contains(document.activeElement)) toggle.focus({preventScroll:true});
    BoardOverlay.hidePanel(panel);
  }
  function open(g) {
    clearTimeout(timer);
    if (current === g) return;
    close();
    current = g;
    BoardOverlay.showPanel(g.panel);
    g.toggle.setAttribute('aria-expanded', 'true');
  }
  for (const g of groups) {
    const { root, toggle, panel, gantt } = g;
    root.onpointerenter = e => {
      // 鼠标掠过邻组不得隐藏键盘正在操作的二级项；显式点击仍可切换。
      if (current && current !== g && $(':focus-visible', current.panel)) return;
      if (e.pointerType === 'mouse') open(g);
    };
    root.onpointerleave = e => {
      if (e.pointerType !== 'mouse' || current !== g || $(':focus-visible', root)) return;
      timer = setTimeout(close, 150);
    };
    toggle.onclick = () => {
      // 鼠标先悬停再点击也应展开；触屏轻点切换。
      if (current === g && clicked) return close();
      open(g);
      clicked = true;
    };
    // 切到抽屉或对话框之前，先让焦点回到收起后仍可见的一级入口。
    panel.addEventListener('click', e => {
      if (!gantt || e.target.closest('#manage-modules, #flow-open')) close(true);
    }, true);
    root.onkeydown = e => {
      if (e.isComposing || e.altKey || e.ctrlKey || e.metaKey) return;
      const key = e.key;
      if (!gantt && (key === 'ArrowLeft' || key === 'ArrowRight')) {
        e.preventDefault();
        const next = menu[(menu.indexOf(g) + menu.length + (key === 'ArrowRight' ? 1 : -1)) % menu.length];
        next.toggle.focus();
        if (next.panel) open(next); else close();
      } else if (key === 'ArrowDown' || key === 'ArrowUp') {
        e.preventDefault();
        open(g);
        const items = $$('button:not(:disabled), a[href]', panel);
        const i = items.indexOf(e.target);
        items[(key === 'ArrowDown' ? i + 1 : (i <= 0 ? items.length : i) - 1) % items.length]?.focus();
      }
    };
  }
  for (const item of menu.filter(g => !g.panel)) item.toggle.onkeydown=e=>{
    if (e.isComposing || e.altKey || e.ctrlKey || e.metaKey || !['ArrowLeft','ArrowRight'].includes(e.key)) return;
    e.preventDefault();
    const next=menu[(menu.indexOf(item)+menu.length+(e.key==='ArrowRight'?1:-1))%menu.length];
    next.toggle.focus();
    if (next.panel) open(next);
  };
  function outside(e) {
    if (current && !current.root.contains(e.target)) close();
  }
  document.addEventListener('pointerdown', outside);
  document.addEventListener('focusin', outside);
  document.addEventListener('keydown', e => {
    if (!current || e.key !== 'Escape' || e.isComposing) return;
    e.preventDefault();
    close(current.root.contains(document.activeElement));
  });
}

function bind() {
  bindToolMenus();
  bindRecordMenus();
  $('.below-grid').onclick = e => {
    const row = e.target.closest('.mini-row');
    if (!row || e.target.closest('a, .risk-summary summary')) return;
    const {task, risk, agenda} = row.dataset;
    if (task) openBoardRecord('task:' + task, 0);
    if (risk) openBoardRecord('risk:' + risk, 0);
    if (agenda) openBoardRecord('agenda:' + agenda, 0);
  };
  $('#kw-period').onclick = e => {
    const period = e.target.closest('button')?.dataset.period;
    if (!period || keyPeriod === period) return;
    keyPeriod = period;
    renderInsights();
  };
  $('#risk-period').onclick = e => {
    const period = e.target.closest('button')?.dataset.riskPeriod;
    if (!period || riskPeriod === period) return;
    riskPeriod = period;
    renderInsights();
  };
  $('#agenda-priority').onclick = () => {
    agendaByDue = !agendaByDue;
    renderInsights();
  };
  $('#agenda-all').onclick = () => openAgendaList({ reset: true });
  $('#agenda-add').onclick = () => openAgendaDrawer(null, 1);
  $('#kw-all').onclick = () => openTaskList({ reset: true });
  $('#kw-add').onclick = () => openTaskDrawer(null, null, { level: 1 });
  $('#ai-material').addEventListener('click', () => BoardAnalysis.open({
    mode: 'material',
    quickCreate: {
      resolveModule: id => mdText(getModule(id)?.name || ''),
      resolveStage: id => stageName(getStage(id)),
      openItem: openQuickItem,
    },
  }));
  consumeQuickPrefill();
  $('#risk-all').onclick = () => openRiskList({ reset: true });
  $('#risk-add').onclick = () => openRiskDrawer(null, 1, {});
  $('#manage-modules').onclick = () => openModuleManager();
  $('#flow-open').onclick = () => openFlowDrawer(0, null);
  $('#project-relations').onclick = openProjectRelations;
  $('#board-messages').onclick = openBoardMessages;
  $('#zoom-in').onclick = () => { zoom = Math.min(zoom * 1.25, 3); renderGantt(); };
  $('#zoom-out').onclick = () => { zoom = Math.max(zoom / 1.25, 0.6); renderGantt(); };
  $('#zoom-reset').onclick = () => { zoom = 1; renderGantt(); };
  $('#expand-all').onclick = () => {
    const ids = activeModules().map(m => m.id);
    const all = ids.length > 0 && ids.every(id => expanded.has(id));
    expanded.clear();
    if (!all) ids.forEach(id => expanded.add(id));
    renderGantt();
  };

  $('#drawer-mask').onclick = null;
  $('#workspace').addEventListener('focusin', e => {
    if (e.target.matches('.rich-input, textarea, input:not([type=hidden]), select, [data-rel-entry], [data-progress-id]')) {
      ensureFocusedFieldVisible(e.target);
    }
  });
  document.addEventListener('keydown', e => {
    if (e.defaultPrevented) return;
    if (e.key === 'Escape') {
      if (e.isComposing || e.keyCode === 229 || $('dialog[open]')) return;
      if (NAV_PATH.length) {
        e.preventDefault();
        requestBack();
      }
      return;
    }
    if (e.key === 'Tab' && NAV_PATH.length && !$('#workspace').hidden && !$('dialog[open]')) {
      const ws = $('#workspace');
      const visiblePanes = $$('#ws-source, #ws-current').filter(p => !p.hidden && getComputedStyle(p).display !== 'none');
      const focusables = visiblePanes.flatMap(p => $$('a[href], button, input, select, textarea, summary, [tabindex]', p))
        .filter(el => el.tabIndex >= 0 && !el.matches(':disabled') && el.offsetParent !== null && !el.closest('[inert]'));
      if (!focusables.length) return;
      const first = focusables[0], last = focusables[focusables.length - 1];
      const active = document.activeElement;
      // 进入抽屉时标题可由脚本聚焦，但不在 Tab 序列中；反向 Tab 也需留在工作区。
      if (e.shiftKey && (active === first || !ws.contains(active) || (active.compareDocumentPosition(first) & Node.DOCUMENT_POSITION_FOLLOWING))) {
        e.preventDefault(); last.focus();
      } else if (!e.shiftKey && (active === last || !ws.contains(active) || (active.compareDocumentPosition(last) & Node.DOCUMENT_POSITION_PRECEDING))) {
        e.preventDefault(); first.focus();
      }
    }
  });

  let rz = null;
  window.addEventListener('resize', () => {
    clearTimeout(rz);
    rz = setTimeout(() => {
      if (DB) renderGantt();
      if (NAV_PATH.length) mountWorkspace();
    }, 120);
  });
}


startBoard();
