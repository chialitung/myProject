// Board metadata and import tickets live only for the lifetime of this settings page.
const labels = {
  modules:'模块', stages:'阶段', tasks:'工作项', risks:'风险', agenda:'事项',
  recordLinks:'记录关联', links:'旧版关联', progress:'进展', metadata:'项目信息及其他'
};
const summaryKeys = ['modules','stages','tasks','risks','agenda','recordLinks'];
const actions = {added:'新增', modified:'修改', removed:'删除'};
const esc = text => String(text).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;');

function counts({counts, previous_counts: before}) {
  return Object.keys(labels).filter(k => Number.isInteger(counts[k])).map(k => {
    const changed = before?.[k] != null && before[k] !== counts[k];
    return `<span>${labels[k]} <b>${changed ? esc(before[k]) + ' → ' : ''}${counts[k]}</b></span>`;
  }).join('');
}

// Use the service's field-level summary, never the raw JSON or its record titles.
function changes(diff = {}) {
  const groups = Object.keys(labels).filter(key => diff[key]).map(key => {
    const group = diff[key];
    const totals = Object.keys(actions).filter(k => group[k]).map(k => actions[k] + ' ' + group[k]);
    if (group.reordered) totals.push('顺序有变');
    const samples = group.samples.map(({action, id, position, fields}) => {
      const number = id ? ' #' + id : key === 'metadata' ? '' :
        (action === 'removed' ? ' 原序号 ' : ' 新序号 ') + position;
      return '<li>' + esc(actions[action] + number + (fields ? ' · ' + fields.join('、') : '')) + '</li>';
    }).join('');
    return `<details><summary>${labels[key]} · ${esc(totals.join(' / '))}</summary>
      ${samples ? `<ul>${samples}</ul>` : '<p>原有记录的排列顺序变化。</p>'}</details>`;
  });
  return groups.length ? `<div data-import-changes>
    <p class="small muted">展开查看变更字段，每种操作最多展示 3 例。进展变更也计入所属记录。</p>
    ${groups.join('')}</div>` : '';
}

function warnings(slot, items = []) {
  if (!items.length) return;
  slot.innerHTML = `<details class="data-notice" ${items.length <= 3 ? 'open' : ''}>
    <summary>有 ${items.length} 条提示需核对</summary><ul></ul>
    <button type="button" class="btn tiny">查看更多</button></details>`;
  const button = slot.querySelector('button');
  let shown = 0;
  const more = () => {
    for (const w of items.slice(shown, shown + 20)) {
      const row = document.createElement('li');
      row.textContent = typeof w === 'string' ? w : w.message || w.code;
      slot.querySelector('ul').append(row);
      shown++;
    }
    button.hidden = shown >= items.length;
  };
  button.onclick = more;
  more();
}

async function download(button, ctx) {
  button.disabled = true;
  try {
    const response = await fetch(`/api/v1/projects/${ctx.projectId}/exports/legacy.json`, {
      cache:'no-store', mode:'same-origin', redirect:'error', signal:AbortSignal.timeout(20000)
    });
    if (!response.ok || !response.headers.get('content-type')?.includes('application/json')) throw new Error();
    const file = await response.blob();
    if (!file.size) throw new Error();
    const a = document.createElement('a');
    a.href = URL.createObjectURL(file);
    a.download = `项目进展_${ctx.project.business_date}.json`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 30000);
    ctx.toast('已请求下载看板 JSON，不含未保存的草稿。');
  } catch {
    ctx.toast('导出失败，请检查本机服务后重试。', true);
  } finally { button.disabled = false; }
}

