/* 单项目版：唯一数据源为 Python 服务。没有本地缓存、绑定句柄或隐式重放。 */
'use strict';

class BoardApiError extends Error {
  constructor(message, status = 0, fields = []) {
    super(message);
    this.status = status;
    this.fields = fields;
  }
}

class BoardRepository {
  constructor() {
    this.base = '/api/v1/projects/1';
    this.csrf = '';
    this.revision = -1;
    this.boardKey = '';
    this.generation = 0;
    this.date = '';
    this.zone = '';
    this.nextIds = {};
  }
  async request(path, { body, writeKey, baseRevision, boardKey, conditional, binary = false, timeout = 20000 } = {}) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeout);
    const headers = {Accept: binary ? '*/*' : 'application/json'};
    const method = body === undefined ? 'GET' : 'POST';
    if (method === 'POST') {
      headers['Content-Type'] = 'application/json';
      headers['X-CSRF-Token'] = this.csrf;
    }
    if (conditional && this.boardKey) {
      headers['If-None-Match'] = '"board-' + this.revision + '"';
      headers['X-Board-Key'] = this.boardKey;
      headers['X-Board-Day'] = this.date;
    }
    if (writeKey) {
      if (boardKey) headers['X-Board-Key'] = boardKey;
      headers['If-Match'] = '"board-' + baseRevision + '"';
      headers['Idempotency-Key'] = writeKey;
    }
    try {
      const res = await (globalThis.BoardFetch || fetch)(this.base + path, {
        method, headers, body, credentials: 'same-origin', mode:'same-origin',
        cache: 'no-store', redirect: 'error', signal:controller.signal
      });
      if (conditional && res.status === 304) {
        return {unchanged:true, csrf_token:res.headers.get('X-CSRF-Token')};
      }
      if (binary && res.ok) return await res.blob();
      const payload = await res.json().catch(() => null);
      if (!res.ok) {
        const error = payload?.error || {};
        const message = res.status === 412 ? '另一页面已更改数据。服务拒绝了旧版修改。'
          : res.status === 403 ? '服务凭证已失效。请先导出草稿，再重新加载。'
          : error.message || '请求失败，状态码 ' + res.status;
        throw new BoardApiError(message, res.status, error.field_errors || []);
      }
      if (!payload) throw new BoardApiError('服务未返回有效数据。');
      return payload;
    } catch (e) {
      if (e instanceof BoardApiError) throw e;
      throw new BoardApiError(controller.signal.aborted ? '等待服务响应超时。' : '暂时无法连接本机服务。');
    } finally {
      clearTimeout(timer);
    }
  }
  load(conditional = false) { return this.request('/board', {conditional}); }
  mutation(data, acknowledgements, directOp) {
    // Diff the draft against the acknowledged snapshot, not the DOM or an optimistic DB.
    // nextIds is revision-bound; stale creates fail If-Match rather than being renumbered silently.
    const ops = this.nextIds.module
      ? (directOp ? [directOp] : draftCommands(JSON.parse(lastCommittedJson), data, this.nextIds))
      : null;
    return this.command('/mutations', {ops:ops || [{op:'replace_board', data}], acknowledgements});
  }
  command(path, body) {
    const params = {body:JSON.stringify(body), writeKey:crypto.randomUUID(),
      baseRevision:this.revision, boardKey:this.boardKey};
    return () => this.request(path, params);
  }
  accept(snapshot) {
    if (!(Number.isSafeInteger(snapshot.revision) && snapshot.revision >= this.revision) ||
        !snapshot.data || !['modules','stages','tasks','risks','agenda'].every(k => Array.isArray(snapshot.data[k]))) {
      throw new BoardApiError('服务快照格式或版本异常。请重新核对服务状态。');
    }
    this.generation++;
    this.revision = snapshot.revision;
    this.boardKey = snapshot.board_key || '';
    this.csrf = snapshot.csrf_token || this.csrf;
    this.zone = snapshot.timezone;
    this.nextIds = snapshot.next_ids || {};
    this.date = snapshot.business_date;
    this.capabilities = snapshot.capabilities || {};
    return snapshot.data;
  }
}

