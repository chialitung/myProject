// Settings-only module. A change is a draft until the operator confirms a disarming save.
const kinds = {task:'工作项',stage:'阶段',risk:'风险',agenda:'事项'};
const fields = {task_lead:'工作项提前',stage_lead:'阶段提前',risk_lead:'风险提前',
  late_every:'逾期间隔',missing_every:'待补信息间隔'};
const states = {accepted:'邮件服务器已接收',sending:'发送中',pending:'待投递',claimed:'准备投递',
  retry_wait:'等待重试',unknown:'结果待核实',cancelled:'已取消',expired:'已过期',paused:'已暂停',exhausted:'重试已用尽'};
const pauses = {unconfigured:'尚未配置',config_changed:'规则已更改，需重新核准',imported:'导入后已暂停，需重新核准',
  timezone_changed:'项目时区已更改，需重新核准',manual:'已手动停用',review_required:'需重新核对发送设置',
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
        <span class="mail-help">项目时区 ${esc(data.timezone)}，不含结束时刻，不可跨天。</span>
      </div>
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
        <button type="button" class="btn tiny" data-add>＋ 添加收件人</button>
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
      if (rulesDirty && !window.confirm('放弃本页尚未保存的更改，载入最新规则？')) return;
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
      <div class="controls">
        <label for="preview-date">预览日期</label>
        <input type="date" id="preview-date" required value="${esc(ctx.project.business_date)}">
        <button class="btn primary" type="submit" data-preview>生成预览</button>
        <button class="btn" type="button" data-runs>投递记录</button>
      </div>
      <p class="mail-help">按项目时区 ${esc(ctx.project.timezone)} 和已保存的规则计算，不扣除已投递的提醒。实际投递还受时段和去重限制。</p>
      <p class="mail-warn" data-draft hidden>邮件规则有未保存的更改，本次预览不包含这些更改。</p>
    </form>
    <div class="mail-results stack" role="status"></div>
  </div>`;
  const date = panel.querySelector('#preview-date'), pane = panel.querySelector('.mail-results');
  const button = panel.querySelector('[data-preview]');
  let sequence = 0;
  date.oninput = () => {
    ++sequence;
    button.disabled = false;
    pane.textContent = date.value ? '日期已变更，请生成新预览。' : '请选择预览日期。';
  };
  async function generate() {
    panel.querySelector('[data-draft]').hidden = !rulesDirty;
    if (!date.value) return;
    const key = ++sequence, requested = date.value;
    button.disabled = true;
    pane.textContent = '正在生成预览…';
    try {
      const result = await ctx.api('/reminders/preview', {body:{date:requested}});
      if (sequence === key && date.value === requested) pane.innerHTML = previewMarkup(result);
    } catch (e) {
      if (sequence === key) pane.textContent = e.message;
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
    const result = await ctx.api('/reminders/runs');
    let zone = ctx.project.timezone;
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
        <summary>${esc(r.business_date)} · ${recipient(r)} · ${esc(states[r.status] || '待核对')}</summary>
        <p>${notes.join(' · ')}</p>
        ${r.batch_id ? `<p class="mail-help">批次编号：${esc(r.batch_id)}</p>` : ''}
        ${r.message_id ? `<p class="mail-help">邮件标识：${esc(r.message_id)}</p>` : ''}
      </details>`;
    };
    panel.innerHTML = `<section class="card stack">
      <div class="mail-head">
        <h3>最近扫描：${time(result.last_scan)} · ${esc(zone)}</h3>
        <select aria-label="按投递状态筛选"${rows.length ? '' : ' disabled'}>
          <option value="">全部状态（${rows.length}）</option>
          ${options.map(k => `<option value="${k}">${states[k]}</option>`).join('')}
        </select>
      </div>
      <p class="mail-help">展示最近 100 条记录。邮件服务器接收不代表已到达收件箱。</p>
      ${result.unknown ? `<p role="alert" class="mail-warn">有 ${esc(result.unknown)} 批投递结果待核实，请先核对邮件服务器记录，勿直接重发。</p>` : ''}
      <div class="mail-results" role="status"></div>
    </section>`;
    const select = panel.querySelector('select');
    select.value = filter;
    select.onchange = () => {
      filter = select.value;
      const visible = rows.filter(r => !filter || r.status === filter);
      panel.querySelector('.mail-results').innerHTML = visible.length
        ? visible.map(row).join('') : '<p class="muted">还没有投递记录。</p>';
    };
    select.onchange();
  };
}

export async function mount(panel, ctx) {
  const refresh = {'mail-rules':editor, 'mail-preview':preview, 'mail-log':history}[ctx.id](panel, ctx);
  await refresh();
  return refresh;
}
