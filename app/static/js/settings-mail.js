const states = {accepted:'邮件服务器已接收',sending:'发送中',pending:'待投递',claimed:'准备投递',
  retry_wait:'等待重试',unknown:'结果待核实',cancelled:'已取消',expired:'已过期',paused:'已暂停',exhausted:'重试已用尽'};
const reasons = {disabled:'发送开关未打开',credentials:'凭据不可用',auth_or_tls:'认证或安全连接失败',
  certificate:'证书校验未通过',tls:'安全连接失败',connection:'邮件服务连接失败',envelope:'发件或收件地址被拒绝',
  smtp_refused:'服务器拒绝请求',data_refused:'服务器拒收正文',data_reply:'正文提交结果不明确',
  data_connection:'正文提交后连接中断',lease_expired:'提交超时，结果待核对',day_closed:'已超过投递日',
  attempt_limit:'达到重试上限',recheck:'提交前复核未通过',reapproved:'设置已重新确认',
  manual_review:'已人工核对',writeback_failed:'发送结果未能登记',unclassified:'结果待人工核对'};
const esc = value => String(value ?? '').replace(/[&<>"']/g, s =>
  ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[s]);
const recipient = row => esc(row.recipient) + (row.recipient_tag ? ' · #' + esc(row.recipient_tag) : '');
const nextIcon = '<svg class="mail-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12h14m-6-6 6 6-6 6"/></svg>';
function history(panel, ctx) {
  let filter = '';
  return async () => {
    const result = await ctx.api('/reminders/plan-runs');
    let zone = result.timezone || 'Asia/Shanghai';
    const fmt = timeZone => new Intl.DateTimeFormat('zh-CN', {timeZone, dateStyle:'medium', timeStyle:'medium', hourCycle:'h23'});
    let clock;
    try { clock = fmt(zone); } catch { zone = 'UTC'; clock = fmt(zone); }
    const time = value => value && Number.isFinite(Date.parse(value))
      ? esc(clock.format(new Date(value))) : '暂无记录';
    const rows = result.runs || [];
    const options = Object.keys(states).filter(key => rows.some(r => r.status === key));
    if (!options.includes(filter)) filter = '';
    const row = r => {
      const notes = [`尝试 ${esc(r.attempts)} 次`];
      if (r.next_retry_at && r.status === 'retry_wait') notes.push('下次计划重试：' + time(r.next_retry_at));
      if (r.accepted_at) notes.push('服务器接收：' + time(r.accepted_at));
      if (r.reason) notes.push(esc(reasons[r.reason] || '其他原因，请核对本机服务记录'));
      return `<details>
        <summary>${esc(r.business_date)} · ${BoardText.render(r.plan_name || '发送计划',true)} · ${recipient(r)} · ${esc(states[r.status] || '待核对')}</summary>
        <p>${notes.join(' · ')}</p>
        ${r.batch_id ? `<p class="mail-help">批次编号：${esc(r.batch_id)}</p>` : ''}
        ${r.message_id ? `<p class="mail-help">邮件标识：${esc(r.message_id)}</p>` : ''}
      </details>`;
    };
    panel.innerHTML = `<section class="card stack">
      <div class="mail-head">
        <h3>最近扫描：${time(result.last_scan)} · ${zone === 'Asia/Shanghai' ? '北京时间（UTC+8）' : esc(zone)}</h3>
        <select aria-label="按投递状态筛选"${rows.length ? '' : ' disabled'}>
          <option value="">全部状态（${rows.length}）</option>
          ${options.map(k => `<option value="${k}">${states[k]}</option>`).join('')}
        </select>
      </div>
      ${result.unknown ? `<p role="alert" class="settings-notice" data-tone="warning">有 ${esc(result.unknown)} 批投递结果待核实，请先核对邮件服务器记录，勿直接重发。</p>` : ''}
      <div class="mail-results" role="status"></div>
    </section>`;
    const select = panel.querySelector('select');
    select.value = filter;
    select.onchange = () => {
      filter = select.value;
      const visible = rows.filter(r => !filter || r.status === filter);
      panel.querySelector('.mail-results').innerHTML = visible.length
        ? visible.map(row).join('') : '<p class="settings-empty">还没有投递记录。</p>';
    };
    select.onchange();
  };
}

export async function mount(panel, ctx) {
  const refresh = {'smtp':smtpEditor, 'report-mail':weeklyMailEditor, 'mail-log':history}[ctx.id](panel, ctx);
  await refresh();
  return refresh;
}

function smtpEditor(panel, ctx) {
  let current, dirty = false, saving = false;
  const labels = {none:'未配置',local:'本机配置',environment:'沿用环境变量',
    disabled:'已停用',unavailable:'配置不可读取'};
  const hint = (message, error = false) => {
    const note = panel.querySelector('[data-smtp-note]');
    note.textContent = message;
    note.classList.toggle('mail-warn', error);
  };
  async function refresh(force = false) {
    if (saving || (dirty && !force)) return;
    try {
      const data = await ctx.api('/reminders/smtp');
      if (!dirty || force) draw(data);
    } catch (e) {
      if (!current) {
        const box = document.createElement('div');
        box.className = 'card settings-state settings-error';
        box.dataset.tone = 'error';
        box.setAttribute('role', 'alert');
        const reason = document.createElement('span');
        reason.textContent = '无法读取 SMTP 配置：' + e.message;
        const retry = document.createElement('button');
        retry.type = 'button';
        retry.className = 'btn';
        retry.textContent = '重新载入 SMTP 配置';
        retry.onclick = () => refresh(true);
        box.append(reason, retry);
        panel.replaceChildren(box);
      }
      ctx.toast(e.message, true);
    }
  }
  function draw(data) {
    current = data;
    dirty = false;
    ctx.setDirty(false);
    const ready = data.source !== 'unavailable';
    panel.innerHTML = `
      <form id="smtp-form" class="card stack" autocomplete="off">
        <div class="mail-head"><h3>发件账号</h3><span class="mail-help">${esc(labels[data.source])}</span></div>
        <fieldset class="mail-smtp-grid" aria-label="SMTP 连接信息"${ready ? '' : ' disabled'}>
          <label>服务器地址<input name="host" required maxlength="253" placeholder="smtp.example.com" value="${esc(data.host)}"></label>
          <label>加密方式<select name="security"><option value="ssl">SSL/TLS</option><option value="starttls">STARTTLS</option></select></label>
          <label>端口<input name="port" type="number" required min="1" max="65535" value="${esc(data.port)}"></label>
          <label>登录用户名<input name="user" required maxlength="254" value="${esc(data.user)}"></label>
          <label>发件地址<input name="sender" type="email" required maxlength="254" value="${esc(data.sender)}"></label>
          <label>密码或授权码<input name="password" type="password" maxlength="1024" autocomplete="new-password"
              placeholder="${data.source === 'local' ? '已保存；不更换请留空' : '请输入密码或授权码'}"></label>
        </fieldset>
        <p data-smtp-note class="mail-help" role="status">${ready
          ? '首次设置或更改连接信息时，需要输入密码或授权码。'
          : '无法读取本机配置。请核对私有目录和文件权限后重新载入。'}</p>
        <div class="form-actions">
          <div class="actions-start">
            <button class="btn danger" data-smtp-disable type="button"${['local','environment'].includes(data.source) ? '' : ' disabled'}>停用 SMTP</button>
          </div>
          <div class="actions-end">
            <button class="btn ghost" data-smtp-reset type="button"${ready ? ' disabled' : ''}>重新载入</button>
            <button class="btn primary" type="submit" disabled>保存 SMTP</button>
          </div>
        </div>
      </form>
      <div class="mp-strip">
        <div class="controls"><a class="mail-link" href="#report-mail">设置周报手动投递 ${nextIcon}</a><a class="mail-link" href="#mail-plans">查看发送计划 ${nextIcon}</a></div>
      </div>
      <dialog class="smtp-confirm" aria-labelledby="smtp-confirm-title">
        <h3 id="smtp-confirm-title">确认 SMTP 更改</h3><p data-smtp-confirm-text></p>
        <div class="controls"><button class="btn" data-smtp-cancel type="button" autofocus>取消</button>
        <button class="btn primary" data-smtp-confirm type="button">确认</button></div>
      </dialog>`;
    const q = selector => panel.querySelector(selector);
    const form = q('form'), e = form.elements, dialog = q('dialog');
    const reset = q('[data-smtp-reset]'), save = q('button[type=submit]');
    const disable = q('[data-smtp-disable]');
    e.security.value = data.security;
    let conflict = false, pending = null;
    const keys = ['host','port','security','user','sender'];
    const draft = () => ({host:e.host.value.trim(), port:e.port.valueAsNumber,
      security:e.security.value, user:e.user.value.trim(), sender:e.sender.value.trim()});
    function changed() {
      const values = draft();
      const needsPassword = data.source !== 'local' ||
        ['host','port','security','user'].some(k => data[k] !== values[k]);
      e.password.required = needsPassword;
      dirty = Boolean(e.password.value) || keys.some(k => values[k] !== data[k]);
      ctx.setDirty(dirty);
      reset.disabled = ready && !dirty && !conflict;
      save.disabled = !ready || !dirty || conflict || saving;
    }
    form.oninput = changed;
    e.security.onchange = () => {
      if ((e.security.value === 'ssl' && e.port.value === '587') ||
          (e.security.value === 'starttls' && e.port.value === '465')) {
        e.port.value = e.security.value === 'ssl' ? '465' : '587';
      }
      changed();
    };
    reset.onclick = async () => {
      if (!dirty || await BoardOverlay.confirm({
        title:'放弃 SMTP 更改？', message:'放弃未保存的 SMTP 更改？',
        confirmText:'放弃修改', danger:true, className:'smtp-confirm', parent:panel
      })) refresh(true);
    };
    function confirm(body, message) {
      pending = body;
      q('[data-smtp-confirm-text]').textContent = message;
      dialog.showModal();
    }
    form.onsubmit = event => {
      event.preventDefault();
      if (save.disabled) return;
      const values = draft();
      if (e.password.value) values.password = e.password.value;
      confirm(values, '保存将暂停发送并撤销原授权，不会连接邮件服务器，也不会发送邮件。');
    };
    disable.onclick = () => {
      if (conflict || saving) return;
      confirm({disable:true}, '停用会清除本机保存的密码，不会回退到环境变量，也不会发送邮件。');
    };
    q('[data-smtp-cancel]').onclick = () => dialog.close();
    dialog.onclose = () => { pending = null; };
    q('[data-smtp-confirm]').onclick = async () => {
      if (!pending || saving) return;
      const body = pending;
      saving = form.inert = true;
      dialog.close();
      try {
        const saved = await ctx.api('/reminders/smtp', {body:{...body, base_revision:data.revision, confirm_pause:true}});
        draw(saved);
        reportMailChanged();
        ctx.toast('SMTP 设置已保存。未发送邮件。');

      } catch (e) {
        if (e.code === 'smtp_conflict') conflict = true;
        hint(e.message, true);
      } finally { saving = form.inert = false; if (form.isConnected) changed(); }
    };
    changed();
  }
  return refresh;
}


// Weekly reports are explicit sends, independent of reminder plans.
function weeklyMailEditor(panel, ctx) {
  let data, busy = false, dirty = false;
  const path = '/reports/mail/settings';
  const issues = {
    smtp_missing:'尚未配置可用的 SMTP 发件账号。',
    recipient_missing:'请先保存至少一位默认收件人。',
    recipient_invalid:'默认名单中有格式不正确、已停用或不允许接收完整周报的邮箱。',
  };

  function render(snapshot) {
    data = snapshot;
    dirty = false;
    ctx.setDirty(false);
    panel.innerHTML = `
      <form class="card stack" data-weekly-list autocomplete="off">
        <div class="mail-head"><h3>默认收件人</h3><span class="mail-help">仅用于周报</span></div>
        <div class="weekly-mail-fields">
          <label>收件人<textarea name="recipient" rows="3" maxlength="26000" spellcheck="false" placeholder="多个邮箱用逗号或换行分隔"></textarea></label>
          <label>抄送人（选填）<textarea name="cc" rows="3" maxlength="26000" spellcheck="false"></textarea></label>
        </div>
        <div class="form-actions">
          <div class="actions-start">
            <button class="btn ghost" type="button" data-weekly-reload>重新载入</button>
          </div>
          <div class="actions-end">
            <button class="btn primary" type="submit" disabled>保存默认名单</button>
          </div>
        </div>
      </form>
      <section class="card stack weekly-mail-setting" aria-labelledby="weekly-send-title">
        <div class="mail-head">
          <h3 id="weekly-send-title">周报手动投递</h3>
          <span class="weekly-mail-pill" data-on="${snapshot.enabled}">${snapshot.enabled?'已开启':'已关闭'}</span>
        </div>
        <p data-weekly-status role="status"></p>
        <div class="form-actions">
          <div class="actions-start">
            <button type="button" class="btn danger" data-weekly-off hidden>清除原启用设置</button>
          </div>
          <div class="actions-end">
            <a class="btn ghost" href="#smtp">SMTP 服务</a>
            <a class="btn" href="/reports">周报中心</a>
            <button type="button" class="btn ${snapshot.enabled ? '' : 'primary'}" role="switch" aria-label="周报手动投递" aria-checked="${snapshot.enabled}"></button>
          </div>
        </div>
      </section>`;
    const $ = (s) => panel.querySelector(s);
    const form = $('[data-weekly-list]');
    const save = form.querySelector('[type=submit]');
    const toggle = $('[role=switch]');
    const off = $('[data-weekly-off]');
    const feedback = $('[data-weekly-status]');
    for (const key of ['recipient','cc']) form.elements[key].value = data.defaults[key];
    const reapprove = data.requested && !data.enabled;
    toggle.textContent = data.enabled ? '关闭周报手动投递' : reapprove ? '重新开启周报手动投递' : '开启周报手动投递';
    off.hidden = !reapprove;
    feedback.classList.remove('mail-warn');
    feedback.textContent = issues[data.setup_issue] || (reapprove
      ? 'SMTP 配置已变化。请核对发件账号和名单后重新开启。'
      : data.enabled ? '发件地址：' + data.sender + '。只在点击发送按钮时投递。' : '已配置发件地址：' + data.sender + '。当前仅可下载邮件草稿。');
    function buttons() {
      save.disabled = !dirty || busy;
      toggle.disabled = busy || (!data.enabled && (dirty || !data.enable_proof));
      off.disabled = busy;
      for (const input of form.querySelectorAll('textarea, [data-weekly-reload]')) input.disabled = busy;
    }
    form.oninput = () => {
      dirty = ['recipient','cc'].some(key => form.elements[key].value !== data.defaults[key]);
      ctx.setDirty(dirty);
      buttons();
    };
    const mutate = async (work) => {
      if (busy) return;
      busy = true;
      buttons();
      try { await work(); }
      catch (e) {
        toastError(e, feedback);
      } finally {
        busy = false;
        if (form.isConnected) buttons();
        else if (data === snapshot) buttons();
        else panel.querySelector('form')?.dispatchEvent(new Event('input'));
      }
    };
    form.onsubmit = event => {
      event.preventDefault();
      if (save.disabled) return;
      const values = Object.fromEntries(new FormData(form));
      mutate(async () => {
        await ctx.api('/reports/mail/defaults',{body:{revision:data.defaults.revision,...values}});
        reportMailChanged();
        render(await ctx.api(path));
        ctx.toast('周报默认名单已保存，未发送邮件。');
      });
    };
    function change(enabled) {
      mutate(async () => {
        const updated = await ctx.api(path,{body:{revision:data.revision,enabled,
          ...(enabled ? {confirm_one_click:true,proof:data.enable_proof} : {})}});
        reportMailChanged();
        render(updated);
        panel.querySelector('[role=switch]')?.focus({preventScroll:true});
        ctx.toast((enabled?'已开启':'已关闭')+'周报手动投递。未发送邮件。');
      });
    }
    toggle.onclick = () => { if (!toggle.disabled) change(!data.enabled); };
    off.onclick = () => change(false);
    $('[data-weekly-reload]').onclick = async () => {
      if (dirty && !await BoardOverlay.confirm({
        title:'放弃名单更改？', message:'放弃未保存的名单更改？',
        confirmText:'放弃修改', danger:true, className:'mail-confirm', parent:panel
      })) return;
      return refresh(true);
    };
    buttons();
  }

  function toastError(e, feedback) {
    feedback.textContent = e.message || '未能保存设置，请重新载入。';
    feedback.classList.add('mail-warn');
    ctx.toast(feedback.textContent,true);
  }
  async function refresh(force=false) {
    if (busy || (dirty && !force)) return;
    const snapshot=await ctx.api(path);
    if (!dirty || force) render(snapshot);
  }
  return refresh;
}

function reportMailChanged() {
  if (typeof BroadcastChannel !== 'function') return;
  const channel = new BroadcastChannel('tm-board-report-mail');
  channel.postMessage('changed');
  channel.close();
}
