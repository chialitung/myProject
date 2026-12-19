// Schema metadata and check summaries only. No row viewer or editable SQL.
const html = value => String(value ?? '').replace(/[&<>"']/g, c =>
  ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[c]);
const num = value => Number.isSafeInteger(value) && value >= 0 ? value.toLocaleString('zh-CN') : '未知';
const timestamp = value => {
  const time = Date.parse(value);
  if (!Number.isFinite(time)) return '';
  return new Date(time + 8*3600000).toISOString().slice(0,19).replace('T',' ') + ' 北京时间';
};
const inspectionMessage = error => ['inspection_corrupt','inspection_busy','inspection_timeout','inspection_unavailable'].includes(error?.code) ? error.message : '';
const statuses = new Map([['error','异常'],['warning','提醒'],['skipped','跳过'],['pass','通过']]);
const icon = name => {
  const shapes = {
    database:'M4 6a8 3 0 1 0 16 0 8 3 0 1 0-16 0Zm0 0v12c0 4 16 4 16 0V6M4 12c0 4 16 4 16 0',
    search:'M16 16l5 5M4 10.5a6.5 6.5 0 1 0 13 0 6.5 6.5 0 1 0-13 0Z',
    refresh:'M3 4v6h6m-6 0a9 9 0 1 1 1.5 7',
    check:'M12 2 4 5v6c0 5 3 8 8 11 5-3 8-6 8-11V5L12 2Zm-4 9 3 3 5-5',
    next:'M5 12h14m-6-6 6 6-6 6',back:'M19 12H5m7-7-7 7 7 7',close:'M6 6l12 12M6 18 18 6'
  };
  return `<svg aria-hidden="true" viewBox="0 0 24 24"><path d="${shapes[name]}"/></svg>`;
};
function emphasis(value, query) {
  const text = String(value ?? '');
  const i = query ? text.toLowerCase().indexOf(query) : -1;
  return i < 0 ? html(text) : html(text.slice(0,i)) + '<mark>' +
    html(text.slice(i,i + query.length)) + '</mark>' + html(text.slice(i + query.length));
}
function fieldRows(fields, query) {
  if (!fields.length) return '<p class="db-empty">未读取到字段。</p>';
  return `<table id="db-fields" aria-label="字段说明">
    <thead><tr><th scope="col">字段 / 类型</th><th scope="col">用途</th><th scope="col">逻辑规则</th></tr></thead>
    <tbody>${fields.map(field => `<tr>
      <th scope="row"><code>${emphasis(field.name,query)}</code>
        <small>${html(field.type || '未声明类型')}</small></th>
      <td>${emphasis(field.purpose,query)}</td>
      <td>${field.rules.map(rule => `<span>${html(rule)}</span>`).join('') || '未声明规则'}</td>
    </tr>`).join('')}</tbody></table>`;
}
function jump(name,tables) {
  const target = tables.get(name);
  if (!target) return `<code>${html(name)}</code>`;
  return `<button type="button" class="db-link" data-jump="${html(name)}">
    ${html(target.label || name)}${target.label && target.label !== name ? ` <code>${html(name)}</code>` : ''} ${icon('next')}</button>`;
}
function relations(table,tables) {
  if (!table.relations.length) return '<p class="db-empty">没有已知的表关系。</p>';
  return `<div id="db-relations">${['outgoing','incoming'].map(direction => {
    const links = table.relations.filter(link => link.direction === direction);
    return links.length ? `<h4>${direction==='outgoing' ? '本表引用' : '引用本表'} · ${links.length}</h4>
      ${links.map(link=>`<div class="db-relation">
        <div class="controls">${jump(link.table,tables)}<small>${link.kind==='foreign_key'?'外键':'业务关联'}</small></div>
        <p>${html(link.detail)}</p></div>`).join('')}` : '';
  }).join('')}</div>`;
}
function shell() {
  return `<div class="db-top card">
    <div class="db-overview">
      <span class="db-symbol">${icon('database')}</span>
      <div><div id="db-identity">正在读取数据库…</div><p id="db-meta" class="db-caption"></p></div>
    </div>
    <div class="controls">
      <button type="button" id="db-refresh" class="btn">${icon('refresh')} 刷新结构</button>
      <button type="button" id="db-check" class="btn primary">${icon('check')} 运行自检</button>
    </div>
    <div id="db-recent" hidden><span role="status"></span>
      <button type="button" class="db-link" id="db-report">查看结果 ${icon('next')}</button>
    </div>
  </div>
  <div id="db-error" class="card settings-state settings-error" data-tone="error" role="alert" hidden></div>
  <div id="db-workspace" hidden>
    <div class="db-rail card" role="region" aria-label="选择数据表">
      <div class="db-tools">
        <label>${icon('search')}<input type="search" id="db-search" placeholder="搜索表名、字段或用途"
          autocomplete="off" maxlength="150" aria-label="搜索表名、字段或用途" aria-keyshortcuts="/" title="按 / 搜索，按 ↓ 选择表，按回车查看详情"></label>
        <select id="db-category" aria-label="按业务分组筛选"></select>
      </div>
      <div class="db-counter db-caption">
        <span role="status" id="db-count"></span>
        <button type="button" class="db-link" id="db-clear" hidden>清空筛选</button>
        <span class="db-desktop">有效记录</span>
      </div>
      <div id="db-list" class="db-desktop"></div>
      <select id="db-mobile-table" aria-label="选择数据表"></select>
    </div>
    <div class="db-detail card" id="db-detail"></div>
  </div>
  <dialog id="db-health" aria-labelledby="db-health-title">
    <header>
      <div><h3 id="db-health-title" tabindex="-1" autofocus>数据库自检</h3>
        <p class="db-caption">只读检查，不会修改或删除数据。</p></div>
      <button type="button" class="db-close" id="db-close" aria-label="关闭">${icon('close')}</button>
    </header>
    <div class="db-body">
      <div id="db-health-summary" role="status"></div>
      <div id="db-filters" role="group" aria-label="按检查结果筛选"></div>
      <div id="db-health-results"></div>
    </div>
    <footer><small class="db-caption" id="db-checked-at"></small>
      <button type="button" id="db-rerun" class="btn primary">重新自检</button></footer>
  </dialog>`;
}

function checkCard(row,tables) {
  const ids = (row.samples || []).filter(n => Number.isSafeInteger(n) && n > 0);
  const hits = row.status === 'warning' || row.status === 'error';
  return `<article data-severity="${html(row.status)}">
    <h4><span>${statuses.get(row.status)}</span>${html(row.title)}
      ${hits && row.count > 0 ? `<small>命中 ${num(row.count)}</small>` : ''}</h4>
    <p>${html(row.detail)}</p>
    ${ids.length ? `<p>${row.table === 'progress_entries' ? '所属记录编号' : '示例编号'}：${ids.map(n => '#'+n).join('、')}</p>` : ''}
    ${row.suggestion ? `<p class="db-tip">建议：${html(row.suggestion)}</p>` : ''}
    ${row.table ? jump(row.table,tables) : ''}
  </article>`;
}
export async function mount(root,ctx) {
  root.innerHTML = shell();
  const $ = selector => root.querySelector(selector);
  const search = $('#db-search'), category = $('#db-category'), picker = $('#db-mobile-table');
  const list = $('#db-list'), detail = $('#db-detail'), dialog = $('#db-health');
  const history = [];
  let tables = new Map(), current, view = 'fields', showAll = false, loading = false;
  let checks = [], checking = false;
  const active = () => !document.hidden && ctx.isActive();

  function showDetail(table,query='',matches=[]) {
    if (!table) {
      detail.innerHTML = `<p class="db-empty">${tables.size ? '没有匹配的表或字段，请更换关键词或清空筛选。' : '当前数据库中暂无数据表。'}</p>`;
      return;
    }
    const previous = history.at(-1);
    const restricted = matches.length && matches.length < table.fields.length && !showAll;
    detail.innerHTML = `<div class="db-table-head">
      ${previous ? `<button type="button" class="db-link" data-back-table>${icon('back')} 返回 ${html(tables.get(previous.name)?.label || previous.name)}</button>` : ''}
      <div class="db-spread"><h3 tabindex="-1">${emphasis(table.label,query)}
        <code>${emphasis(table.name,query)}</code></h3><span class="db-caption">${html(table.category)}</span></div>
      <p>${emphasis(table.purpose,query)}</p>
      <div class="db-rule"><span>有效 <strong>${num(table.effective_count)}</strong> / 共 ${num(table.row_count)} 条</span>
        <span class="db-caption">${html(table.count_rule)}</span></div>
    </div>
    <div class="db-tabs" role="group" aria-label="表详情">
      <button type="button" data-view="fields" aria-pressed="${view==='fields'}">字段 ${table.fields.length}</button>
      <button type="button" data-view="relations" aria-pressed="${view==='relations'}">表关系 ${table.relations.length}</button>
    </div>
    ${view==='relations' ? relations(table,tables) : `${restricted ? `<div class="db-spread db-hits">匹配 ${matches.length} 个字段
        <button type="button" class="db-link" data-all-fields>显示全部字段</button></div>` : ''}
      ${fieldRows(restricted ? matches : table.fields,query)}`}`;
  }
  function render(reset=false) {
    const query = search.value.trim().toLowerCase();
    const contains = value => String(value ?? '').toLowerCase().includes(query);
    const visible = [], hits = new Map();
    for (const table of tables.values()) {
      if (category.value && table.category !== category.value) continue;
      if (query && ![table.name,table.label,table.purpose].some(contains)) {
        const selected = table.fields.filter(field => contains(field.name) || contains(field.purpose));
        if (!selected.length) continue;
        hits.set(table.name, selected);
      }
      visible.push(table);
    }
    if (reset || !visible.some(table=>table.name===current)) current = visible[0]?.name;
    $('#db-count').textContent = `${visible.length} / ${tables.size} 张表`;
    $('#db-clear').hidden = !category.value && !search.value;
    list.innerHTML = visible.map(table => `<button type="button" data-table="${html(table.name)}"
      aria-controls="db-detail" aria-pressed="${table.name===current}" tabindex="${table.name===current?'0':'-1'}">
      <span>${emphasis(table.label,query)}<code>${emphasis(table.name,query)}</code></span>
      <small aria-label="有效记录 ${num(table.effective_count)}">${num(table.effective_count)}</small></button>`).join('');
    picker.replaceChildren(...visible.map(t => new Option(`${t.label} · ${t.name}（有效 ${num(t.effective_count)}）`,t.name)));
    picker.hidden = !visible.length;
    if (visible.length) picker.value = current;
    showDetail(tables.get(current),query,hits.get(current));
    const chosen = list.querySelector('[aria-pressed=true]');
    if (chosen && list.clientHeight) {
      if (chosen.offsetTop < list.scrollTop) list.scrollTop = chosen.offsetTop;
      else if (chosen.offsetTop + chosen.offsetHeight > list.scrollTop + list.clientHeight) {
        list.scrollTop = chosen.offsetTop + chosen.offsetHeight - list.clientHeight;
      }
    }
  }
  function resetFilters() {
    history.length = 0;
    view = 'fields';
    showAll = false;
    render(true);
  }
  function focusDetail(keepListFocus = false) {
    const heading = detail.querySelector('h3');
    if (!heading) return;
    if (!keepListFocus) heading.focus({preventScroll:true});
    // Changing tables from the sticky rail should never land halfway down the new fields.
    if (picker.offsetWidth || heading.getBoundingClientRect().top < 12) {
      heading.scrollIntoView({block:'start'});
    } else if (!keepListFocus) heading.scrollIntoView({block:'nearest'});
  }
  function choose(name, focusList = false) {
    if (!tables.has(name)) return;
    current = name;
    showAll = false;
    view = 'fields';
    render();
    if (focusList) list.querySelector('[aria-pressed=true]')?.focus({preventScroll:true});
    focusDetail(focusList);
  }
  function moveTo(name) {
    if (!tables.has(name)) return;
    if (current && current !== name) {
      history.push({name:current,query:search.value,category:category.value,view,showAll});
      if (history.length > 20) history.shift();
    }
    search.value = category.value = '';
    if (dialog.open) dialog.close();
    choose(name);
  }
  async function refresh() {
    if (loading) return;
    loading = true;
    $('#db-refresh').disabled = true;
    $('#db-refresh').innerHTML = `${icon('refresh')} 读取中…`;
    $('#db-error').hidden = true;
    try {
      const {database,tables:rows,observed_at} = await ctx.api('/database/catalog');
      const selectedCategory = category.value;
      const groups = [...new Set(rows.map(t=>t.category))];
      const count = rows.reduce((n,t)=>n + t.fields.length,0);
      tables = new Map(rows.map(t=>[t.name,t]));
      if (history.some(item=>!tables.has(item.name))) history.length = 0;
      category.replaceChildren(new Option('全部分组',''),...groups.map(g=>new Option(g,g)));
      if (groups.includes(selectedCategory)) category.value = selectedCategory;
      $('#db-identity').innerHTML = `<strong>${html(database.engine)} · ${html(database.name)}</strong>
        <span>${num(rows.length)} 张表</span><span>${num(count)} 个字段</span>`;
      $('#db-meta').textContent = [`引擎版本 ${database.sqlite_version}`,`结构版本 ${database.schema_version}`,timestamp(observed_at)].filter(Boolean).join(' · ');
      $('#db-workspace').hidden = false;
      const selected = root.contains(document.activeElement) ? document.activeElement : null;
      render();
      if (!active()) return;
      if (selected?.hasAttribute('data-table')) list.querySelector('[aria-pressed=true]')?.focus({preventScroll:true});
      else if (selected?.hasAttribute('data-view')) detail.querySelector('[aria-pressed=true]')?.focus({preventScroll:true});
      else if (selected?.hasAttribute('data-jump') && !dialog.open) focusDetail();
    } catch (error) {
      if ($('#db-workspace').hidden) $('#db-identity').textContent = '未能读取数据库结构';
      $('#db-error').textContent = `读取未完成。${inspectionMessage(error)}${!$('#db-workspace').hidden ? '下方保留上次读取的结果。' : ''}请稍后点击「刷新结构」重试，或运行自检。`;
      $('#db-error').hidden = false;
    } finally {
      loading = false;
      $('#db-refresh').disabled = false;
      $('#db-refresh').innerHTML = `${icon('refresh')} 刷新结构`;
    }
  }

  function filterChecks(status) {
    $('#db-filters').querySelectorAll('button').forEach(button => {
      button.setAttribute('aria-pressed', String(button.dataset.status===status));
    });
    const visible = checks.filter(item=>status==='all' || item.status===status);
    $('#db-health-results').innerHTML = visible.length
      ? visible.map(item=>checkCard(item,tables)).join('')
      : '<p class="settings-empty">该状态下暂无检查项。</p>';
    $('.db-body').scrollTop = 0;
  }
  function showHealth() {
    if (!dialog.open) dialog.showModal();
    $('#db-health-title').focus({preventScroll:true});
    $('.db-body').scrollTop = 0;
  }
  async function runCheck() {
    showHealth();
    if (checking) return;
    checking = true;
    checks = [];
    $('#db-recent').hidden = false;
    $('#db-rerun').disabled = true;
    $('#db-recent span').textContent = $('#db-health-summary').textContent = '正在检查数据库…';
    $('#db-checked-at').textContent = '';
    $('#db-filters').replaceChildren();
    $('#db-health-results').innerHTML = '<div class="settings-state"><span class="settings-spinner" aria-hidden="true"></span>正在检查数据库…</div>';
    try {
      const {checks:rows,checked_at} = await ctx.api('/database/check',{body:{},timeout:20000});
      if (!Array.isArray(rows) || !rows.length || rows.some(row=>!statuses.has(row.status))) throw new Error();
      const totals = [...statuses].map(([id,label])=>[id,label,rows.filter(row=>row.status===id).length]);
      checks = totals.flatMap(([id])=>rows.filter(row=>row.status===id));
      const summary = totals.filter(([, ,n])=>n).map(([,label,n])=>`${n} 项${label}`).join(' · ');
      $('#db-recent span').textContent = '上次自检：'+summary;
      $('#db-health-summary').textContent = `共 ${rows.length} 项。各项命中数独立统计，同一记录可能多次命中。`;
      $('#db-checked-at').textContent = timestamp(checked_at);
      $('#db-filters').innerHTML = [['all','全部',rows.length],...totals].map(([id,label,n])=>
        `<button type="button" data-status="${id}"${n?'':' disabled'}>${label} ${n}</button>`).join('');
      filterChecks('all');
    } catch(error) {
      $('#db-recent span').textContent = '上次自检未完成';
      const message = inspectionMessage(error) ? '自检未完成。'+inspectionMessage(error) : error.status===403 ?
        '自检未完成。请保存配置草稿后重新打开配置中心，再试一次。' :
        '自检未完成，无法判断数据库是否正常。请确认本机服务可用，稍后重新自检。';
      $('#db-health-summary').textContent = message;
      $('#db-health-results').innerHTML = '<div class="settings-state" data-tone="error" role="alert"></div>';
      $('#db-health-results').firstElementChild.textContent = message;
    } finally {
      checking = false;
      $('#db-rerun').disabled = false;
    }
  }
  $('#db-refresh').onclick = refresh;
  $('#db-check').onclick = $('#db-rerun').onclick = runCheck;
  $('#db-report').onclick = () => {
    if (checks.length) filterChecks($('#db-filters [aria-pressed=true]')?.dataset.status || 'all');
    showHealth();
  };
  $('#db-close').onclick = () => dialog.close();
  $('#db-clear').onclick = () => {
    search.value = category.value = '';
    resetFilters();
    search.focus();
  };
  search.oninput = event => { if (!event.isComposing) resetFilters(); };
  search.oncompositionend = resetFilters;
  category.onchange = resetFilters;
  picker.onchange = () => { history.length = 0; choose(picker.value); };
  root.addEventListener('click',event => {
    const button = event.target.closest('button');
    if (!button) return;
    const data = button.dataset;
    if ('table' in data) {
      history.length = 0;
      choose(data.table,true);
    } else if (data.view) {
      view = data.view;
      render();
      detail.querySelector('[aria-pressed=true]').focus({preventScroll:true});
    } else if ('allFields' in data) {
      showAll = true;
      render();
      detail.querySelector('[data-view=fields]').focus({preventScroll:true});
    } else if ('jump' in data) {
      moveTo(data.jump);
    } else if ('backTable' in data && history.length) {
      const old = history.pop();
      current = old.name;
      search.value = old.query;
      category.value = old.category;
      view = old.view;
      showAll = old.showAll;
      render();
      focusDetail();
    } else if (data.status) filterChecks(data.status);
  });
  list.onkeydown = event => {
    if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    const buttons = [...list.querySelectorAll('[data-table]')];
    const index = buttons.indexOf(event.target);
    const next = {ArrowDown:index+1,ArrowUp:index-1,Home:0,End:buttons.length-1}[event.key];
    if (index < 0 || !Number.isInteger(next)) return;
    event.preventDefault();
    history.length = 0;
    choose(buttons[Math.max(0,Math.min(next,buttons.length-1))].dataset.table,true);
  };
  search.onkeydown = event => {
    if (!current || event.isComposing) return;
    if (event.key==='Enter') { event.preventDefault(); focusDetail(); }
    if (event.key==='ArrowDown') {
      event.preventDefault();
      (picker.offsetWidth ? picker : list.querySelector('[aria-pressed=true]'))?.focus();
    }
  };
  document.addEventListener('keydown',event => {
    if (event.key!=='/' || !active() || dialog.open || !search.offsetWidth || event.defaultPrevented ||
        event.altKey || event.ctrlKey || event.metaKey || event.target.isContentEditable ||
        event.target.closest('input,textarea,select')) return;
    event.preventDefault();
    search.focus();
    search.select();
  });
  document.addEventListener('visibilitychange',() => { if (active() && !dialog.open) refresh(); });
  await refresh();
  return refresh;
}