// Preserve ordered arrays and unmodelled legacy fields. Only use the server-validated
// snapshot bridge for edits that the patch protocol cannot express (e.g. field removal).
function draftCommands(before, after, nextIds) {
  const tables = {modules:'module',stages:'stage',tasks:'task',risks:'risk',agenda:'agenda'};
  const equal = (a,b) => JSON.stringify(a) === JSON.stringify(b);
  const derived = new Set([...Object.keys(tables),'recordLinks','links']);
  for (const k of new Set([...Object.keys(before), ...Object.keys(after)])) {
    if (!derived.has(k) && !equal(before[k],after[k])) return null;
  }
  const creates = [], updates = [], aliases = new Map();
  for (const [table,type] of Object.entries(tables)) {
    let expected = nextIds[type];
    if (before[table].length > after[table].length) return null;
    for (const [i,row] of after[table].entries()) {
      const prior = before[table][i];
      const {id,...data} = row;
      if (!prior) {
        if (id !== expected++) return null;
        const alias = '$' + type + '_' + id;
        aliases.set(type + ':' + id, alias);
        creates.push({op:'create',type,temp_id:alias,data});
      } else if (!equal(row,prior)) {
        if (prior.id !== id || Object.keys(prior).some(k => row[k] === undefined)) return null;
        const changed = Object.fromEntries(Object.entries(data).filter(([k,v]) => !equal(v,prior[k])));
        if (Object.keys(changed).length) updates.push({op:'update',type,id,data:changed});
      }
    }
  }
  const ref = key => aliases.has(key) ? key.split(':')[0] + ':' + aliases.get(key) : key;
  const ops = [...creates,...updates];
  const index = data => new Map(data.recordLinks.map(e => [relationSignature(e),e]));
  const old = index(before), next = index(after);
  for (const [sig,data] of old) if (!equal(data,next.get(sig))) ops.push({op:'unlink',data});
  for (const [sig,e] of next) if (!equal(e,old.get(sig))) {
    ops.push({op:'link',data:{...e,from:ref(e.from),to:ref(e.to)}});
  }
  return ops.length && ops.length <= 1000 ? ops : null;
}

const repository = new BoardRepository();
let lastCommittedJson = '';
let syncWarning = '';
let pendingIntent = null;
let boardBusy = false;
let syncPending = false;
let reconnecting = false;
let checkBoardSoon = () => {};

function renderSyncStatus() {
  const status = $('#sync-status');
  const notice = syncWarning || (boardBusy ? '正在提交…' : reconnecting ? '连接中断，自动重连中'
    : syncPending ? '有更新，关闭后同步' : '');
  const state = syncWarning || reconnecting ? 'error'
    : boardBusy || syncPending || repository.revision < 0 ? 'syncing' : 'synced';
  const caption = notice || (repository.revision < 0 ? '正在连接…' : '已自动同步');
  const title = repository.revision >= 0 ? '本机数据库 · 版本 ' + repository.revision : '';
  if (status.dataset.state !== state) status.dataset.state = state;
  // Do not resend the same live-region announcement on every drawer navigation.
  if (status.textContent !== caption) status.textContent = caption;
  if (status.title !== title) status.title = title;
  $$('[data-ws-sync]').forEach(box => {
    if (box.hidden !== !notice) box.hidden = !notice;
    if (box.textContent !== notice) box.textContent = notice;
  });
}
function dismissSyncedToast() {}
function adoptSnapshot(snapshot) {
  DB = repository.accept(snapshot);
  lastCommittedJson = JSON.stringify(DB);
  syncPending = reconnecting = false;
  syncWarning = '';
}
function downloadDraft(data) {
  const a = document.createElement('a');
  const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], {type:'application/json'}));
  a.href = url;
  a.download = '项目进展_未确认草稿_v' + repository.revision + '.json';
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1500);
}

