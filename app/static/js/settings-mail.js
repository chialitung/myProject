// Settings-only module. A change is a draft until the operator confirms a disarming save.
const kinds = {task:'工作项',stage:'阶段',risk:'风险',agenda:'事项'};
const fields = {task_lead:'工作项提前',stage_lead:'阶段提前',risk_lead:'风险提前',
  late_every:'逾期间隔',missing_every:'待补信息间隔'};
const states = {accepted:'邮件服务器已接收',sending:'发送中',pending:'待投递',claimed:'准备投递',
  retry_wait:'等待重试',unknown:'结果待核实',cancelled:'已取消',expired:'已过期',paused:'已暂停',exhausted:'重试已用尽'};
const pauses = {unconfigured:'尚未配置',config_changed:'规则已更改，需重新核准',imported:'导入后已暂停，需重新核准',
  mail_timezone_changed:'邮件排程已改为北京时间，需重新核准',
  timezone_changed:'项目时区已更改，请重新保存规则',smtp_changed:'SMTP 已更改，需重新核准',manual:'已手动停用',review_required:'需重新核对发送设置',
  reconciled_not_delivered:'已确认未投递，需重新核准'};
const reasons = {disabled:'发送开关未打开',credentials:'凭据不可用',auth_or_tls:'认证或安全连接失败',
  certificate:'证书校验未通过',tls:'安全连接失败',connection:'邮件服务连接失败',envelope:'发件或收件地址被拒绝',
  smtp_refused:'服务器拒绝请求',data_refused:'服务器拒收正文',data_reply:'正文提交结果不明确',
  data_connection:'正文提交后连接中断',lease_expired:'提交超时，结果待核对',day_closed:'已超过投递日',
  attempt_limit:'达到重试上限',recheck:'提交前复核未通过',reapproved:'设置已重新确认',
  manual_review:'已人工核对',writeback_failed:'发送结果未能登记',unclassified:'结果待人工核对'};
