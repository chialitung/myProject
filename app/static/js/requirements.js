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
  const currentTime = () => {
    const now = new Date();
    return new Date(now - now.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  };

  function choices(id, label, values) {
    const old = el(id).value;
    el(id).innerHTML = option('', label) + values.map(([v, t]) => option(v, t)).join('');
    el(id).value = old;
  }

  function accept(snapshot) {
    const data = repository.accept(snapshot);
    modules = new Map(data.modules.map(m => [m.id, BoardText.plain(m.name) + (m.archived ? '（已归档）' : '')]));
    items = data.requirementPool?.items || [];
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

  function table(rows) {
    return `<table><thead><tr>${['需求标题','所属模块','状态','目标版本','提出人','提出时间'].map(t=>'<th>'+t+'</th>').join('')}</tr></thead><tbody>` +
      rows.map(r => `<tr data-id="${r.id}"><td><button>${esc(r.title)}</button></td><td>${esc(moduleName(r.moduleId))}</td>
      <td><span class="badge ${r.status}">${states[r.status]}</span></td><td>${esc(r.version||'—')}</td>
      <td>${esc(r.requester)}</td><td>${esc(r.proposedAt.replace('T',' ').slice(0,16))}</td></tr>`).join('') +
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
      for (const [m, list] of groups) html += `<h3 class="group">${esc(moduleName(m))} · ${list.length}</h3>` +
        table(list);
    } else html = table(rows);
    el('results').innerHTML = html;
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

  function openItem(id) {
    if (dirty() && !confirm('放弃尚未保存的修改？')) return;
    creating = !id;
    draft = creating ? {
      id: crypto.randomUUID(),
      moduleId: el('module').value || '',
      status: 'review',
      proposedAt: currentTime()
    } : structuredClone(items.find(r => r.id === id));
    edges = links.filter(e => e.from === id || e.to === id);
    el('dt').textContent = creating ? '新增需求' : '需求详情';
    el('editError').textContent = '';
    choices('moduleId', '请选择模块', [...modules]);
    el('moduleId').value = draft.moduleId;
    for (const k of fields) el(k).value = draft[k] || '';
    el('target').value = draft.version || '';
    el('history').hidden = !id;
    el('organize').hidden = !creating;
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
  el('edit').onsubmit = async e => {
    e.preventDefault();
    if (saving) return;
    const data = read(),
      item = data.item;
    item.title = item.title.trim();
    item.requester = item.requester.trim();
    item.reason = item.reason.trim();
    const error = el('editError');
    for (const [id, name] of [
        ['title', '需求标题'],
        ['moduleId', '所属模块'],
        ['requester', '提出人'],
        ['proposedAt', '提出时间'],
        ['target', '目标版本'],
        ['reason', '废弃原因'],
        ['description', '需求描述']
      ]) {
      if ((id === 'description' || !el(id).closest('[hidden]')) && !el(id).value.trim()) {
        error.textContent = '请填写' + name;
        el(id).focus();
        return;
      }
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
    <small>${i?'':'初版 · '}${esc(p.date)}</small><button type="button" class="ai-wand" data-act="merge" data-ai-tip="AI融合" aria-label="AI 融合进展"></button>
    <button type="button" class="link" data-act="edit">编辑</button>${i?'<button type="button" class="link" data-act="delete">删除</button>':''}</div>
    <div class="rich-display">${BoardText.render(p.body)}</div></article>`).reverse().join('');
  }

  function editEntry(i) {
    editing = i;
    el('entryTitle').textContent = i < 0 ? '新增进展' : '编辑进展';
    el('entry').querySelector('.error').textContent = '';
    el('day').value = draft.progress[i]?.date || currentTime().slice(0, 10);
    el('body').value = draft.progress[i]?.body || '';
    el('entry').showModal();
    el('body').focus();
  }
  el('append').onclick = () => editEntry(-1);
  el('entries').onclick = e => {
    const act = e.target.dataset.act;
    if (!act) return;
    const i = +e.target.closest('article').dataset.index;
    if (act === 'edit') editEntry(i);
    if (act === 'merge') preview(draft.progress[i]);
    if (act === 'delete' && i && confirm('删除这条进展？最新需求描述保持不变。')) {
      draft.progress.splice(i, 1);
      paintEntries();
    }
  };
  el('keep').onclick = () => {
    const date = el('day').value,
      body = el('body').value;
    if (!date || !body.trim()) {
      el('entry').querySelector('.error').textContent = '请填写记录日期和进展内容';
      return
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
  // Highlight the changed span without injecting any model-generated markup.
  function difference(original, result) {
    let start = 0,
      end = 0;
    while (start < Math.min(original.length, result.length) && original[start] === result[start]) start++;
    while (end < Math.min(original.length, result.length) - start && original.at(-end - 1) === result.at(-end -
        1)) end++;
    const paint = (text, tag) => esc(text.slice(0, start)) + '<' + tag + '>' + esc(text.slice(start, text
      .length - end)) + '</' + tag + '>' + esc(text.slice(text.length - end));
    el('before').innerHTML = paint(original, 'mark');
    el('delta').innerHTML = original === result ? '内容无变化' : '新内容 · ' + paint(result, 'ins');
    el('apply').disabled = !result.trim() || original === result;
  }
  let requestId = 0;

  function preview(progress) {
    const dialog = el('preview'),
      error = dialog.querySelector('.error');
    const description = el('description').value;
    if (!description.trim()) {
      el('editError').textContent = '请先填写需求描述';
      return
    }
    const body = progress ? {
      description,
      progress: progress.body
    } : {
      description
    };
    const same = () => el('description').value === description && (!progress || draft.progress.some(p => p.id ===
      progress.id && p.body === body.progress));
    el('aiTitle').textContent = progress ? 'AI 融合进展' : 'AI 整理描述';
    el('notice').textContent = '生成时将向 DeepSeek 发送当前描述' + (progress ? '和本条进展。' : '。') + '确认后请保存需求。';
    el('before').textContent = description;
    el('after').value = '';
    el('delta').textContent = '';
    el('generate').disabled = false;
    el('generate').textContent = '生成预览';
    el('apply').disabled = el('after').disabled = true;
    error.textContent = '';
    el('after').oninput = () => difference(description, el('after').value);
    el('generate').onclick = async () => {
      const id = ++requestId;
      el('generate').disabled = el('apply').disabled = el('after').disabled = true;
      el('generate').textContent = '生成中…';
      error.textContent = '';
      try {
        const r = await repository.request('/requirements/ai/preview', {
          body: JSON.stringify(body),
          timeout: 35000
        });
        if (!dialog.open || id !== requestId) return;
        if (!same()) throw Error('原内容已变化，请重新打开预览。');
        el('after').value = r.text;
        el('after').disabled = false;
        difference(description, r.text);
      } catch (e) {
        if (id === requestId) error.textContent = e.message
      } finally {
        if (id === requestId) {
          el('generate').disabled = false;
          el('generate').textContent = '重新生成'
        }
      }
    };
    el('apply').onclick = () => {
      if (!same()) {
        error.textContent = '原内容已变化，请重新打开预览。';
        return
      }
      el('description').value = el('after').value;
      dialog.close();
      el('description').focus();
    };
    dialog.showModal();
  }
  el('preview').onclose = () => requestId++;
  el('organize').onclick = () => preview();
  for (const id of ['description', 'body']) BoardText.mount(el(id));
  repository.request('/stakeholders').then(({
    people
  }) => {
    el('people').innerHTML = people.filter(p => p.active).map(p => option(p.name, p.name)).join('');
  }).catch(() => {
    /* Free text remains available. */ });
  window.addEventListener('focus', load);
  drawer.addEventListener('close', load);
  load();
})();