function showServiceDialog(heading, body, actions = '') {
  const dlg = $('#service-dialog');
  dlg.innerHTML = '<header><h2 id="service-heading">' + esc(heading) + '</h2></header>'
    + '<div class="svc-content">' + body + '</div>'
    + (actions ? '<footer class="controls">' + actions + '</footer>' : '');
  if (!dlg.open) dlg.showModal();
  dlg.oncancel = event => {
    event.preventDefault();
    $('[data-svc-cancel]', dlg)?.click();
  };
  return dlg;
}
function serverErrorText(err) {
  const fields = Array.isArray(err.fields) ? err.fields : Object.values(err.fields || {});
  const details = fields.slice(0,8).map(x => typeof x === 'string' ? x
    : [x.field || x.path, x.message || x.msg || x.code].filter(Boolean).join(': ')).filter(Boolean);
  return [err.message || '出现异常，请稍后重试。', ...details].join('\n');
}
async function explainConflict(candidate, node) {
  try {
    const current = await repository.load();
    if (!node.isConnected) return;
    const base = JSON.parse(lastCommittedJson);
    const changes = [];
    for (const [key, label] of Object.entries({modules:'模块',stages:'阶段',tasks:'工作项',risks:'风险',agenda:'事项'})) {
      const lists = [base, candidate, current.data].map(obj => new Map(obj[key].map(r => [r.id, r])));
      const ids = new Set(lists.flatMap(map => [...map.keys()]));
      for (const id of ids) {
        const [old, ours, theirs] = lists.map(map => map.get(id));
        const describe = (entry) => {
          if (!entry) return old ? '已删除' : '无';
          if (!old) return '新增';
          return Object.keys({...old,...entry}).filter(k => JSON.stringify(old[k]) !== JSON.stringify(entry[k])).join('、') || '未改';
        };
        const a = describe(ours), b = describe(theirs);
        if (a === '未改' && b === '未改') continue;
        const title = ours || theirs || old;
        changes.push(label + ' #' + id + ' ' + (title.title || title.name || '') + '\n  草稿：' + a + '  ·  服务：' + b);
      }
    }
    if (JSON.stringify(base.recordLinks) !== JSON.stringify(candidate.recordLinks) ||
        JSON.stringify(base.recordLinks) !== JSON.stringify(current.data.recordLinks)) changes.push('记录关系有更改');
    let limit = 12;
    const more = document.createElement('button');
    more.className = 'btn';
    more.type = 'button';
    node.after(more);
    const show = () => {
      node.textContent = '本页 v' + repository.revision + ' / 服务 v' + current.revision + '\n'
        + (changes.slice(0,limit).join('\n') || '请在新页面查看服务器版本。');
      more.hidden = limit >= changes.length;
      more.textContent = '查看更多差异（剩余 ' + Math.max(0,changes.length-limit) + '）';
    };
    more.onclick = () => { limit += 12; show(); };
    show();
  } catch (_) {
    node.textContent = '暂时无法读取新版本，已保留本页草稿。';
  }
}
function failureChoice(err, candidate) {
  const conflict = err.status === 412;
  const retry = !err.status || [408, 429, 500, 502, 503, 504].includes(err.status);
  const message = retry ? '提交结果待确认。重试将使用同一请求编号，不会重复创建。'
    : conflict && !candidate ? '未覆盖当前数据。请返回，待看板自动同步后重新预检原文件。'
    : conflict ? '本页不会自动覆盖。可导出草稿，另开新版逐项核对。' : '请核对后再提交。';
  const dlg = showServiceDialog(conflict ? '版本冲突' : '尚未保存',
    '<p class="svc-error">' + esc(serverErrorText(err)) + '</p><p>' + message + '</p>'
      + (conflict && candidate ? '<pre data-diff>正在比对版本…</pre>' : ''),
    '<button class="btn" data-svc-cancel>返回</button>'
    + (candidate ? '<button class="btn" data-svc-draft>导出草稿</button>' : '')
    + (conflict ? '<a class="btn" href="/" target="_blank" rel="noopener">查看新版</a>' : '')
    + (retry ? '<button class="btn primary" data-svc-retry>重试</button>' : ''));
  if (conflict && candidate) explainConflict(candidate, $('[data-diff]', dlg));
  if (candidate) $('[data-svc-draft]', dlg).onclick = () => downloadDraft(candidate);
  return new Promise(resolve => {
    $('[data-svc-cancel]', dlg).onclick = () => { dlg.close(); resolve(false); };
    if (retry) $('[data-svc-retry]', dlg).onclick = () => resolve(true);
  });
}

// A single pending action owns this modal. Retrying the closure preserves body, key and revision.
// No local DB or open draft is marked committed before the server's response.
async function submitBoard(command, candidate) {
  if (boardBusy) return false;
  const dlg = $('#service-dialog');
  boardBusy = true;
  syncWarning = '';
  renderSyncStatus();
  try {
    for (;;) {
      showServiceDialog('正在提交', '<p>正在等待数据库确认…</p>');
      try {
        adoptSnapshot(await command());
        pendingIntent = null;
        return true;
      } catch (err) {
        if (!(await failureChoice(err, candidate))) {
          syncWarning = err.status === 412 ? '版本冲突，请核对新版' : '提交未确认';
          return false;
        }
      }
    }
  } finally {
    dlg.close();
    boardBusy = false;
    renderSyncStatus();
  }
}

