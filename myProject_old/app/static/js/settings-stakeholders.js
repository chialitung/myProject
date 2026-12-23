export async function mount(panel, ctx) {
  let {people} = await ctx.api('/stakeholders');
  let editing = null, busy = false, formDirty = false;
  panel.innerHTML = `
    <div class="card stack">
      <div class="sh-toolbar">
        <div class="sh-search">
          <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 5 5"/></svg>
          <input type="search" aria-label="搜索联系人" placeholder="搜索英文姓名或职责">
        </div>
        <button class="btn primary" type="button" data-add>新增联系人</button>
      </div>
      <form class="sh-editor" hidden novalidate>
        <fieldset class="stack">
          <legend class="settings-visually-hidden" data-editor-title>新增联系人</legend>
          <div class="sh-fields">
            <label>英文姓名<input name="person" required maxlength="100" autocomplete="off" placeholder="Alex Smith"></label>
            <label>职责<textarea name="role" required rows="2" maxlength="500" placeholder="负责的业务范围、交付或决策"></textarea></label>
          </div>
          <p class="settings-notice" data-tone="warning">相关职责会用于 DeepSeek 周报分析，请勿填写联系方式或敏感信息。</p>
          <p class="small sh-error" role="alert" hidden></p>
          <div class="form-actions">
            <div class="actions-start"><button type="button" class="btn ghost" data-cancel>取消</button></div>
            <div class="actions-end"><button class="btn primary" type="submit" data-save-person>保存联系人</button></div>
          </div>
        </fieldset>
      </form>
      <div data-people aria-live="polite"></div>
    </div>`;
  const find = selector => panel.querySelector(selector);
  const search = find('[type=search]'), form = find('form'), list = find('[data-people]');
  const name = form.elements.person, role = form.elements.role, error = find('.sh-error');
  BoardText.mount(role);
  function render() {
    find('[data-add]').disabled = busy || !form.hidden;
    find('fieldset').disabled = busy;
    search.disabled = busy;
    const query = search.value.trim().toLowerCase();
    list.replaceChildren();
    let shown = 0;
    for (const p of people) {
      if (![p.name,p.role,...p.aliases].some(s => s.toLowerCase().includes(query))) continue;
      shown++;
      const row = document.createElement('div');
      row.className = 'sh-row';
      const info = document.createElement('div');
      info.className = 'sh-info';
      const title = document.createElement('div');
      title.className = 'sh-name';
      const strong = document.createElement('strong');
      strong.textContent = p.name;
      title.append(strong);
      if (p.reporter || !p.active) {
        const badge = document.createElement('span');
        badge.className = 'sh-badge';
        badge.dataset.muted = String(!p.reporter);
        badge.textContent = p.reporter ? '周报汇报人' : '已停用';
        title.append(badge);
      }
      const desc = document.createElement('div');
      desc.className = 'sh-role rich-display';
      desc.innerHTML = BoardText.render(p.role);
      info.append(title, desc);
      const actions = document.createElement('div');
      actions.className = 'sh-actions';
      row.append(info, actions);
      function action(text, handler, danger = false) {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'btn tiny' + (danger ? ' danger' : '');
        button.textContent = text;
        button.disabled = busy || !form.hidden;
        button.onclick = handler;
        actions.append(button);
      }
      action('编辑', () => edit(p));
      if (!p.reporter) action(p.active ? '停用' : '启用', () => save(p,p.name,p.role,!p.active), p.active);
      list.append(row);
    }
    if (!shown) {
      const empty = document.createElement('p');
      empty.className = 'settings-empty';
      empty.textContent = people.length ? '没有匹配的联系人，请更换关键词。' : '请先添加周报汇报人。';
      list.append(empty);
    }
  }
  function showError(message = '') {
    error.textContent = message;
    error.hidden = !message;
  }
  function edit(p) {
    editing = p;
    formDirty = false;
    name.value = p?.name || '';
    role.value = p?.role || '';
    find('[data-editor-title]').textContent = p ? '编辑联系人' : '新增联系人';
    find('[data-save-person]').textContent = p ? '保存修改' : '保存联系人';
    showError();
    form.hidden = false;
    render();
    name.focus();
  }
  function close() {
    form.hidden = true;
    editing = null;
    formDirty = false;
    showError();
    ctx.setDirty(false);
    render();
  }
  async function save(p, personName, personRole, active) {
    if (busy) return;
    busy = true;
    showError();
    render();
    try {
      ({people} = await ctx.api('/stakeholders',{body:{id:p?.id,revision:p?.revision,name:personName,role:personRole,active}}));
      search.value = '';
      close();
      ctx.toast(p ? '联系人已更新' : '联系人已添加');
    } catch (e) {
      showError(e.message);
      ctx.toast(e.message,true);
    } finally {
      busy = false;
      render();
    }
  }
  form.oninput = () => {
    formDirty = name.value !== (editing?.name || '') || role.value !== (editing?.role || '');
    ctx.setDirty(formDirty);
    if (!error.hidden) showError();
  };
  form.onsubmit = event => {
    event.preventDefault();
    if (!form.reportValidity()) return;
    save(editing,name.value,role.value,editing?.active ?? true);
  };
  const refresh = async () => {
    if (!form.hidden || busy) return;
    const data = await ctx.api('/stakeholders');
    if (form.hidden && !busy) { people = data.people; render(); }
  };
  find('[data-cancel]').onclick = async () => {
    if (busy) return;
    if (formDirty && !await BoardOverlay.confirm({
      title:'放弃联系人修改？', message:'放弃尚未保存的联系人信息？',
      confirmText:'放弃修改', danger:true, className:'mp-confirm', parent:panel
    })) return;
    close();
    refresh().catch(e => ctx.toast(e.message,true));
  };
  find('[data-add]').onclick = () => edit(null);
  search.oninput = render;
  render();
  return refresh;
}
