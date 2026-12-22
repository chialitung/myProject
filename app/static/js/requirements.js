'use strict';
(() => {
  const el = id => document.getElementById(id);
  const esc = v => String(v ?? '').replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');
  const option = (v, t) => `<option value="${esc(v)}">${esc(t)}</option>`;
  const states = {
    review: '待评估',
    deferred: '暂缓',
    scheduled: '已进版',
    discarded: '已废弃'
  };
  const types = {
    contains: ['包含子功能', '隶属于'],
    depends: ['依赖', '被依赖'],
    evolves: ['演进自', '后续演进'],
    replaces: ['取代', '被取代'],
    duplicate: ['重复于', '有重复提报']
  };
  let items = [],
    links = [],
    modules = new Map(),
    status = '',
    grouped = false,
    ready = false;
  let draft, creating, edges, initial, saving = false,
    pending, editing, cross = false,
    loading = false;
  const drawer = el('drawer');
  const moduleName = id => modules.get(+id) || '';
  const today = () => {
    const now = new Date();
    return new Date(now - now.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
  };

  function choices(id, label, values) {
    const old = el(id).value;
    el(id).innerHTML = option('', label) + values.map(([v, t]) => option(v, t)).join('');
    el(id).value = old;
  }

  function accept(snapshot) {
    const data = repository.accept(snapshot);
    modules = new Map(data.modules.map(m => [m.id, BoardText.plain(m.name) + (m.archived ? '（已归档）' : '')]));
    items = (data.requirementPool?.items || []).map(item => ({
      ...item, proposedAt: item.proposedAt.slice(0, 10)
    }));
    links = data.requirementPool?.links || [];
    choices('module', '全部模块', [...modules]);
    for (const [id, key, label] of [
        ['person', 'requester', '全部提出人'],
        ['version', 'version', '全部版本']
      ]) {
      choices(id, label, [...new Set(items.map(r => r[key]).filter(Boolean))].sort().map(v => [v, v]));
    }
    el('add').disabled = !modules.size;
    el('sync').textContent = '已同步';
    ready = true;
    render();
  }
  async function load() {
    if (loading || drawer.open) return;
    loading = true;
    try {
      const snapshot = await repository.load(ready);
      if (!drawer.open && !snapshot.unchanged && snapshot.revision >= repository.revision) accept(snapshot);
      else if (snapshot.unchanged && !el('sync').textContent.startsWith('已保存')) el('sync').textContent = '已同步';
    } catch (e) {
      el('sync').textContent = e.message + ' 请刷新重试';
    } finally {
      loading = false;
    }
  }
  const filteredRows = () => items.filter(r =>
    (!el('module').value || r.moduleId === +el('module').value) &&
    (!el('person').value || r.requester === el('person').value) &&
    (!el('version').value || r.version === el('version').value) &&
    (r.title + ' ' + r.description).toLowerCase().includes(el('search').value.trim().toLowerCase()));

  const selected = new Set();
  let visible = [], downloading = false;

  function syncSelection() {
    const all = el('selectAll');
    all.disabled = !visible.length;
    all.checked = visible.length > 0 && selected.size === visible.length;
    all.indeterminate = selected.size > 0 && !all.checked;
    el('selectedCount').textContent = '已选 ' + selected.size + ' 条';
    el('download').disabled = downloading || !selected.size;
    for (const group of el('results').querySelectorAll('[data-group]')) {
      const boxes = group.closest('h3').nextElementSibling.querySelectorAll('[data-select]');
      const count = Array.from(boxes).filter(box => box.checked).length;
      group.checked = count === boxes.length;
      group.indeterminate = count > 0 && !group.checked;
    }
  }

  function selectRows(container, checked) {
    for (const box of container.querySelectorAll('[data-select]')) {
      box.checked = checked;
      if (checked) selected.add(box.dataset.select);
      else selected.delete(box.dataset.select);
    }
    syncSelection();
  }

  el('selectAll').onchange = e => selectRows(el('results'), e.target.checked);
  el('results').onchange = e => {
    const box = e.target;
    if (box.hasAttribute('data-group')) selectRows(box.closest('h3').nextElementSibling, box.checked);
    else if (box.hasAttribute('data-select')) selectRows(box.closest('tr'), box.checked);
  };
  el('download').onclick = async () => {
    const ids = visible.filter(id => selected.has(id));
    if (!ids.length || downloading) return;
    downloading = true;
    syncSelection();
    el('downloadError').textContent = '';
    el('download').textContent = '正在生成…';
    try {
      const blob = await repository.request('/requirements/export', {
        body: JSON.stringify({ids, boardKey: repository.boardKey}), binary: true, timeout: 60000
      });
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = `需求清单_${today()}_${ids.length}条.xlsx`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 30000);
    } catch (err) {
      el('downloadError').textContent = err.status === 404
        ? '当前服务未加载 Excel 导出功能，请重启看板服务后刷新页面。' : err.message;
    } finally {
      downloading = false;
      el('download').textContent = '下载 Excel';
      syncSelection();
    }
  };

  function table(rows) {
    return `<table><thead><tr>${['需求标题','所属模块','状态','目标版本','提出人','提出日期'].map(t=>'<th>'+t+'</th>').join('')}</tr></thead><tbody>` +
      rows.map(r => `<tr data-id="${r.id}"><td><div class="item-title"><input type="checkbox" data-select="${r.id}" aria-label="选择需求 ${esc(r.title)}" ${selected.has(r.id)?'checked':''}><button>${esc(r.title)}</button></div></td><td>${esc(moduleName(r.moduleId))}</td>
      <td><span class="badge ${r.status}">${states[r.status]}</span></td><td>${esc(r.version||'—')}</td>
      <td>${esc(r.requester)}</td><td>${esc(r.proposedAt)}</td></tr>`).join('') +
      '</tbody></table>';
  }

  function render() {
    const all = filteredRows();
    el('tabs').innerHTML = Object.entries({
      '': '全部',
      ...states
    }).map(([k, t]) =>
      `<button data-tab="${k}" aria-pressed="${status===k}">${t}<span>${all.filter(r=>!k||r.status===k).length}</span></button>`
      ).join('');
    const order = el('order').value;
    const rows = all.filter(r => !status || r.status === status).reverse().sort((a, b) => order === 'title' ? a
      .title.localeCompare(b.title, 'zh-CN') : a.proposedAt.localeCompare(b.proposedAt) * (order === 'asc' ?
        1 : -1));
    el('count').textContent = rows.length + ' 条';
    el('group').setAttribute('aria-pressed', grouped);
    let html = '';
    if (!rows.length) html =
      `<div class="empty">${!modules.size?'请先在项目看板的「管理模块」中创建模块。':items.length?'没有匹配的需求，请调整筛选条件。':'暂无需求，点击「新增需求」记录第一条需求。'}</div>`;
    else if (grouped) {
      const groups = new Map();
      for (const r of rows) {
        if (!groups.has(r.moduleId)) groups.set(r.moduleId, []);
        groups.get(r.moduleId).push(r);
      }
      for (const [m, list] of groups) html += `<h3 class="group"><label><input type="checkbox" data-group aria-label="全选模块 ${esc(moduleName(m))}">${esc(moduleName(m))} · ${list.length}</label></h3>` +
        table(list);
    } else html = table(rows);
    el('results').innerHTML = html;
    visible = Array.from(el('results').querySelectorAll('[data-select]'), box => box.dataset.select);
    const inScope = new Set(visible);
    for (const id of selected) if (!inScope.has(id)) selected.delete(id);
    syncSelection();
  }
  el('filters').oninput = render;
  el('tabs').onclick = e => {
    const btn = e.target.closest('[data-tab]');
    if (btn) {
      status = btn.dataset.tab;
      render();
      el('tabs').querySelector('[aria-pressed=true]').focus();
    }
  };
  el('group').onclick = () => {
    grouped = !grouped;
    render()
  };
  el('reset').onclick = () => {
    for (const id of ['search', 'module', 'person', 'version']) el(id).value = '';
    status = '';
    grouped = false;
    el('order').value = 'desc';
    render();
  };
  el('results').onclick = e => {
    if (e.target.matches('[data-select]')) return;
    const tr = e.target.closest('[data-id]');
    if (tr) openItem(tr.dataset.id)
  };
  el('add').onclick = () => openItem();
  el('status').innerHTML = Object.entries(states).map(([k, t]) => option(k, t)).join('');

  function showFields() {
    const s = el('status').value;
    el('targetBox').hidden = s !== 'scheduled';
    el('reasonBox').hidden = s !== 'discarded';
    el('target').required = s === 'scheduled';
    el('reason').required = s === 'discarded';
  }
  el('status').onchange = showFields;
  el('edit').oninput = () => {
    if (!saving) el('editError').textContent = ''
  };
  const fields = ['title', 'requester', 'proposedAt', 'status', 'description', 'reason'];

  function read() {
    const item = {
      ...draft,
      moduleId: +el('moduleId').value,
      version: el('target').value.trim()
    };
    for (const k of fields) item[k] = el(k).value;
    if (item.status !== 'scheduled') item.version = '';
    if (item.status !== 'discarded') item.reason = '';
    return {
      create: creating,
      item,
      links: edges
    };
  }

  function dirty() {
    return drawer.open && (JSON.stringify(read()) !== initial || el('entry').open);

  }

  function openItem(id, prefill) {
    if (dirty() && !confirm('放弃尚未保存的修改？')) return;
    creating = !id;
    draft = creating ? {
      id: crypto.randomUUID(),
      moduleId: el('module').value || '',
      status: 'review',
      proposedAt: today()
    } : structuredClone(items.find(r => r.id === id));
    edges = links.filter(e => e.from === id || e.to === id);
    el('dt').textContent = creating ? '新增需求' : '需求详情';
    el('editError').textContent = '';
    choices('moduleId', '请选择模块', [...modules]);
    el('moduleId').value = draft.moduleId;
    for (const k of fields) el(k).value = draft[k] || '';
    el('target').value = draft.version || '';
    if (prefill) {
      for (const [key, domId] of [['title','title'],['requester','requester'],['description','description'],['version','target']]) {
        if (prefill[key]) el(domId).value = String(prefill[key]);
      }
      if (prefill.proposedAt) el('proposedAt').value = String(prefill.proposedAt).slice(0, 10);
      if (prefill.moduleId && modules.has(+prefill.moduleId)) el('moduleId').value = String(prefill.moduleId);
    }
    el('history').hidden = !id;
    aiState.clear();
    updateRestore();
    showFields();
    paintEntries();
    paintLinks();
    initial = JSON.stringify(read());
    pending = null;
    if (!drawer.open) drawer.showModal();
    drawer.querySelector('.scroll').scrollTop = 0;
    el('title').focus();
  }

  function dismiss(dialog) {
    if (dialog === el('entry')) {
      const old = draft.progress[editing];
      if ((el('body').value !== (old?.body || '') || (old && el('day').value !== old.date)) && !confirm(
          '放弃本次进展修改？')) return;
    }
    if (dialog === drawer && (saving || (dirty() && !confirm('放弃尚未保存的修改？')))) return;
    dialog.close();
  }
  for (const dialog of document.querySelectorAll('dialog')) {
    dialog.oncancel = e => {
      e.preventDefault();
      dismiss(dialog)
    };
    for (const close of dialog.querySelectorAll('.close')) close.onclick = () => dismiss(dialog);
  }
  window.addEventListener('beforeunload', e => {
    if (dirty() || saving) {
      e.preventDefault();
      e.returnValue = ''
    }
  });
  function applySuggestedField(name, value) {
    const map = {title:'title', moduleId:'moduleId', requester:'requester', proposedAt:'proposedAt', description:'description', version:'target', reason:'reason', status:'status'};
    const input = map[name] && el(map[name]);
    if (!input) throw new Error('找不到可填写的字段');
    if (name === 'moduleId') {
      if (![...input.options].some(o => o.value === String(value))) throw new Error('所属模块不存在');
      input.value = String(value);
    } else {
      input.value = String(value);
    }
    input.dispatchEvent(new Event('input', {bubbles:true}));
    input.dispatchEvent(new Event('change', {bubbles:true}));
  }
  function displaySuggestedField(name, value) {
    if (name === 'moduleId') return modules.get(+value) || '';
    return value;
  }
  function buildRequirementCheckRecord(item) {
    return {
      title:item.title || '', description:item.description || '', requester:item.requester || '',
      proposedAt:item.proposedAt || '', moduleId:Number(item.moduleId) || null,
      status:item.status || 'review', version:item.version || '', reason:item.reason || '',
    };
  }
  el('edit').onsubmit = async e => {
    e.preventDefault();
    if (saving) return;
    let data = read(),
      item = data.item;
    item.title = item.title.trim();
    item.requester = item.requester.trim();
    item.reason = item.reason.trim();
    const error = el('editError');
    const validate = () => {
      for (const [id, name] of [
          ['title', '需求标题'],
          ['moduleId', '所属模块'],
          ['requester', '提出人'],
          ['proposedAt', '提出日期'],
          ['target', '目标版本'],
          ['reason', '废弃原因'],
          ['description', '需求描述']
        ]) {
        if ((id === 'description' || !el(id).closest('[hidden]')) && !el(id).value.trim()) {
          error.textContent = '请填写' + name;
          el(id).focus();
          return false;
        }
      }
      return true;
    };
    if (!validate()) return;
    if (creating && typeof BoardRecordCheck !== 'undefined') {
      const answer = await BoardRecordCheck.open({
        kind: 'requirement',
        record: buildRequirementCheckRecord(item),
        adapters: {apply: applySuggestedField, display: displaySuggestedField},
      });
      if (answer.action !== 'confirm') return;
      data = read();
      item = data.item;
      item.title = item.title.trim();
      item.requester = item.requester.trim();
      item.reason = item.reason.trim();
      for (const rel of answer.relations || []) {
        const target = String(rel.key || '').replace(/^requirement:/, '');
        if (!target || target === item.id || !types[rel.type]) continue;
        const from = rel.direction === 'old_to_new' ? target : item.id;
        const to = rel.direction === 'old_to_new' ? item.id : target;
        if (!edges.some(x => x.from === from && x.to === to && x.type === rel.type)) edges.push({from, to, type:rel.type});
      }
      paintLinks();
      if (!validate()) return;
    }
    const key = JSON.stringify(data);
    if (pending?.key !== key) pending = {
      key,
      submit: repository.command('/mutations', {
        ops: [{
          op: 'save_requirement',
          data
        }]
      })
    };
    saving = true;
    el('edit').inert = true;
    error.textContent = '正在保存…';
    try {
      accept(await pending.submit());
      drawer.close();
      el('sync').textContent = el('results').querySelector('[data-id="' + item.id + '"]') ? '需求已保存' :
        '已保存，当前筛选条件下不可见';
    } catch (err) {
      error.textContent = err.message;
      if (err.status === 412) {
        const exportBtn = document.createElement('button');
        exportBtn.type = 'button';
        exportBtn.className = 'btn';
        exportBtn.textContent = '导出草稿';
        exportBtn.onclick = () => {
          const a = document.createElement('a');
          a.href = URL.createObjectURL(new Blob([JSON.stringify(read(), null, 2)], {
            type: 'application/json'
          }));
          a.download = '需求草稿.json';
          a.click();
          setTimeout(() => URL.revokeObjectURL(a.href), 1000)
        };
        error.append(' 请保留草稿并刷新核对。', exportBtn);
      }
    } finally {
      saving = false;
      el('edit').inert = false;
    }
  };

  function paintEntries() {
    el('entries').innerHTML = (draft.progress || []).map((p, i) => `<article data-index="${i}"><div class="row">
    <small>${i?'':'初版 · '}${esc(p.date)}</small><button type="button" class="ai-wand" data-act="merge" data-ai-tip="AI融合" aria-label="AI 融合进展，发送描述、进展及关联需求至 DeepSeek，按量计费"></button>
    <button type="button" class="link" data-act="edit">编辑</button>${i?'<button type="button" class="link" data-act="delete">删除</button>':''}</div>
    <div class="rich-display">${BoardText.render(p.body)}</div></article>`).reverse().join('');
  }

  function editEntry(i) {
    editing = i;
    el('entryTitle').textContent = i < 0 ? '新增进展' : '编辑进展';
    el('entry').querySelector('.error').textContent = '';
    el('day').value = draft.progress[i]?.date || today();
    el('body').value = draft.progress[i]?.body || '';
    aiState.delete('body');
    updateEntryRestore();
    el('entry').showModal();
    el('body').focus();
  }
  el('append').onclick = () => editEntry(-1);
  el('entries').onclick = e => {
    const act = e.target.dataset.act;
    if (!act) return;
    const i = +e.target.closest('article').dataset.index;
    if (act === 'edit') editEntry(i);
    if (act === 'merge') previewFusion(draft.progress[i]);
    if (act === 'delete' && i && confirm('删除这条进展？最新需求描述保持不变。')) {
      draft.progress.splice(i, 1);
      paintEntries();
    }
  };
  el('keep').onclick = async () => {
    let date = el('day').value,
      body = el('body').value;
    if (!date || !body.trim()) {
      el('entry').querySelector('.error').textContent = '请填写记录日期和进展内容';
      return
    }
    if (editing < 0 && typeof BoardRecordCheck !== 'undefined') {
      const answer = await BoardRecordCheck.open({
        kind: 'progress',
        record: {date, body:body.trim()},
        owner: {kind:'requirement', id:draft.id},
        previous: (draft.progress || []).map(p => p.body),
        adapters: {
          apply(name, value) {
            if (name === 'date') {
              el('day').value = value;
              el('day').dispatchEvent(new Event('input', {bubbles:true}));
            }
          },
        },
        allowRelations: false,
      });
      if (answer.action !== 'confirm') return;
      date = el('day').value;
      body = el('body').value;
      if (!date || !body.trim()) {
        el('entry').querySelector('.error').textContent = '请填写记录日期和进展内容';
        return
      }
    }
    if (editing < 0) draft.progress.push({
      date,
      body,
      id: crypto.randomUUID()
    });
    else Object.assign(draft.progress[editing], {
      date,
      body
    });
    paintEntries();
    el('entry').close();
  };

  function paintLinks() {
    el('links').innerHTML = edges.map((edge, i) => {
      const forward = edge.from === draft.id;
      const other = items.find(r => r.id === (forward ? edge.to : edge.from));
      return `<div class="row"><button type="button" data-open="${other.id}"><small>${types[edge.type][forward?0:1]} · ${esc(moduleName(other.moduleId))}</small><br>${esc(other.title)}</button><button type="button" class="link" data-remove="${i}">解除</button></div>`;
    }).join('') || '<small>暂无关联</small>';
  }
  el('links').onclick = e => {
    const btn = e.target.closest('button');
    if (!btn) return;
    if (btn.dataset.open) openItem(btn.dataset.open);
    else if (confirm('解除双方的关联？')) {
      edges.splice(+btn.dataset.remove, 1);
      paintLinks()
    }
  };
  el('kind').innerHTML = Object.entries(types).map(([k, t]) => t.map((v, i) => option(k + ':' + i, v)).join(''))
    .join('');

  function edgeTo(id) {
    const [type, direction] = el('kind').value.split(':');
    return direction === '0' ? {
      from: draft.id,
      to: id,
      type
    } : {
      from: id,
      to: draft.id,
      type
    };
  }

  function matches() {
    el('range').textContent = cross ? '全部模块' : moduleName(el('moduleId').value);
    el('cross').textContent = cross ? '仅当前模块' : '跨模块查找';
    const q = el('query').value.trim().toLowerCase();
    el('matches').innerHTML = items.filter(r => r.id !== draft.id && (cross || r.moduleId === +el('moduleId')
      .value) && r.title.toLowerCase().includes(q)).map(r => {
      const a = edgeTo(r.id);
      const linked = edges.some(b => b.from === a.from && b.to === a.to && b.type === a.type);
      return `<button class="row" data-link="${r.id}" ${linked?'disabled':''}>${esc(r.title)}${linked?' · 已关联':''}<small>${esc(moduleName(r.moduleId))} · ${states[r.status]}</small></button>`;
    }).join('') || '<p class="empty">没有匹配的其他需求</p>';
  }
  el('connect').onclick = () => {
    if (!el('moduleId').value) {
      el('editError').textContent = '请先选择所属模块';
      el('moduleId').focus();
      return
    }
    cross = false;
    el('query').value = '';
    el('kind').selectedIndex = 0;
    matches();
    el('picker').showModal();
  };
  el('query').oninput = matches;
  el('kind').onchange = matches;
  el('cross').onclick = () => {
    cross = !cross;
    matches()
  };
  el('matches').onclick = e => {
    const btn = e.target.closest('button');
    if (!btn || btn.disabled) return;
    edges.push(edgeTo(btn.dataset.link));
    paintLinks();
    el('picker').close();
  };
  const aiState = new Map();
  const updateRestore = BoardAnalysis.bindRestore(drawer.querySelector('[data-ai-restore]'), el('description'), aiState);

  const entry = el('entry');
  const updateEntryRestore = BoardAnalysis.bindRestore(entry.querySelector('[data-ai-restore]'), el('body'), aiState);

  function optimize(field, dialog, error, label) {
    const original = field.value, current = draft, index = editing;
    if (!original.trim()) {
      error.textContent = '请先填写' + label;
      field.focus();
      return;
    }
    error.textContent = '';
    // 需求正文使用通用审查，不依赖服务端的看板记录字段列表。
    BoardAnalysis.open({mode:'review', text:original}, output => {
      if (!dialog.open || draft !== current || field.value !== original ||
          (dialog === entry && editing !== index)) throw Error('内容已变化，请重新核对');
      aiState.set(field.id, {original, output});
      field.value = output;
      field.dispatchEvent(new Event('input', {bubbles:true}));
    });
  }
  el('organize').onclick = () => optimize(el('description'), drawer, el('editError'), '需求描述');
  el('optimize-entry').onclick = () => optimize(el('body'), entry, entry.querySelector('.error'), '进展内容');
  el('body').oninput = () => { entry.querySelector('.error').textContent = ''; };

  function previewFusion(progress) {
    const description = el('description').value;
    if (!description.trim()) {
      el('editError').textContent = '请先填写需求描述';
      return;
    }
    const current = draft, revision = repository.revision, body = progress.body;
    BoardAnalysis.open({mode:'fusion', root:'requirement:'+draft.id, text:description, progress:body}, async text => {
      const snapshot = await repository.load();
      if (!drawer.open || draft !== current || el('description').value !== description ||
          snapshot.revision !== revision || repository.revision !== revision ||
          !draft.progress.some(p => p.id === progress.id && p.body === body)) throw Error('内容已变化，请重新核对');
      aiState.set('description', {original:description, output:text});
      el('description').value = text;
      el('description').dispatchEvent(new Event('input', {bubbles:true}));
    }, {directFusion:true});
  }
  for (const id of ['description', 'body']) BoardText.mount(el(id));
  repository.request('/stakeholders').then(({
    people
  }) => {
    el('people').innerHTML = people.filter(p => p.active).map(p => option(p.name, p.name)).join('');
  }).catch(() => {
    /* Free text remains available. */ });
  function openQuickItem(item) {
    const f = item.fields || {};
    if (item.kind === 'requirement') {
      openItem(null, f);
      return true;
    }
    if (item.kind === 'progress') {
      const target = String(f.targetKey || '');
      if (!target.startsWith('requirement:')) return false;
      const id = target.slice('requirement:'.length);
      if (!items.some(r => r.id === id)) return false;
      openItem(id);
      editEntry(-1);
      if (f.date) el('day').value = f.date;
      if (f.body) el('body').value = f.body;
      el('day').focus();
      return true;
    }
    if (['task','risk','agenda'].includes(item.kind)) {
      sessionStorage.setItem('tm-board-quick-prefill', JSON.stringify({kind:item.kind, fields:f}));
      location.href = '/';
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
    if (saved.kind === 'requirement') {
      openItem(null, saved.fields);
      return;
    }
    if (saved.kind === 'requirement-progress') {
      const id = String(saved.targetKey || '').replace(/^requirement:/, '');
      if (!items.some(r => r.id === id)) return;
      openItem(id);
      editEntry(-1);
      if (saved.fields.date) el('day').value = saved.fields.date;
      if (saved.fields.body) el('body').value = saved.fields.body;
      el('day').focus();
    }
  }
  const quickButton = document.getElementById('quick-create');
  if (quickButton) quickButton.onclick = () => BoardAnalysis.open({
    mode: 'material',
    quickCreate: {
      resolveModule: id => moduleName(id),
      resolveStage: () => '',
      openItem: openQuickItem,
    },
  });
  window.addEventListener('focus', load);
  drawer.addEventListener('close', load);
  load().then(()=>{
    const id=new URLSearchParams(location.search).get('item');
    if(items.some(r=>r.id===id))openItem(id);
    consumeQuickPrefill();
  });
})();