async function commitCandidate(next, opts = {}) {
  if (boardBusy) return {ok:false};
  pruneRecordLinks(next);
  syncNextLinks(next);
  const acks = opts.acknowledgements || [];
  const fingerprint = JSON.stringify([repository.revision, next, acks, opts.directOp]);
  if (pendingIntent?.fingerprint !== fingerprint) {
    pendingIntent = {fingerprint, command:repository.mutation(next, acks, opts.directOp)};
  }
  const ok = await submitBoard(pendingIntent.command, next);
  if (!ok) return {ok:false};
  opts.onCommitted?.(DB);
  if (!opts.skipRender) renderAll();
  if (!opts.skipRefresh) refreshOpen(0);
  return {ok:true};
}

// A single awaited, conditional read replaces both manual refresh and the wall-clock timer.
// The server supplies the project date; no dependency on this browser's clock or time zone.
function startBoard() {
  const interval = 5000;
  let timer, checking = false, wakeAgain = false, ready = false, failures = 0;
  // Only the three standalone record lists opt in. Nested views can hide a draft in an ancestor.
  const liveList = () => {
    const entry = NAV_PATH[0];
    return NAV_PATH.length === 1 && entry.kind === 'list' && !entry.draftApi
      && entry.host.isConnected && !entry.host.classList.contains('is-readonly') && entry.refreshListSnapshot;
  };
  const blocked = () => $('dialog[open]') || (NAV_PATH.length && !liveList()) || window.hasUnsavedDraft();
  const schedule = (delay = 0) => {
    clearTimeout(timer);
    if (!document.hidden) timer = setTimeout(check, delay);
  };
  async function check() {
    if (checking) { wakeAgain = true; return; }
    if (boardBusy || (syncPending && blocked())) return schedule(interval);
    if (ready && document.hidden) return;
    checking = true;
    const generation = repository.generation;
    try {
      const snapshot = await repository.load(ready);
      // A save or import may have completed while this read was on the wire.
      if (generation !== repository.generation || boardBusy || (ready && document.hidden)) return;
      failures = 0;
      const updateNotice = reconnecting || syncPending;
      reconnecting = false;
      repository.csrf = snapshot.csrf_token || repository.csrf;
      const sameData = snapshot.unchanged || (ready && snapshot.business_date === repository.date
        && snapshot.timezone === repository.zone && (snapshot.board_key
          ? snapshot.board_key === repository.boardKey
          : JSON.stringify(snapshot.data) === lastCommittedJson));
      if (snapshot.unchanged || (sameData && snapshot.revision === repository.revision)) {
        syncPending = false;
        if (updateNotice) renderSyncStatus();
        return;
      }
      // An open drawer may contain an unregistered module form as well as a tracked draft.
      // Never advance the draft's base revision/content key or apply a stale queued snapshot.
      if (ready && blocked()) {
        syncPending = true;
        renderSyncStatus();
        return;
      }
      adoptSnapshot(snapshot);
      pendingIntent = null;
      if (!sameData) {
        moduleManagerState.undo = msgState.undo = null;
        stageDrafts.clear();
        renderAll();
        const refreshList = liveList();
        if (refreshList) refreshList();
      }
      if (!ready) {
        bind();
        $('main').inert = false;
        ready = true;
        const params=new URLSearchParams(location.search);
        const key=params.get('record');
        if (/^(task|agenda|risk):[1-9]\d*$/.test(key)) openBoardRecord(key,0,params.get('progress'));
      }
      renderSyncStatus();
    } catch (err) {
      if (generation !== repository.generation || boardBusy) return;
      failures = Math.min(failures + 1, 5);
      if (!ready) {
        $('#gantt').innerHTML = '<div class="empty-start"><h2>看板暂时无法载入</h2><p>'
          + esc(serverErrorText(err)) + ' 正在自动重连。</p></div>';
      }
      if (!reconnecting) { reconnecting = true; renderSyncStatus(); }
    } finally {
      checking = false;
      schedule(wakeAgain ? 0 : Math.min(60000, interval * 2 ** Math.max(0, failures - 1)));
      wakeAgain = false;
    }
  }
  checkBoardSoon = () => schedule();
  window.addEventListener('focus', checkBoardSoon);
  window.addEventListener('online', checkBoardSoon);
  window.addEventListener('pageshow', e => { if (e.persisted) checkBoardSoon(); });
  document.addEventListener('visibilitychange', checkBoardSoon);
  document.addEventListener('close', () => { if (syncPending && !blocked()) checkBoardSoon(); }, true);
  $('main').inert = true;
  renderSyncStatus();
  check();
}