export async function mount(panel, ctx) {
  panel.innerHTML = `<div class="stack">
    <section class="card stack" aria-labelledby="data-source">
      <div class="data-row">
        <div>
          <div class="controls"><h3 id="data-source">当前看板</h3><span data-board-revision></span></div>
          <p class="muted" data-storage></p>
        </div>
        <button type="button" class="btn primary" id="btn-export">导出 JSON</button>
      </div>
      <dl class="data-summary" aria-label="已保存的记录数量"></dl>
      <p class="small muted">仅导出已保存的看板数据，不含未保存的草稿、邮件配置和历史周报。JSON 不能替代整库备份。</p>
      <p data-sync-warning class="data-notice" data-tone="warning" role="status" hidden></p>
    </section>
    <section class="card stack" aria-labelledby="data-load">
      <div class="data-row">
        <div>
          <h3 id="data-load">导入 JSON</h3>
          <p class="muted">选择不超过 8 MiB 的文件，先预检再确认。预检不会写入数据库。</p>
        </div>
        <input type="file" id="file-input" aria-label="选择 JSON 文件" accept="application/json,.json" hidden>
        <button type="button" class="btn" id="btn-import">选择文件预检</button>
      </div>
      <p data-import-progress class="data-progress" role="status" hidden></p>
      <section id="service-dialog" class="stack" aria-labelledby="data-preview-title" hidden></section>
      <p data-import-error class="data-notice" role="alert" hidden></p>
      <div data-import-result role="status" hidden></div>
    </section>
  </div>`;
  const $ = selector => panel.querySelector(selector);
  const input = $('#file-input'), picker = $('#btn-import'), preview = $('#service-dialog');
  const result = $('[data-import-result]'), error = $('[data-import-error]');
  let ticket = null, busy = false, generation = 0, checking = false;

  function summary(state) {
    const sqlite = state.capabilities?.storage === 'sqlite';
    $('[data-board-revision]').textContent = `${sqlite ? '本机 SQLite' : '本机服务'} · v${state.revision}`;
    $('[data-storage]').textContent = state.capabilities?.bound_file === false
      ? '以本机数据库为准，不绑定或回写原 JSON 文件。' : '以下数量来自服务端的已保存数据。';
    $('.data-summary').innerHTML = summaryKeys.map(k =>
      `<div><dt>${labels[k]}</dt><dd>${state.data[k].length}</dd></div>`).join('');
    $('[data-sync-warning]').hidden = true;
  }
  function notice(el, text) {
    el.textContent = text;
    el.hidden = !text;
  }
  function clearPreview() {
    ticket = null;
    preview.replaceChildren();
    preview.hidden = true;
    picker.textContent = '选择文件预检';
    ctx.setDirty(false);
    notice(error, '');
  }
  function progress(message) {
    generation++;
    busy = !!message;
    input.disabled = picker.disabled = busy || !!ticket?.intent;
    const slot = $('[data-import-progress]');
    slot.replaceChildren();
    if (message) {
      const spinner = document.createElement('span');
      spinner.className = 'settings-spinner';
      spinner.setAttribute('aria-hidden', 'true');
      const text = document.createElement('span');
      text.textContent = message;
      slot.append(spinner, text);
    }
    slot.hidden = !message;
  }
  function invalidate(message) {
    if (!ticket || ticket.invalid) return;
    ticket.invalid = true;
    if (ticket.intent) message += ' 上次提交结果未确认，请先核对当前看板。';
    ticket.intent = null;
    ctx.setDirty(false);
    picker.disabled = input.disabled = false;
    notice(error, message);
    $('[data-import-commit]').disabled = true;
    $('[data-import-timer]').hidden = true;
    if ($('#replace-ok')) {
      $('#replace-ok').checked = false;
      $('#replace-ok').disabled = true;
    }
  }
  function tick() {
    if (!ticket || ticket.invalid || busy) return;
    const seconds = Math.ceil((ticket.deadline - Date.now()) / 1000);
    if (seconds <= 0) return invalidate('预检已过期，请重新选择文件。');
    $('[data-import-timer]').textContent = `预检剩余 ${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2,'0')}`;
  }

  // A board key catches same-revision SQL edits. An in-flight read may never undo a commit.
  async function sync() {
    if (checking || busy || !ctx.isActive() || document.hidden) return;
    const epoch = generation, base = ctx.project;
    checking = true;
    try {
      const latest = await ctx.api('/board', {headers:{
        'If-None-Match':`"board-${base.revision}"`, 'X-Board-Key':base.board_key, 'X-Board-Day':base.business_date
      }});
      if (epoch !== generation) return;
      $('[data-sync-warning]').hidden = true;
      if (!latest.unchanged) {
        ctx.accept(latest);
        summary(latest);
      }
      if (ticket && !ticket.intent && (ctx.project.revision !== ticket.revision || ctx.project.board_key !== ticket.key)) {
        invalidate('看板内容已变化，旧预检不能提交。请重新选择文件。');
      }
    } catch {
      if (epoch === generation) notice($('[data-sync-warning]'), '暂时无法同步。以上为上次读取的数量，正在自动重连。');
    } finally { checking = false; }
  }

  async function select(file) {
    if (!file || busy || ticket?.intent) return;
    clearPreview();
    result.hidden = true;
    progress('正在核对文件、记录和关联…');
    try {
      if (file.size > 8 * 1024 * 1024) throw new Error('请选择不超过 8 MiB 的 JSON 文件。');
      const state = await ctx.api('/board');
      ctx.accept(state);
      summary(state);
      const body = await file.arrayBuffer();
      const start = Date.now();
      const p = await ctx.api('/imports/preview', {body});
      if (p.revision !== state.revision) throw new Error('看板已更新，请重新选择文件预检。');
      const same = p.unchanged && p.revision > 0;
      if (!state.board_key || !p.token || !Number.isFinite(p.expires_in) ||
          p.requires_replace !== (p.revision > 0 && !same)) throw new Error('预检信息不完整，请重新选择文件。');
      const replace = p.requires_replace;
      preview.innerHTML = `<div class="data-row">
          <h4 id="data-preview-title" tabindex="-1">核对导入内容 · <bdi>${esc(file.name)}</bdi></h4>
          <span class="small muted" data-import-timer role="timer"></span>
        </div>
        <div>
          <p class="small muted">当前 v${state.revision} → 导入后 · 数量相同不代表内容相同</p>
          <div class="svc-counts">${counts(p)}</div>
        </div>
        ${changes(p.changes)}
        <div data-import-warnings></div>
        <details><summary>文件校验值（SHA-256）</summary><code>${esc(p.sha256)}</code></details>
        ${same ? '<p>文件内容与当前看板一致，无需重复导入。</p>' :
        `<div class="data-notice">
          ${replace ? '<strong>将替换整个看板，不会合并。请先保存其他页面的草稿并做好备份。</strong>' : ''}
          <p>不会改动原文件、发邮件或调用模型。导入后，已启用的邮件提醒将暂停，需重新核对并启用。</p>
          ${replace ? '<label><input type="checkbox" id="replace-ok">我已核对文件和备份，确认替换当前服务版数据。</label>' : ''}
        </div>`}
        <div class="form-actions">
          <div class="actions-start">
            <button type="button" class="btn ghost" data-svc-cancel>${same ? '关闭' : '取消'}</button>
          </div>
          <div class="actions-end">
            <button type="button" class="btn ${replace ? 'danger' : 'primary'}" data-import-commit
              ${replace ? 'disabled' : ''} ${same ? 'hidden' : ''}>${replace ? '确认替换' : '确认导入'}</button>
          </div>
        </div>`;
      warnings($('[data-import-warnings]'), p.warnings);
      picker.textContent = '重新选择文件';
      ticket = {revision:p.revision, key:state.board_key, deadline:start + p.expires_in * 1000,
        token:p.token, name:file.name, replace, same};
      const checkbox = $('#replace-ok');
      if (checkbox) checkbox.onchange = () => {
        $('[data-import-commit]').disabled = !checkbox.checked || ticket.invalid || busy;
      };
      $('[data-import-commit]').onclick = commit;
      $('[data-svc-cancel]').onclick = () => {
        if (busy) return;
        const pending = !!ticket.intent;
        clearPreview();
        progress('');
        if (pending) notice(error, '已停止重试。上次提交可能已生效，请先核对当前看板。');
        picker.focus();
        sync();
      };
      preview.hidden = false;
      if (ctx.isActive()) $('#data-preview-title').focus();
    } catch (e) {
      notice(error, '无法预检：' + e.message);
    } finally { progress(''); tick(); }
  }

  async function commit() {
    tick();
    if (!ticket || busy || ticket.invalid || ticket.same || (ticket.replace && !$('#replace-ok').checked)) return;
    // Preserve the exact request on timeout; a retry may already be a committed transaction.
    ticket.intent ??= {body:{token:ticket.token, replace:ticket.replace}, headers:{
      'If-Match':`"board-${ticket.revision}"`, 'X-Board-Key':ticket.key, 'Idempotency-Key':crypto.randomUUID()
    }};
    ctx.setDirty(true);
    progress('正在等待数据库确认…');
    notice(error, '');
    const confirm = $('[data-import-commit]'), cancel = $('[data-svc-cancel]');
    confirm.disabled = cancel.disabled = true;
    if ($('#replace-ok')) $('#replace-ok').disabled = true;
    try {
      const saved = await ctx.api('/imports/commit', ticket.intent);
      ctx.accept(saved);
      summary(saved);
      const version = saved.committed_revision ?? saved.revision;
      result.innerHTML = `<p>已导入服务版 · v${version} · <bdi>${esc(ticket.name)}</bdi></p>
        <div class="controls"><a data-view-board href="/">返回看板</a><a href="#mail-plans">核对邮件发送计划</a></div>`;
      clearPreview();
      result.hidden = false;
      document.dispatchEvent(new CustomEvent('settings:imported', {detail:{revision:saved.revision}}));
    } catch (e) {
      if (!e.status || e.status >= 500 || [408,429].includes(e.status)) {
        notice(error, '提交结果未确认。重试使用同一请求编号，若尚未写入将再次尝试导入。' + e.message);
        confirm.textContent = '重试并核对';
        confirm.disabled = false;
        cancel.textContent = '停止重试';
      } else {
        if (cancel.textContent !== '停止重试') ticket.intent = null;
        invalidate(e.status === 412 ? '看板已变化，未覆盖现有数据。请重新选择文件预检。' : e.message);
      }
      cancel.disabled = false;
    } finally { progress(''); tick(); sync(); }
  }

  summary(ctx.project);
  $('#btn-export').onclick = event => download(event.currentTarget, ctx);
  picker.onclick = () => input.click();
  input.onchange = () => {
    const file = input.files[0];
    input.value = '';
    select(file);
  };
  const activate = () => { tick(); sync(); };
  setInterval(() => { if (ctx.isActive() && !document.hidden) tick(); }, 1000);
  setInterval(sync, 5000);
  window.addEventListener('focus', activate);
  window.addEventListener('online', activate);
  document.addEventListener('visibilitychange', activate);
  return activate;
}