const esc = value => String(value ?? '').replace(/[&<>"']/g, s =>
  ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[s]);
const recipient = row => esc(row.recipient) + (row.recipient_tag ? ' · #' + esc(row.recipient_tag) : '');
const checked = yes => yes ? ' checked' : '';
const nextIcon = '<svg class="mail-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12h14m-6-6 6 6-6 6"/></svg>';
const selected = (root, name) => [...root.querySelectorAll(`[name="${name}"]:checked`)].map(n => n.value);
let rulesDirty = false;

function status(data) {
  const detail = data.enabled ? '实际投递还需本机作业和发送开关' :
    (pauses[data.paused_for] || reasons[data.paused_for] || '需在本机核准后才能发送');
  return `<div class="mail-state controls">
    <strong data-approved="${Boolean(data.enabled)}">${data.enabled ? '策略已核准' : '未启用发送'}</strong>
    <span class="muted">${esc(detail)}</span></div>`;
}

function addressRow(row = {kinds:['task','stage','risk']}) {
  const address = row.recipient_tag
    ? `<span class="mail-address" data-tag="${esc(row.recipient_tag)}">${recipient(row)}</span>`
    : `<input type="email" name="email" required maxlength="254" autocomplete="off"
        aria-label="新增收件人邮箱" placeholder="name@example.com">`;
  return `<div class="mail-recipient" role="group" aria-label="${row.recipient_tag ? recipient(row) : '新增收件人'}">
    ${address}
    <div class="mail-scope">${Object.entries(kinds).map(([key,label]) =>
      `<label><input name="kind" type="checkbox" value="${key}"${checked(row.kinds.includes(key))}>${label}</label>`
    ).join('')}</div>
    <label><input type="checkbox" name="titles"${checked(row.allow_titles)}>允许含标题</label>
    <button type="button" class="btn tiny danger" data-remove>移除</button>
  </div>`;
}

function ruleForm(data) {
  const r = data.rules;
  return `<form id="mail-form" class="stack" autocomplete="off">
    <div class="mp-strip">
      <a class="mail-link" href="#mail-plans">使用新的发送计划 ${nextIcon}</a>
      <div class="controls"><a href="#smtp">SMTP 服务</a><a href="#mail-preview">旧版预览</a></div>
    </div>
    <section class="card stack">
      <div class="mail-head">
        <h3>发送时间</h3>${status(data)}
      </div>
      <div class="mail-schedule">
        <div class="mail-days" role="group" aria-label="发送日">
          ${[...'一二三四五六日'].map((d,i) => `<label>
            <input type="checkbox" name="weekdays" value="${i+1}"${checked(r.weekdays.includes(i+1))}>
            <span>周${d}</span></label>`).join('')}
        </div>
        <div class="controls">
          <button type="button" class="btn ghost tiny" data-days="5">周一至周五</button>
          <button type="button" class="btn ghost tiny" data-days="7">每天</button>
        </div>
      </div>
      <div class="controls">
        <input aria-label="开始时间" type="time" name="start" required value="${esc(r.start)}">至
        <input aria-label="结束时间" type="time" name="end" required value="${esc(r.end)}">
        <span class="mail-help">北京时间（UTC+8） · <span data-utc-window></span></span>
      </div>
      <p class="mail-help">发送日和提醒日期均按北京时间计算，不受电脑时区影响。时段不跨天，不含结束时刻。</p>
    </section>
    <section class="card stack">
      <div class="mail-head"><h3>提醒频率</h3><span class="mail-help">按自然日计算，范围 1 至 365 天</span></div>
      <div class="mail-intervals">${Object.entries(fields).map(([key,label]) =>
        `<label>${label}<span><input type="number" name="${key}" aria-label="${label}" required
          min="1" max="365" step="1" value="${esc(r[key])}">天</span></label>`).join('')}</div>
      <div class="controls">
        <label class="mail-weekly"><input type="checkbox" name="weekly_agenda"${checked(r.weekly_agenda)}>
        每周汇总未决事项</label>
        <span class="mail-help">仅发给订阅了「事项」的收件人，不按事项到期日催办。</span>
      </div>
    </section>
    <section class="card stack">
      <div class="mail-head">
        <h3>收件人 <span class="mail-help" data-count></span></h3>
        <button type="button" class="btn tiny" data-add><svg class="mail-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>添加收件人</button>
      </div>
      <div data-recipients>${data.recipients.map(addressRow).join('')}</div>
      <p data-empty class="muted">尚未添加收件人。可以先保存规则，再补充邮箱。</p>
      <p class="mail-help">地址保存后仅显示掩码和编号。默认正文不含标题；请只在获得授权后勾选「允许含标题」。</p>
    </section>
    <footer class="mail-actions card">
      <p data-note role="status">保存将暂停发送并撤销原授权。启用需在本机另行核准。</p>
      <div class="controls">
        <button class="btn" type="button" data-reset disabled>撤销更改</button>
        <button class="btn primary" type="submit" data-save disabled>保存规则</button>
      </div>
    </footer>
  </form>
  <dialog class="mail-confirm" aria-labelledby="mail-confirm-title">
    <h3 id="mail-confirm-title">保存规则并暂停发送？</h3>
    <p data-summary></p>
    <p>原有的发送授权将被撤销。保存不会发信，恢复发送前需在本机重新核准。</p>
    <div class="controls">
      <button class="btn" type="button" data-cancel autofocus>取消</button>
      <button class="btn primary" type="button" data-confirm>确认保存并暂停发送</button>
    </div>
  </dialog>`;
}

function utcTime(value) {
  if (!value) return '…';
  const h = Number(value.slice(0, 2));
  return (h < 8 ? '前一日 ' : '') + String((h + 16) % 24).padStart(2, '0') + value.slice(2);
}

function draft(form) {
  const e = form.elements;
  const rules = {weekdays:selected(form,'weekdays').map(Number), start:e.start.value, end:e.end.value,
    weekly_agenda:e.weekly_agenda.checked};
  for (const key of Object.keys(fields)) rules[key] = e[key].valueAsNumber;
  const recipients = [...form.querySelectorAll('.mail-recipient')].map(row => {
    const tag = row.querySelector('[data-tag]')?.dataset.tag;
    return {...(tag ? {recipient_tag:tag} : {email:row.querySelector('[name=email]').value.trim()}),
      kinds:selected(row,'kind'), allow_titles:row.querySelector('[name=titles]').checked};
  });
  return {rules, recipients};
}

function editor(panel, ctx) {
  let current, saving = false, sequence = 0, conflict = false;
  const find = selector => panel.querySelector(selector);
  const hint = (text, error = false) => {
    const note = find('[data-note]');
    note.textContent = text;
    note.classList.toggle('mail-warn', error);
  };
  function stale() {
    conflict = true;
    hint('规则或授权已变更。草稿已保留，请核对后载入最新配置。', true);
    find('[data-save]').disabled = true;
    find('[data-reset]').textContent = '载入最新配置';
    find('[data-reset]').disabled = false;
  }
  async function refresh(discard = false) {
    if (saving) return;
    const key = ++sequence;
    const data = await ctx.api('/reminders/rules');
    if (key !== sequence) return;
    if (rulesDirty && !discard) {
      if (data.revision !== current.revision) stale();
    } else draw(data);
  }
  function draw(data) {
    current = data;
    conflict = false;
    panel.innerHTML = ruleForm(data);
    const form = find('form'), dialog = find('dialog'), add = find('[data-add]');
    const original = JSON.stringify(draft(form));
    const initialHint = find('[data-note]').textContent;
    const list = find('[data-recipients]');
    let payload;
    function changed() {
      const next = draft(form);
      const count = next.recipients.length;
      find('[data-utc-window]').textContent = `UTC ${utcTime(next.rules.start)}–${utcTime(next.rules.end)}`;
      rulesDirty = JSON.stringify(next) !== original;
      ctx.setDirty(rulesDirty);
      find('[data-count]').textContent = `${count} / 100`;
      find('[data-empty]').hidden = count > 0;
      add.disabled = count >= 100;
      find('[name=weekdays]').setCustomValidity(next.rules.weekdays.length ? '' : '请至少选择一个发送日。');
      form.elements.end.setCustomValidity(next.rules.end && next.rules.start >= next.rules.end
        ? '结束时间必须晚于开始时间，不支持跨天。' : '');
      const seen = new Set();
      [...list.children].forEach((row, i) => {
        const r = next.recipients[i];
        row.querySelector('[name=kind]').setCustomValidity(r.kinds.length ? '' : '请至少订阅一类记录。');
        if (r.email) {
          const value = r.email.toLowerCase();
          row.querySelector('[name=email]').setCustomValidity(seen.has(value) ? '邮箱地址重复。' : '');
          seen.add(value);
        } else row.querySelector('[name=email]')?.setCustomValidity('');
      });
      if (conflict) return;
      find('[data-reset]').disabled = find('[data-save]').disabled = !rulesDirty;
      hint(initialHint);
    }
    changed();
    form.oninput = changed;
    form.onclick = event => {
      const b = event.target.closest('button');
      if (!b || b.disabled) return;
      if (b.dataset.days) {
        form.querySelectorAll('[name=weekdays]').forEach(n => { n.checked = +n.value <= +b.dataset.days; });
      } else if (b === add) {
        list.insertAdjacentHTML('beforeend', addressRow());
        list.lastElementChild.querySelector('[name=email]').focus();
      } else if (b.hasAttribute('data-remove')) {
        const row = b.closest('.mail-recipient'), focus = row.nextElementSibling || row.previousElementSibling;
        row.remove();
        (focus?.querySelector('[data-remove]') || add).focus();
      } else return;
      changed();
    };
    find('[data-reset]').onclick = async () => {
      if (rulesDirty && !await BoardOverlay.confirm({
        title:'载入最新规则？', message:'放弃本页尚未保存的更改，载入最新规则？',
        confirmText:'放弃并载入', danger:true, className:'mail-confirm', parent:panel
      })) return;
      form.inert = true;
      try { await refresh(true); }
      catch (e) { hint(e.message, true); }
      finally { form.inert = false; }
    };
    form.onsubmit = event => {
      event.preventDefault();
      if (!rulesDirty || conflict || saving) return;
      payload = draft(form);
      const rows = payload.recipients, removed = data.recipients.length - rows.filter(r => r.recipient_tag).length;
      find('[data-summary]').textContent = `收件人 ${rows.length} 名（新增 ${rows.filter(r => r.email).length} 名，移除 ${removed} 名），其中 ${rows.filter(r => r.allow_titles).length} 名允许接收记录标题。`;
      dialog.showModal();
    };
    find('[data-cancel]').onclick = () => dialog.close();
    find('[data-confirm]').onclick = async () => {
      if (saving || conflict || !payload) return;
      ++sequence;
      saving = form.inert = true;
      dialog.close();
      hint('正在保存…');
      try {
        const saved = await ctx.api('/reminders/rules', {body:{...payload, base_revision:data.revision, confirm_pause:true}});
        draw(saved);
        ctx.toast('邮件规则已保存。发送已暂停，未发送邮件。');
      } catch (e) {
        if (e.status === 409) stale();
        else hint(e.message, true);
      } finally { saving = form.inert = false; }
    };
  }
  return refresh;
}

function previewMarkup(result) {
  const targets = result.recipient_previews || [];
  const items = result.items || [];
  const target = t => `<details>
    <summary>${recipient(t)} · ${esc(t.count)} 项 · ${t.allow_titles ? '含标题' : '不含标题'}</summary>
    <p class="mail-help">订阅范围：${esc(t.kinds.map(k => kinds[k] || k).join('、'))}</p>
    <pre>${esc(t.body)}</pre></details>`;
  const hit = item => `<div class="mail-hit">
    <span><span class="muted">${esc(kinds[item.kind])} #${esc(item.id)}</span> ${esc(item.title)}</span>
    <span class="mail-help">${esc([item.due,...item.labels].filter(Boolean).join(' · '))}</span>
  </div>`;
  return `<section class="card stack">
    <div class="mail-head">
      <h3>${esc(result.business_date)} · ${esc(result.count)} 项提醒</h3>${status(result)}
    </div>
    ${targets.length ? `<div><h3>按收件人核对正文</h3>${targets.map(target).join('')}</div>` :
      '<p class="muted">尚未设置收件人。以下仅为默认正文示例。</p><pre>' + esc(result.body) + '</pre>'}
  </section>
  <section class="card stack"><h3>全部命中记录（仅本机核对）</h3>
    <div>${items.length ? items.map(hit).join('') : '<p class="muted">没有需要提醒的记录。</p>'}</div>
  </section>`;
}

function preview(panel, ctx) {
  panel.innerHTML = `<div class="stack">
    <form class="card stack">
      <div class="mail-preview-bar">
        <label for="preview-date">预览日期<input type="date" id="preview-date"></label>
        <div class="controls">
          <button class="btn" type="button" data-runs>投递记录</button>
          <button class="btn primary" type="submit" data-preview>生成预览</button>
        </div>
      </div>
      <p class="mail-help">默认预览北京时间（UTC+8）的今天。按已保存的规则计算，不扣除已投递的提醒。实际投递还受时段和去重限制。</p>
      <p class="settings-notice" data-tone="warning" data-draft hidden>邮件规则有未保存的更改，本次预览不包含这些更改。</p>
    </form>
    <div class="mail-results stack" role="status"></div>
  </div>`;
  const date = panel.querySelector('#preview-date'), pane = panel.querySelector('.mail-results');
  const button = panel.querySelector('[data-preview]');
  let sequence = 0, manualDate = false;
  date.oninput = () => {
    manualDate = Boolean(date.value);
    ++sequence;
    button.disabled = false;
    pane.innerHTML = `<p class="settings-empty">${date.value ? '日期已变更，请生成新预览。' : '请选择预览日期。'}</p>`;
  };
  async function generate() {
    panel.querySelector('[data-draft]').hidden = !rulesDirty;
    // The server owns "today". A manual date is already a Beijing calendar date.
    const key = ++sequence, requested = manualDate ? date.value : null;
    button.disabled = true;
    pane.innerHTML = '<div class="card settings-state"><span class="settings-spinner" aria-hidden="true"></span>正在生成预览…</div>';
    try {
      const result = await ctx.api('/reminders/preview', {body:requested ? {date:requested} : {}});
      if (sequence === key) {
        date.value = result.business_date;
        pane.innerHTML = previewMarkup(result);
      }
    } catch (e) {
      if (sequence === key) {
        pane.innerHTML = '<div class="card settings-state" data-tone="error" role="alert"></div>';
        pane.firstElementChild.textContent = e.message;
      }
    } finally {
      if (sequence === key) button.disabled = false;
    }
  }
  panel.querySelector('form').onsubmit = event => { event.preventDefault(); generate(); };
  panel.querySelector('[data-runs]').onclick = () => ctx.navigate('mail-log');
  return generate;
}

function history(panel, ctx) {
  let filter = '';
  return async () => {
    const [legacy, plans] = await Promise.all([
      ctx.api('/reminders/runs'), ctx.api('/reminders/plan-runs').catch(() => null)
    ]);
    const result = {
      timezone:plans?.timezone || legacy.timezone, last_scan:plans?.last_scan || legacy.last_scan,
      runs:[...(plans?.runs || []), ...(legacy.runs || [])].sort((a,b) =>
        Date.parse(b.updated_at) - Date.parse(a.updated_at)),
      unknown:(plans?.unknown || 0) + (legacy.unknown || 0)
    };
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
        <summary>${esc(r.business_date)} · ${esc(r.plan_name || '旧版规则')} · ${recipient(r)} · ${esc(states[r.status] || '待核对')}</summary>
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
      <p class="mail-help">发送计划与旧版规则各保留最近 100 条记录。邮件服务器接收不代表已到达收件箱。</p>
      ${plans ? '' : '<p class="settings-notice" data-tone="warning">暂未读到计划投递记录，以下仅显示旧版结果。</p>'}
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
  const refresh = {'smtp':smtpEditor, 'report-mail':weeklyMailEditor, 'mail-rules':editor, 'mail-preview':preview, 'mail-log':history}[ctx.id](panel, ctx);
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
        <p class="mail-help">使用邮箱服务商提供的发信设置。密码或授权码只保存在本机，不会回显。
          保存不会连接服务器或发送邮件。</p>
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
        <span>自动提醒与周报手动投递分别开启。</span>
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
        <p class="mail-help">只填写有权查阅完整周报的地址。保存名单不会发信。收件人和抄送人都能看到彼此的邮箱。</p>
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
