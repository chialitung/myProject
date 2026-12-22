// Board metadata and import tickets live only for the lifetime of this settings page.
const labels = {
  modules:'模块', stages:'阶段', tasks:'工作项', risks:'风险', agenda:'事项',
  requirements:'产品需求', requirementLinks:'需求关联', recordLinks:'记录关联', links:'旧版关联', progress:'进展', metadata:'项目信息及其他'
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
    const response = await (globalThis.BoardFetch || fetch)(`/api/v1/projects/${ctx.projectId}/exports/legacy.json`, {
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
        </div>
        <button type="button" class="btn primary" id="btn-export">导出 JSON</button>
      </div>
      <dl class="data-summary" aria-label="已保存的记录数量"></dl>
      <p data-sync-warning class="data-notice" data-tone="warning" role="status" hidden></p>
    </section>
    <section class="card stack" aria-labelledby="data-load">
      <div class="data-row">
        <div>
          <h3 id="data-load">导入 JSON</h3>
        </div>
        <input type="file" id="file-input" aria-label="选择 JSON 文件" accept="application/json,.json" hidden>
        <button type="button" class="btn" id="btn-import">选择文件预检</button>
      </div>
      <p data-import-progress class="data-progress" role="status" hidden></p>
      <section id="service-dialog" class="stack" aria-labelledby="data-preview-title" hidden></section>
      <p data-import-error class="data-notice" role="alert" hidden></p>
      <div data-import-result role="status" hidden></div>
    </section>
    <section class="card stack" aria-labelledby="data-knowledge">
      <div class="data-row">
        <div>
          <div class="controls"><h3 id="data-knowledge">知识索引</h3><span data-knowledge-state class="knowledge-badge"></span></div>
          <p class="small muted" data-knowledge-meta></p>
        </div>
        <div class="controls" data-knowledge-actions></div>
      </div>
      <dl class="knowledge-stats" aria-label="知识索引统计"></dl>
      <p data-knowledge-notice class="data-notice" role="alert" hidden></p>
    </section>
    <section class="card stack" aria-labelledby="data-diagnostics">
      <div class="data-row">
        <h3 id="data-diagnostics">运行诊断</h3>
        <button type="button" class="btn" id="btn-diagnostics">刷新</button>
      </div>
      <dl class="diagnostics-grid" data-diagnostics aria-label="运行诊断状态"></dl>
      <p data-diagnostics-note class="data-notice" role="alert" hidden></p>
    </section>
  </div>`;
  const $ = selector => panel.querySelector(selector);
  const input = $('#file-input'), picker = $('#btn-import'), preview = $('#service-dialog');
  const result = $('[data-import-result]'), error = $('[data-import-error]');
  let ticket = null, busy = false, generation = 0, checking = false;

  function summary(state) {
    const sqlite = state.capabilities?.storage === 'sqlite';
    $('[data-board-revision]').textContent = `${sqlite ? '本机 SQLite' : '本机服务'} · v${state.revision}`;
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

  const knowledgeLabels = {
    missing:'不可用 · 未建立', unavailable:'不可用', disabled:'已停用',
    building:'更新中', paused:'已暂停', partial:'部分', complete:'完整'
  };
  const knowledgeActions = $('[data-knowledge-actions]');
  const knowledgeNotice = $('[data-knowledge-notice]');
  let knowledgeState = null, knowledgeTimer = null;
  const bytes = n => {
    if (!Number.isFinite(n)) return '—';
    if (n < 1024) return n + ' B';
    if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB';
    return (n / 1024 / 1024).toFixed(2) + ' MB';
  };
  const timeText = value => value ? String(value).slice(0, 19).replace('T', ' ') : '—';
  function knowledgeButtons(st) {
    const buttons = [];
    const add = (action, label, primary = false) => buttons.push(
      `<button type="button" class="btn ${primary ? 'primary' : ''}" data-knowledge-action="${action}"` +
      `${st.busy && action !== 'pause' && action !== 'cancel' ? ' disabled' : ''}>${label}</button>`);
    if (st.state === 'missing') add('build', '建立索引', true);
    else if (st.state === 'unavailable') add('rebuild', '重建索引', true);
    else if (st.state === 'complete') {
      add('rebuild', '重建');
      if (st.capability?.semantic) add('vectors', st.vector?.complete ? '更新语义向量' : '构建语义向量');
    }
    else if (st.state === 'partial') { add('retry', '重试', true); add('rebuild', '重建'); }
    else if (st.state === 'building') {
      if (st.busy) add('pause', '暂停');
      else { add('resume', '继续', true); add('rebuild', '重建'); }
    }
    else if (st.state === 'paused') { add('resume', '继续', true); add('rebuild', '重建'); }
    else if (st.state === 'disabled') { add('enable', '启用', true); add('rebuild', '重建'); }
    if (['complete', 'partial', 'disabled', 'paused'].includes(st.state)) add('disable', '停用');
    if (st.busy && st.action === 'vectors') add('cancel', '取消向量构建');
    if (st.state !== 'missing') add('clear', '清理');
    return buttons.join('');
  }
  function renderKnowledge(st) {
    knowledgeState = st;
    $('[data-knowledge-state]').textContent = knowledgeLabels[st.state] || st.state;
    const environment = st.environment === 'test' ? '测试环境' : '生产环境';
    $('[data-knowledge-meta]').textContent =
      `${environment} · 当前库 ${st.db_name || '—'} · ${st.library_id || '—'}`;
    const stats = [
      ['有效片段', st.fragments], ['对象', st.objects], ['待更新', st.pending],
      ['失败', st.failed], ['最近成功', timeText(st.last_success_at)], ['占用', bytes(st.size_bytes)]
    ];
    if (st.state === 'building' || st.state === 'paused') {
      stats[4] = ['进度', `${st.build_progress || 0} / ${st.build_total || 0}`];
    }
    $('.knowledge-stats').innerHTML = stats.map(([label, value]) =>
      `<div><dt>${label}</dt><dd>${esc(value ?? '—')}</dd></div>`).join('');
    knowledgeActions.innerHTML = knowledgeButtons(st);
    const vector = st.vector || {};
    const vectorState = vector.state === 'complete' && vector.matches_generation
      ? '语义向量完整' : vector.state === 'complete' ? '语义向量待更新' :
      vector.state === 'missing' ? '语义向量未构建' : vector.state ? '语义向量' + vector.state : '';
    const capabilityNote = [
      st.capability?.fts === false ? st.capability.note : '',
      st.capability?.semantic === false ? st.capability.semantic_note : '',
      st.capability?.semantic && vectorState && !(vector.state === 'complete' && vector.matches_generation)
        ? vectorState : ''
    ].filter(Boolean).join(' ');
    const scope = (st.failure_scope || []).filter(Boolean).join('；');
    const notice = [st.last_error, st.reason, st.build_error, scope, capabilityNote].filter(Boolean).join(' · ');
    knowledgeNotice.textContent = notice || '';
    knowledgeNotice.hidden = !notice;
  }
  function scheduleKnowledge(st) {
    if (knowledgeTimer) { clearTimeout(knowledgeTimer); knowledgeTimer = null; }
    if (st && st.busy && ctx.isActive() && !document.hidden) {
      knowledgeTimer = setTimeout(async () => {
        knowledgeTimer = null;
        await loadKnowledge();
      }, 800);
    }
  }
  async function loadKnowledge() {
    try {
      const st = await ctx.api('/knowledge/status');
      if (!ctx.isActive() && !knowledgeState) return;
      renderKnowledge(st);
      scheduleKnowledge(st);
    } catch (e) {
      knowledgeNotice.textContent = e.message || '无法读取索引状态。';
      knowledgeNotice.hidden = false;
    }
  }
  knowledgeActions.onclick = async event => {
    const button = event.target.closest('[data-knowledge-action]');
    if (!button || button.disabled || !knowledgeState) return;
    const action = button.dataset.knowledgeAction;
    let body = {};
    if (action === 'clear') {
      const st = knowledgeState;
      const environment = st.environment === 'test' ? '测试环境' : '生产环境';
      const confirmed = globalThis.BoardOverlay?.confirm
        ? await BoardOverlay.confirm({
            title: '清理当前环境的索引？',
            message: `环境：${environment}\n当前库：${st.db_name || '—'}（${st.library_id}）\n删除本环境的 ${st.fragments} 条索引片段。业务数据和保存回执不受影响，其他环境索引不变。`,
            confirmText: '清理索引', danger: true
          })
        : confirm(`清理${environment}当前库索引？业务数据不受影响。`);
      if (!confirmed) return;
      body = {confirm: true, library_id: st.library_id};
    }
    button.disabled = true;
    knowledgeNotice.textContent = '';
    knowledgeNotice.hidden = true;
    try {
      const next = await ctx.api('/knowledge/' + action, {body});
      renderKnowledge(next);
      scheduleKnowledge(next);
      ctx.toast(action === 'clear' ? '已清理当前环境索引。' : action === 'vectors' ? '语义向量任务已提交。' : '索引操作已提交。');
    } catch (e) {
      knowledgeNotice.textContent = e.message || '索引操作失败。';
      knowledgeNotice.hidden = false;
      button.disabled = false;
    }
  };
  const diagnosticsNote = $('[data-diagnostics-note]');
  function renderDiagnostics(d) {
    const service = d.service || {}, database = d.database || {}, disk = d.disk || {};
    const knowledge = d.knowledge || {}, semantic = d.semantic || {}, worker = semantic.worker || {};
    const ai = d.ai || {}, usage = ai.usage || {}, background = d.background || {};
    const semanticText = !semantic.enabled ? '已停用' : semantic.available ? '可用' : '不可用';
    const workerText = worker.state ? ` · 工作进程 ${worker.state}` : '';
    const restartText = worker.restarts ? ` · 重启 ${worker.restarts}` : '';
    const circuitText = worker.circuit_open ? ' · 已熔断' : '';
    const usageText = `${usage.state || '未知'}${usage.inflight ? ` · 在途 ${usage.inflight}` : ''}${usage.unsettled ? ` · 未结清 ${usage.unsettled}` : ''}`;
    const errors = [
      worker.last_error, usage.last_error,
      ...(background.recent_errors || []).map(item => item.category),
      ...(ai.recent_errors || []).map(item => item.category)
    ].filter(Boolean);
    const rows = [
      ['服务', `${service.version || '—'} · ${service.environment || '—'} · 启动 ${timeText(service.started_at)}`],
      ['数据库', `${database.ok ? '正常' : '异常'} · ${database.name || '—'} · ${bytes(database.size_bytes)} · 备份 ${database.backup_count ?? 0}`],
      ['磁盘', `剩余 ${bytes(disk.free_bytes)}${disk.ok === false ? ' · 空间不足' : ''}`],
      ['知识索引', `${knowledgeLabels[knowledge.state] || knowledge.state || '—'} · 待更新 ${knowledge.pending ?? 0}`],
      ['语义组件', `${semanticText}${workerText}${restartText}${circuitText}`],
      ['AI', `${ai.enabled ? (ai.model || '已启用') : '未启用'} · 用量账本 ${usageText}`],
      ['后台任务', `运行 ${background.active ?? 0}${background.report_generating ? ` · 周报生成中 ${background.report_generating}` : ''}`],
      ['最近错误', errors.length ? errors.slice(0, 3).join('、') : '无']
    ];
    $('[data-diagnostics]').innerHTML = rows.map(([label, value]) =>
      `<div><dt>${label}</dt><dd>${esc(value)}</dd></div>`).join('');
  }
  async function loadDiagnostics() {
    try {
      const d = await ctx.api('/system/diagnostics');
      renderDiagnostics(d);
      diagnosticsNote.hidden = true;
    } catch (e) {
      diagnosticsNote.textContent = e.message || '无法读取运行诊断。';
      diagnosticsNote.hidden = false;
    }
  }
  $('#btn-diagnostics').onclick = loadDiagnostics;
  summary(ctx.project);
  $('#btn-export').onclick = event => download(event.currentTarget, ctx);
  picker.onclick = () => input.click();
  input.onchange = () => {
    const file = input.files[0];
    input.value = '';
    select(file);
  };
  const activate = () => { tick(); sync(); loadKnowledge(); loadDiagnostics(); };
  setInterval(() => { if (ctx.isActive() && !document.hidden) tick(); }, 1000);
  setInterval(sync, 5000);
  window.addEventListener('focus', activate);
  window.addEventListener('online', activate);
  document.addEventListener('visibilitychange', activate);
  loadKnowledge();
  loadDiagnostics();
  return activate;
}
