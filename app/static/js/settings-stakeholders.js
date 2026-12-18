export async function mount(panel, ctx) {
  let {people} = await ctx.api('/stakeholders');
  let editing = null, busy = false;
  panel.innerHTML = `
    <div class="card stack">
      <div class="controls">
        <input type="search" aria-label="搜索联系人" placeholder="搜索英文姓名或职责">
        <button class="btn primary" data-add>新增联系人</button>
      </div>
      <form hidden>
        <fieldset class="stack">
          <label>英文姓名<input name="person" required maxlength="100" autocomplete="off" placeholder="Alex Smith"></label>
          <label>职责<textarea name="role" required rows="2" maxlength="500" placeholder="负责的业务范围、交付或决策"></textarea></label>
          <p class="small muted">相关职责会用于 DeepSeek 周报分析，请勿填写联系方式或敏感信息。</p>
          <div class="controls"><button class="btn primary">保存</button><button type="button" class="btn" data-cancel>取消</button></div>
        </fieldset>
      </form>
      <div data-people></div>
    </div>`;
  const find = selector => panel.querySelector(selector);
  const search = find('[type=search]'), form = find('form'), list = find('[data-people]');
  const name = form.elements.person, role = form.elements.role;
  function render() {
    find('[data-add]').disabled = busy || !form.hidden;
    find('fieldset').disabled = busy;
    const query = search.value.trim().toLowerCase();
    list.replaceChildren();
    for (const p of people) {
      if (![p.name,p.role,...p.aliases].some(s => s.toLowerCase().includes(query))) continue;
      const row = document.createElement('div');
      row.className = 'controls';
      row.innerHTML = '<div><strong></strong> <small></small><p class="muted"></p></div>';
      row.querySelector('strong').textContent = p.name;
      row.querySelector('small').textContent = p.reporter ? '周报汇报人' : p.active ? '' : '已停用';
      row.querySelector('p').textContent = p.role;
      function action(text, handler) {
        const button = document.createElement('button');
        button.className = 'btn tiny';
        button.textContent = text;
        button.disabled = busy || !form.hidden;
        button.onclick = handler;
        row.append(button);
      }
      action('编辑', () => edit(p));
      if (!p.reporter) action(p.active ? '停用' : '启用', () => save(p,p.name,p.role,!p.active));
      list.append(row);
    }
    if (!list.childElementCount) list.textContent = people.length ? '没有匹配的联系人。' : '请先添加周报汇报人。';
  }
  function edit(p) {
    editing = p;
    name.value = p?.name || '';
    role.value = p?.role || '';
    form.hidden = false;
    render();
    name.focus();
  }
  function close() {
    form.hidden = true;
    editing = null;
    ctx.setDirty(false);
    render();
  }
  async function save(p, name, role, active) {
    if (busy) return;
    busy = true;
    render();
    try {
      ({people} = await ctx.api('/stakeholders',{body:{id:p?.id,revision:p?.revision,name,role,active}}));
      search.value = '';
      close();
      ctx.toast('联系人已更新');
    } catch (e) {
      ctx.toast(e.message,true);
    } finally {
      busy = false;
      render();
    }
  }
  form.oninput = () => ctx.setDirty(true);
  form.onsubmit = event => {
    event.preventDefault();
    save(editing,name.value,role.value,editing?.active ?? true);
  };
  const refresh = async () => {
    if (!form.hidden || busy) return;
    const data = await ctx.api('/stakeholders');
    if (form.hidden && !busy) { people = data.people; render(); }
  };
  find('[data-cancel]').onclick = () => { close(); refresh().catch(e => ctx.toast(e.message,true)); };
  find('[data-add]').onclick = () => edit(null);
  search.oninput = render;
  render();
  return refresh;
}
