// Plans refer to saved recipient IDs only. Rendering, address resolution and approval belong to the service.
const BASE = '/reminders/';
const weekdays = [...'一二三四五六日'];
const frequencies = {'1234567':'每天', '12345':'周一至周五', '67':'周末'};
const pauses = {smtp_changed:'SMTP 已更改',imported:'数据已导入',recipient_changed:'收件人已变更',
  review_required:'需重新核准',credentials:'需检查凭据',auth_or_tls:'认证或加密失败',certificate:'请检查证书'};
const html = value => String(value ?? '').replace(/[&<>"']/g, x =>
  ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'})[x]);
const svg = name => {
  const shapes = {
    due:'M4 8h16M7 3v4m10-4v4M4 5h16v16H4zM8 13h3m2 4h3',
    overdue:'M12 7v5l3 2M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0Z',
    risks:'M12 3 2 20h20L12 3Zm0 6v4m0 3v.5',
    agenda:'M4 4h16v13h-8l-5 4v-4H4zM8 9h8m-8 4h4',
    digest:'M5 3h14v18H5zM9 8h6m-6 4h6m-6 4h3',
    add:'M12 5v14M5 12h14', close:'M6 6l12 12M6 18 18 6', back:'M10 5l-7 7 7 7M3 12h18',
    next:'M5 12h14m-6-6 6 6-6 6', recipients:'M4 20v-2a5 5 0 0 1 5-5h2a5 5 0 0 1 5 5v2M14 7a4 4 0 1 1-8 0 4 4 0 1 1 8 0ZM17 4a3 3 0 0 1 0 6m1 4q3 1 3 5',
  };
  return `<svg class="mp-icon" aria-hidden="true" viewBox="0 0 24 24"><path d="${shapes[name] || shapes.digest}"/></svg>`;
};
function frequency(days) {
  return frequencies[days.join('')] || (days.length ? '周'+days.map(d => weekdays[d-1]).join('、') : '未选日期');
}
const schedule = value => `${frequency(value.weekdays)} · ${value.time}`;
const address = r => `${r.recipient} · #${r.recipient_tag}`;
const scope = r => (r.kinds || []).map(k => ({task:'工作',risk:'风险',agenda:'事项',stage:'阶段'})[k]).join('、');
const authorization = r => `${r.allow_titles ? '含记录标题' : '不含记录标题'}${r.legacy ? ' · 原订阅：'+scope(r) : ''}`;
const itemsById = (rows, id) => rows.find(row => row.id === id);
const checked = value => value ? ' checked' : '';
const selection = (root, name) => [...root.querySelectorAll(`[name="${name}"]:checked`)].map(n => n.value);
const worker = data => data.worker_armed ? '后台投递 · 近期运行' : '后台投递 · 未确认运行';
const condition = (data, row) => itemsById(data.conditions, row.condition) || {label:row.condition};
const fields = row => ({name:row.name,condition:row.condition,weekdays:row.weekdays,time:row.time,
  subject:row.subject,body:row.body});
const empty = {name:'',condition:'due',weekdays:[1,2,3,4,5],time:'09:00',
  subject:'{{project}} · {{date}} 项目提醒',body:'你好，\n\n以下 {{count}} 条记录需要关注：\n\n{{items}}'};
let pickedTemplate = null;

function templateCard(row, data, simple) {
  return `<article class="mp-template card">
    <div class="mp-spread"><span class="mp-symbol">${svg(row.condition)}</span>
      <span class="mp-meta">${row.builtin ? '预设' : '自建'}</span></div>
    <h3>${html(row.name)}</h3>
    <span class="mp-meta">${html(schedule(row))}</span>
    <p>${html(condition(data,row).description)}</p>
    ${simple ? '' : `<div class="mp-example">${html(row.subject)}</div>`}
    <div class="mp-spread">
      <button type="button" class="mp-link" data-use="${html(row.id)}">用此模板创建 ${svg('next')}</button>
      ${simple ? '' : `<button type="button" class="btn tiny" data-template="${html(row.id)}">编辑</button>`}
    </div>
  </article>`;
}

function planRow(row, data) {
  const names = row.recipient_ids.map(id => itemsById(data.recipients,id)).filter(Boolean).map(address);
  const reason = row.enabled ? '' : pauses[row.paused_for];
  return `<li class="mp-plan">
    <button class="mp-name" data-edit="${html(row.id)}">
      <span class="mp-symbol">${svg(row.condition)}</span>
      <span><strong>${html(row.name)}</strong><span class="mp-meta">${html(condition(data,row).label)}</span></span>
    </button>
    <div class="mp-clock"><strong>${html(row.time)}</strong><span class="mp-meta">${html(frequency(row.weekdays))}</span></div>
    <div class="mp-count" title="${html(names.join('、'))}">${svg('recipients')} ${row.recipient_ids.length} 人</div>
    <div class="mp-state">
      <button type="button" role="switch" aria-label="${row.enabled?'暂停':'启用'} ${html(row.name)}"
        aria-checked="${row.enabled}" data-toggle="${html(row.id)}"><span aria-hidden="true"></span>${row.enabled?'已启用':'已暂停'}</button>
      ${reason ? `<small>${html(reason)}</small>`:''}
    </div>
    <div class="mp-buttons">
      <button type="button" class="mp-link" data-show="${html(row.id)}">预览</button>
      <button type="button" class="mp-link" data-edit="${html(row.id)}">编辑</button>
    </div>
  </li>`;
}

function overview(data, library, active) {
  if (library) return `<div class="mp-spread">
      <strong>${data.templates.length + 1} 份模板</strong>
      <button class="btn primary" data-new>${svg('add')} 新增模板</button>
    </div><div class="mp-grid">
      <article class="mp-template card" data-weekly>
        <div class="mp-spread"><span class="mp-symbol">${svg('digest')}</span><span class="mp-meta">仅手动发送</span></div>
        <h3>项目周报</h3><span class="mp-meta">独立 HTML 附件</span>
        <p>周报不加入发送计划。可单独开启手动投递，用保存的默认名单一键发送。</p>
        <div class="mp-example">{{project}} · 项目周报（{{date}}）</div>
        <div class="mp-spread">
          <a class="mp-link" href="#report-mail">周报邮件设置 ${svg('next')}</a>
          <button type="button" class="btn tiny" data-weekly-edit>编辑收件人</button>
        </div>
      </article>
      ${data.templates.map(row => templateCard(row, data, false)).join('')}</div>`;
  const notices = `<div class="mp-tools">
    <div class="controls">
      <a href="#smtp" class="mp-indicator" data-on="${data.smtp_ready}">SMTP · ${data.smtp_ready ? '已配置' : '去配置'}</a>
      <details class="mp-task">
        <summary class="mp-indicator" data-on="${Boolean(data.worker_armed)}">${worker(data)}</summary>
        <p>此状态根据最近 10 分钟的后台扫描判断，不代表投递成功。开启计划只核准当前规则，实际发送还需本机独立投递作业。</p>
      </details>
    </div>
    <div class="controls"><a class="btn" href="#report-mail">周报邮件设置</a>
    <button type="button" class="btn primary" data-new>${svg('add')} 新建计划</button></div>
  </div>${data.legacy_enabled ? '<p class="mp-notice">旧版单一规则仍在运行。首次启用新计划时将停用旧规则，避免重复投递。<a href="#mail-rules">查看旧规则</a></p>':''}`;
  if (!data.plans.length) return `${notices}
    <div class="mp-intro"><h3>从常用模板开始</h3><p class="mp-meta">选择模板，补充收件人，核对预览后再启用。也可以直接新建计划。</p></div>
    <div class="mp-grid">${data.templates.slice(0,3).map(t => templateCard(t,data,true)).join('')}</div>
    <a href="#mail-templates" class="mp-library">查看全部模板 ${svg('next')}</a>`;
  const n = data.plans.filter(p => p.enabled).length;
  const visible = data.plans.filter(p => active === 'all' || p.enabled === (active === 'on'));
  return `${notices}
    <div class="card mp-list">
      <div class="mp-spread mp-filter"><div role="group" aria-label="按计划状态筛选">
        ${[['all','全部',data.plans.length],['on','已启用',n],['off','已暂停',data.plans.length-n]].map(([id,label,count]) =>
          `<button type="button" aria-pressed="${active===id}" data-status="${id}">${label} ${count}</button>`).join('')}
        </div><span class="mp-meta">北京时间 · UTC+8</span>
      </div>
      ${visible.length ? `<div class="mp-column mp-plan" aria-hidden="true"><span>计划 / 条件</span><span>时间</span><span>收件人</span><span>状态</span><span>操作</span></div>
        <ul>${visible.map(row=>planRow(row,data)).join('')}</ul>` : '<div class="mp-empty">暂无该状态的计划</div>'}
    </div>
    <div class="mp-strip"><span>启用后按计划检查，未命中时不发邮件。</span><a href="#mail-templates">从模板创建 →</a></div>`;
}

// Native dialogs provide a focus trap, Escape handling and focus restoration.
function confirmAction(panel, title, description, action, danger = false) {
  return new Promise(resolve => {
    const dialog = document.createElement('dialog');
    dialog.className = 'mp-confirm';
    dialog.setAttribute('aria-label', title);
    dialog.innerHTML = `<form method="dialog">
      <h3>${html(title)}</h3><p>${html(description)}</p>
      <div class="controls"><button class="btn" value="cancel" autofocus>取消</button>
        <button class="btn ${danger ? 'danger' : 'primary'}" value="ok" data-accept>${html(action)}</button></div>
    </form>`;
    panel.append(dialog);
    dialog.onclose = () => { dialog.remove(); resolve(dialog.returnValue === 'ok'); };
    dialog.showModal();
  });
}

function recipientRows(data, selected) {
  const lost = selected.filter(id => !itemsById(data.recipients,id));
  return `${lost.length ? '<p class="mail-warn">有已失效的地址，请重新选择并保存。</p>':''}
    ${data.recipients.length ? data.recipients.map(r =>
      `<div class="mp-contact">
        <label><input type="checkbox" name="mp-contacts" value="${html(r.id)}"${checked(selected.includes(r.id))}>
          <span><strong>${html(address(r))}</strong><small>${html(authorization(r))}</small></span>
        </label>
        ${r.legacy ? '' : `<button type="button" class="mp-link" data-remove-contact="${html(r.id)}" aria-label="移除 ${html(address(r))}">移除</button>`}
      </div>`).join('') : '<p class="mp-meta">还没有收件人，添加后可在其他计划复用。</p>'}`;
}

function contactEditor(data, ids) {
  return `<section class="mp-block">
    <div class="mp-spread"><h3>收件人 <small data-total></small></h3>
      <button type="button" class="mp-link" data-contact aria-expanded="${!data.recipients.length}">${svg('add')} 添加地址</button>
    </div>
    <div class="mp-contact-form"${data.recipients.length ? ' hidden' : ''}>
      <div class="controls">
        <input aria-label="新收件人邮箱" type="email" autocomplete="off" placeholder="name@example.com" maxlength="254" name="mp-address">
        <button class="btn tiny" type="button" data-add-contact>保存并选中</button>
      </div>
      <label><input type="checkbox" name="mp-titles"> 允许在自动生成的列表中包含记录标题</label>
      <p class="mp-meta">保存地址后仅显示掩码和编号。新地址默认订阅所有记录类型。</p>
    </div>
    <div class="mp-contacts">${recipientRows(data,ids)}</div>
  </section>`;
}

function editorMarkup(data, record, preset, library) {
  const row = record || preset || empty;
  const choose = !record && !library;
  const title = (record ? '编辑' : '新建') + (library ? '模板' : '计划');
  return `<header class="mp-head"><h2 tabindex="-1" data-heading>${title}</h2>
      <button type="button" class="mp-icon-button" data-close aria-label="关闭抽屉">${svg('close')}</button>
    </header>
    <div class="mp-scroll">
      <form autocomplete="off" class="mp-form">
        <section class="mp-block">
          ${choose ? `<label>套用模板<select name="mp-preset">
            <option value="">不使用模板</option>
            ${data.templates.map(t => `<option value="${html(t.id)}"${t.id===preset?.id?' selected':''}>${html(t.name)}</option>`).join('')}
          </select></label>` : ''}
          <label>${library?'模板':'计划'}名称<input name="mp-name" autocomplete="off" required maxlength="60" placeholder="例如：每周风险跟进" value="${html(row.name)}"></label>
        </section>
        <section class="mp-block">
          <h3>发送条件</h3>
          <label>项目条件<select name="mp-condition" required>${data.conditions.map(c =>
            `<option value="${html(c.id)}"${row.condition===c.id?' selected':''}>${html(c.label)}</option>`).join('')}</select></label>
          <p class="mp-meta" data-help></p>
          <div class="mp-spread"><strong>每周重复</strong>
            <div class="controls"><button type="button" class="mp-link" data-days="12345">周一至周五</button>
            <button type="button" class="mp-link" data-days="1234567">每天</button></div></div>
          <div class="mail-days" role="group" aria-label="计划发送日">${weekdays.map((day,i)=>
            `<label><input type="checkbox" name="mp-weekdays" value="${i+1}"${checked(row.weekdays.includes(i+1))}><span>周${day}</span></label>`).join('')}</div>
          <div class="mp-time">
            <label>北京时间<input type="time" name="mp-time" required value="${html(row.time)}"></label>
            <div class="controls">${['09:00','14:00','17:30'].map(v => `<button type="button" class="btn tiny" data-hour="${v}">${v}</button>`).join('')}</div>
          </div>
          <p class="mp-meta" data-hour-hint></p>
        </section>
        ${library ? '' : contactEditor(data,record?.recipient_ids || [])}
        <section class="mp-block">
          <h3>邮件内容</h3>
          <label>邮件主题<input type="text" name="mp-subject" required maxlength="180" value="${html(row.subject)}"></label>
          <label>正文<textarea name="mp-body" rows="6" required maxlength="8000">${html(row.body)}</textarea></label>
          <div class="controls mp-tokens">插入变量
            ${[['project','项目名称'],['date','日期'],['count','条数'],['items','记录列表']].map(([k,label])=>
              `<button class="btn tiny" type="button" data-variable="${k}" title="{{${k}}}">${label}</button>`).join('')}
          </div>
          <p class="mp-meta">记录列表仅可插入正文。手写文字会原样发送给所有所选收件人。</p>
        </section>
      </form>
      <section class="mp-preview" hidden></section>
    </div>
    <footer class="mp-foot">
      <p data-feedback role="status" hidden></p>
      <div class="mp-edit-actions controls">
        ${record && !record.builtin && !record.enabled ? '<button class="mp-link mp-danger" type="button" data-delete>删除</button>' : ''}
        <button type="button" class="btn" data-preview-plan>预览</button>
        <button type="button" class="btn primary" data-save-plan>${library?'保存模板':'保存计划'}</button>
      </div>
      <div class="mp-view-actions controls" hidden></div>
    </footer>`;
}

function previewMarkup(result, data, draft) {
  const total = result.recipient_previews.length;
  const hit = result.recipient_previews.filter(r => r.count > 0).length;
  const rows = result.recipient_previews.length ? result.recipient_previews : [{...result, public:true}];
  return `<div class="mp-spread">
      <label>北京时间 <input type="date" aria-label="预览日期" value="${html(result.business_date)}" data-day></label>
      <button type="button" class="mp-link" data-today>回到今天</button>
    </div>
    <section class="mp-summary">
      <h3>${html(draft.name)}</h3>
      <p>${html(condition(data,draft).label)} · ${html(schedule(draft))}</p>
      <p>候选 ${result.count} 条 · ${total ? `${hit}/${total} 名收件人有内容` : '未指定收件人'}${!hit ? ' · 本次不投递' : ''}</p>
    </section>
    ${rows.map(r=>`<article class="mp-letter">
      <div class="mp-addressee">
        <strong>${r.public ? '通用预览' : html(address(r))}</strong>
        <p class="mp-meta">${r.public ? '未选择收件人，仅供参考' : html(authorization(r))} · ${r.count ? r.count+' 条' : '未命中，不投递'}</p>
      </div>
      <h3>${html(r.subject)}</h3>
      <pre>${html(r.body)}</pre>
    </article>`).join('')}
    <p class="mp-meta">仅预览，不会发送。实际投递按北京时间与当时的看板状态重新计算。</p>`;
}
export async function mount(panel, ctx) {
  const library = ctx.id === 'mail-templates';
  const main = document.createElement('div');
  main.className = 'mp-board';
  const drawer = document.createElement('dialog');
  drawer.className = 'mp-drawer';
  panel.append(main,drawer);
  const q = selector => drawer.querySelector(selector);
  const post = (path,body) => ctx.api(BASE + path,{body});
  const ask = (...args) => confirmAction(panel,...args);
  let data, lastId = '', active = 'all', busy = false, dirty = false, refreshSeq = 0;
  function draw(focus) {
    main.innerHTML = overview(data,library,active);
    if (focus) main.querySelector(focus)?.focus({preventScroll:true});
  }
  async function refresh() {
    if (drawer.open || busy) return;
    const seq = ++refreshSeq;
    const snapshot = await ctx.api(BASE + 'plans');
    if (seq !== refreshSeq || drawer.open || busy) return;
    data = snapshot;
    draw();
    if (!library && ctx.isActive() && pickedTemplate) {
      const preset = itemsById(data.templates,pickedTemplate);
      pickedTemplate = null;
      if (preset) open(null,preset);
      else ctx.toast('该模板已移除，请选择其他模板。',true);
    }
  }
  function setDirty(flag) {
    dirty = flag;
    ctx.setDirty(flag);
  }
  function close() {
    setDirty(false);
    drawer.close();
    drawer.replaceChildren();
  }
  function banner(text='',error=false) {
    const note = q('[data-feedback]');
    if (!note) return;
    note.hidden = !text;
    note.textContent = text;
    note.classList.toggle('mail-warn',error);
  }
  async function guarded(work) {
    if (busy) return;
    busy = true;
    ++refreshSeq;
    main.inert = true;
    drawer.setAttribute('aria-busy','true');
    const original = document.activeElement;
    const form = q('form');
    if (form) form.inert = true;
    try {
      await work();
    } catch (e) {
      const message = e.message || '未能完成操作，请稍后重试。';
      if (drawer.open) banner(message,true);
      else ctx.toast(message,true);
    } finally {
      main.inert = busy = false;
      if (form) form.inert = false;
      if (!drawer.open && original?.isConnected) original.focus({preventScroll:true});
      if (drawer.open && document.activeElement === document.body) q('[data-heading]')?.focus({preventScroll:true});
      if (!drawer.open && !original?.isConnected) {
        const row = lastId==='weekly' ? main.querySelector('[data-weekly-edit]') : main.querySelector('[data-toggle="'+lastId+'"], [data-template="'+lastId+'"]');
        (row || main.querySelector('[data-new]'))?.focus({preventScroll:true});
      }
      drawer.removeAttribute('aria-busy');
    }
  }
  async function committed(message) {
    close();
    ctx.toast(message);
    try {
      data = await ctx.api(BASE+'plans');
      active = 'all';
      draw();
    } catch {
      main.replaceChildren();
      const retry = document.createElement('button');
      retry.type = 'button';
      retry.className = 'btn';
      retry.textContent = '已保存，点击重新载入列表';
      retry.onclick = () => guarded(async () => { data = await ctx.api(BASE+'plans'); draw(); });
      main.append(retry);
    }
  }
  function open(record=null, preset=null, startPreview=false) {
    ++refreshSeq;
    drawer.innerHTML = editorMarkup(data,record,preset,library);
    drawer.setAttribute('aria-label',q('[data-heading]').textContent);
    const form = q('form'), view = q('.mp-preview'), scroller = q('.mp-scroll');
    const field = key => form.elements.namedItem('mp-'+key);
    const subject = field('subject'), body = field('body'), name = field('name');
    body.value = (record || preset || empty).body;
    const heading = q('[data-heading]'), title = heading.textContent;
    const primary = q('[data-save-plan]'), backActions = q('.mp-view-actions');
    const addresses = () => {
      const selected = selection(form,'mp-contacts');
      const old = record?.recipient_ids || [];
      return [...old.filter(id=>selected.includes(id)), ...selected.filter(id=>!old.includes(id))];
    };
    const identity = () => record ? {id:record.id,revision:record.revision} : {};
    function read() {
      return {...identity(),name:name.value.trim(),condition:field('condition').value,
        weekdays:selection(form,'mp-weekdays').map(Number),time:field('time').value,
        subject:subject.value,body:body.value,...(library ? {} : {recipient_ids:addresses()})};
    }
    let baseline = JSON.stringify(read()), previousPreset = preset?.id || '', target = body;
    let proof = null;
    const pendingContact = () => Boolean(field('address')?.value.trim() || field('titles')?.checked);
    function changed() {
      const value = read();
      const hm = value.time, h = Number(hm.slice(0,2));
      q('[data-hour-hint]').textContent = hm
        ? `UTC ${h < 8 ? '前一日 ' : ''}${String((h+16)%24).padStart(2,'0')}${hm.slice(2)} · 到点后检查，当天未命中则不发。`
        : '请设置发送时间。';
      q('[data-help]').textContent = condition(data,value).description;
      q('[name=mp-weekdays]').setCustomValidity(value.weekdays.length ? '' : '请至少选择一个发送日。');
      name.setCustomValidity(value.name ? '' : '请输入名称。');
      subject.setCustomValidity(value.subject ? '' : '请输入邮件主题。');
      body.setCustomValidity(value.body.trim() ? '' : '请输入正文。');
      if (!library) q('[data-total]').textContent = `已选 ${value.recipient_ids.length} 人`;
      setDirty(JSON.stringify(value)!==baseline || pendingContact());
      primary.disabled = !!record && !dirty;
      proof = null;
      banner(library ? '模板不保存收件人。' : (record?.enabled && dirty
        ? '修改后保存会暂停此计划，需重新核准。' : '保存不发信，启用前请核对预览。'));
    }
    function show(stage) {
      form.hidden = stage;
      q('.mp-edit-actions').hidden = stage;
      view.hidden = backActions.hidden = !stage;
      heading.textContent = stage ? '邮件预览' : title;
      drawer.setAttribute('aria-label',heading.textContent);
      scroller.scrollTop = 0;
      heading.focus({preventScroll:true});
    }
    function edit() {
      view.replaceChildren();
      backActions.replaceChildren();
      proof = null;
      show(false);
      changed();
    }
    function valid(requireRecipients) {
      if (form.hidden) edit();
      if (pendingContact()) {
        q('.mp-contact-form').hidden = false;
        q('[data-contact]').setAttribute('aria-expanded','true');
        banner('新地址还未保存，请先保存并选中，或清空输入。',true);
        field('address').focus();
        return false;
      }
      if (!form.reportValidity()) return false;
      if (requireRecipients && !library && !addresses().length) {
        banner('请至少选择一名收件人。',true);
        (q('[name=mp-contacts]') || q('[data-contact]')).focus();
        return false;
      }
      return true;
    }
    async function preview(date=null) {
      proof = null;
      const draft = read();
      const plan = library ? {...fields(draft),recipient_ids:[]} : draft;
      const result = await post('plans',{action:'preview',plan,...(date ? {date} : {})});
      proof = !library && record && !record.enabled && !dirty ? result.proof : null;
      view.innerHTML = previewMarkup(result,data,draft);
      const canSave = !record || dirty;
      backActions.innerHTML = `<button type="button" class="btn" data-back>${svg('back')} 返回编辑</button>
        ${canSave ? `<button type="button" class="btn primary" data-save-review>${library?'保存模板':'保存计划'}</button>` : ''}
        ${proof ? '<button type="button" class="btn primary" data-enable>启用计划</button>' : ''}
        ${!library && !data.smtp_ready && !canSave ? '<button type="button" class="btn primary" data-smtp>配置 SMTP</button>' : ''}`;
      show(true);
      if (library) banner('仅预览模板，实际内容会按收件人权限生成。');
      else if (canSave) banner('当前为草稿。先保存计划，再从列表启用。');
      else if (record.enabled) banner('此计划已启用。'+worker(data));
      else if (!data.smtp_ready) banner('请先配置 SMTP，再重新预览。',true);
      else if (!proof) banner(result.blocked || '启用前请回到今天，重新核对预览。',true);
      else banner('启用只核准当前计划，实际投递还需后台作业。'+worker(data));
      q('[data-day]').onchange = event => {
        const day = event.currentTarget.value;
        const enable = q('[data-enable]');
        if (enable) enable.disabled = true;
        guarded(()=>preview(day));
      };
    }
    async function save() {
      if (!valid(true)) return;
      if (record?.enabled && !await ask(panel,'保存并暂停计划？','变更生效后，需重新预览并核准才能发送。','保存并暂停')) return;
      await guarded(async () => {
        const key = library ? 'template' : 'plan';
        const saved = await post(key+'s',{action:'save',[key]:read()});
        lastId = saved[key].id;
        await committed(library ? '模板已保存。' : '计划已保存，当前暂停。请在列表中预览并启用。');
      });
    }
    async function enable() {
      if (!proof || !record || record.enabled || dirty) return;
      const text = [`${record.name} · ${schedule(record)}（北京时间）`,
        `确认允许系统向这 ${record.recipient_ids.length} 位收件人，按此计划自动发送今后符合条件的内容？`,
        '若已到发送时刻，后台作业下一次扫描时可能投递。',
        data.legacy_enabled ? '同时停用旧版单一规则。' : '',
        !data.worker_armed ? '近期尚未确认后台投递作业运行，启用计划不会启动该作业。':''].filter(Boolean).join('\n');
      if (!await ask(panel,'确认启用计划？', text, '确认启用')) return;
      await guarded(async () => {
        const token = proof;
        proof = null;
        q('[data-enable]').disabled = true;
        await post('plans',{action:'enable',...identity(),proof:token});
        await committed('已启用此计划。'+worker(data));
      });
    }
    async function applyTemplate() {
      const pick = field('preset');
      if (dirty && !await ask(panel,'替换草稿内容？','更改名称、发送条件和文案，保留当前收件人。','替换')) {
        pick.value = previousPreset;
        return;
      }
      previousPreset = pick.value;
      const row = itemsById(data.templates,pick.value) || empty;
      for (const key of ['name','condition','time','subject','body']) field(key).value = row[key];
      for (const n of form.querySelectorAll('[name=mp-weekdays]')) n.checked=row.weekdays.includes(+n.value);
      changed();
    }
    function toggleAddress(visible) {
      q('.mp-contact-form').hidden = !visible;
      q('[data-contact]').setAttribute('aria-expanded',String(visible));
      if (visible) field('address').focus();
    }
    async function addContact() {
      const addressField = field('address');
      if (!addressField.value.trim() || !addressField.reportValidity()) {
        addressField.focus();
        return;
      }
      await guarded(async () => {
        const result = await post('recipients',{email:addressField.value.trim(),allow_titles:field('titles').checked});
        const contact = result.recipient;
        const selected = [...addresses(),contact.id];
        data.recipients = [contact,...data.recipients.filter(r=>r.id!==contact.id)];
        q('.mp-contacts').innerHTML = recipientRows(data,selected);
        addressField.value = '';
        field('titles').checked = false;
        toggleAddress(false);
        changed();
        banner('地址已保存并选中，可以在其他计划中复用。');
      });
    }
    async function removeContact(id) {
      const contact = itemsById(data.recipients,id);
      if (!contact || !await ask(panel,'从地址簿移除？',`${address(contact)}\n仅取消本计划的收件人时，取消勾选即可。`,'移除',true)) return;
      await guarded(async () => {
        await post('recipients',{action:'delete',id});
        data.recipients = data.recipients.filter(r=>r.id!==id);
        q('.mp-contacts').innerHTML = recipientRows(data,addresses().filter(x=>x!==id));
        changed();
      });
    }
    async function remove() {
      const noun = library ? '模板' : '计划';
      if (!record || !await ask(panel,`删除此${noun}？`,`${record.name}\n${library ? '已创建的发送计划不会受影响。' : '删除后停止后续投递，已发送的邮件无法撤回。'}`,'确认删除',true)) return;
      await guarded(async () => {
        await post(library?'templates':'plans',{action:'delete',...identity()});
        await committed(noun+'已删除。');
      });
    }
    async function cancel() {
      if (!busy && (!dirty || await ask(panel,'放弃本次修改？','已单独保存的收件人地址仍会保留。','放弃修改',true))) close();
    }
    form.onsubmit = e => e.preventDefault();
    form.oninput = e => { if (e.target!==field('preset')) changed(); };
    if (field('preset')) field('preset').onchange = applyTemplate;
    form.onfocusin = e => { if ([body,subject].includes(e.target)) target=e.target; };
    drawer.oncancel = e => { e.preventDefault(); cancel(); };
    drawer.onclick = async e => {
      const button = e.target.closest('button');
      if (!button || busy || button.disabled) return;
      const a = button.dataset;
      if ('close' in a) return cancel();
      if ('savePlan' in a || 'saveReview' in a) return save();
      if ('delete' in a) return remove();
      if ('previewPlan' in a && !valid(false)) return;
      if ('previewPlan' in a || 'today' in a) return guarded(()=>preview());
      if ('back' in a) return edit();
      if ('enable' in a) return enable();
      if ('smtp' in a) { close(); ctx.navigate('smtp'); return; }
      if ('contact' in a) return toggleAddress(q('.mp-contact-form').hidden);
      if ('addContact' in a) return addContact();
      if (a.removeContact) return removeContact(a.removeContact);
      if (a.days) {
        for (const n of form.querySelectorAll('[name=mp-weekdays]')) n.checked = a.days.includes(n.value);
      }
      if (a.hour) field('time').value = a.hour;
      if (a.variable) {
        if (a.variable==='items') {
          target=body;
          if (body.value.includes('{{items}}')) {
            const start=body.value.indexOf('{{items}}');
            body.focus();
            body.setSelectionRange(start,start+9);
            banner('记录列表只能使用一次，已定位到现有变量。');
            return;
          }
        }
        target.setRangeText(`{{${a.variable}}}`,target.selectionStart,target.selectionEnd,'end');
        target.focus();
      }
      changed();
    };
    changed();
    drawer.showModal();
    if (startPreview && valid(false)) guarded(()=>preview());
    else if (record) heading.focus();
    else name.focus();
  }
  async function weeklyEditor() {
    const path='/reports/mail/defaults';
    const saved=await ctx.api(path);
    drawer.innerHTML=`<header class="mp-head"><h2 data-heading>项目周报 · 默认收件人</h2>
      <button type="button" class="btn tiny" data-close aria-label="关闭">${svg('close')}</button></header>
      <div class="mp-scroll"><form class="mp-block">
        <p class="mp-meta">多个邮箱用逗号或换行分隔。清空两栏并保存可移除默认名单。</p>
        <label>收件人<textarea name="recipient" rows="4" maxlength="26000" autocomplete="off" spellcheck="false" placeholder="name@example.com"></textarea></label>
        <label>抄送人（选填）<textarea name="cc" rows="3" maxlength="26000" autocomplete="off" spellcheck="false"></textarea></label>
        <p class="mp-meta">一键发送只使用已保存的默认名单。临时调整地址只用于草稿，保存名单不会发信。</p>
      </form></div>
      <footer class="mp-foot"><p data-feedback role="status" hidden></p>
      <div class="controls"><button type="button" class="btn" data-close>取消</button>
      <button type="button" class="btn primary" data-save-weekly disabled>保存名单</button></div></footer>`;
    drawer.setAttribute('aria-label','项目周报默认收件人');
    const form=q('form'), save=q('[data-save-weekly]');
    for(const key of ['recipient','cc']) form.elements[key].value=saved[key];
    form.oninput=()=>{
      banner();
      setDirty(['recipient','cc'].some(key=>form.elements[key].value!==saved[key]));
      save.disabled=!dirty;
    };
    const cancel=async()=>{
      if(!busy && (!dirty || await ask(panel,'放弃名单修改？','已保存的默认名单会保留。','放弃修改',true))) close();
    };
    drawer.oncancel=e=>{e.preventDefault();cancel();};
    drawer.onclick=e=>{
      if(e.target.closest('[data-close]')) return cancel();
      if(!e.target.closest('[data-save-weekly]')) return;
      guarded(async()=>{
        await ctx.api(path,{body:{revision:saved.revision,...Object.fromEntries(new FormData(form))}});
        if (typeof BroadcastChannel === 'function') {
          const channel = new BroadcastChannel('tm-board-report-mail');
          channel.postMessage('changed');
          channel.close();
        }
        close();
        ctx.toast('周报默认名单已保存，未发送邮件。');
        main.querySelector('[data-weekly-edit]').focus();
      });
    };
    drawer.showModal();
    form.elements.recipient.focus();
  }
  main.onclick = async event => {
    const b = event.target.closest('button');
    if (!b || busy || drawer.open) return;
    const a = b.dataset;
    if ('weeklyEdit' in a) {lastId='weekly';return guarded(weeklyEditor);}
    lastId = a.toggle || a.edit || a.show || a.template || '';
    if (a.status) { active=a.status; draw(`[data-status="${active}"]`); return; }
    if ('new' in a) return open();
    if (a.use) {
      if (library) {
        pickedTemplate=a.use;
        ctx.navigate('mail-plans');
      } else open(null,itemsById(data.templates,a.use));
      return;
    }
    if (a.template) return open(itemsById(data.templates,a.template));
    const plan = itemsById(data.plans,a.edit || a.toggle || a.show);
    if (!plan) return;
    if (a.toggle && plan.enabled) {
      return guarded(async () => {
        await post('plans',{action:'pause',id:plan.id,revision:plan.revision});
        await committed('已暂停后续投递。');
      });
    }
    open(plan,null,Boolean(a.toggle || a.show));
  };
  refresh.beforeLeave = () => {
    if (busy || panel.querySelector('.mp-confirm[open]')) return false;
    if (dirty && !window.confirm('放弃尚未保存的修改并离开？')) return false;
    if (drawer.open) close();
    return true;
  };
  await refresh();
  return refresh;
}

