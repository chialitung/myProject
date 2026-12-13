import './preferences.js';

// This picker is deliberately outside the saved-preferences form. Switching palettes
// must never submit, reset or re-render a draft in any of the settings panels.
function bindThemePicker(panel) {
  const picker = panel.querySelector('#theme-picker');
  const notice = picker.querySelector('[data-theme-notice]');
  const reset = picker.querySelector('[data-reset-theme]');
  const theme = globalThis.BoardTheme;
  if (!theme) {
    picker.disabled = true;
    notice.textContent = '主题组件加载失败，请刷新页面后重试。';
    return;
  }
  const explain = '选中即生效，自动同步到此浏览器的看板、配置和周报中心。';
  function display(value, persisted, initial = false) {
    const active = picker.querySelector(value === 'cranberry' ? '#theme-cranberry' : '#theme-default');
    active.checked = true;
    reset.disabled = value === 'default';
    const label = active.labels[0].querySelector('strong').textContent;
    notice.textContent = initial ? explain : persisted
      ? '已切换至' + label + '，此浏览器的其他页面将同步更新。'
      : '已在当前页面切换至' + label + '。浏览器未允许本机存储，未保存此选择。';
  }
  display(theme.get(), true, true);
  picker.addEventListener('change', event => {
    if (event.target.name === 'theme' && event.target.checked) theme.set(event.target.value);
  });
  reset.onclick = () => theme.reset();
  window.addEventListener('boardthemechange', ({detail}) => display(detail.theme, detail.persisted));
}

export async function mount(panel, ctx) {
  const pref = globalThis.BoardPreferences;
  const compare = (a,b) => Object.keys(a).every(k=>a[k]===b[k]);
  let previous = pref.get();
  panel.innerHTML = `
    <fieldset id="theme-picker" class="card stack" aria-labelledby="theme-title" aria-describedby="theme-description">
      <div class="theme-heading">
        <h3 id="theme-title">主题色</h3>
        <button class="btn ghost tiny" type="button" data-reset-theme>恢复默认色</button>
      </div>
      <div class="theme-choices">
        <label for="theme-default">
          <span class="theme-swatch" aria-hidden="true"></span>
          <span><strong>青绿</strong><small>#006D68</small></span>
          <input type="radio" name="theme" id="theme-default" value="default">
        </label>
        <label for="theme-cranberry">
          <span class="theme-swatch" aria-hidden="true"></span>
          <span><strong>莓红</strong><small>#D31145</small></span>
          <input type="radio" name="theme" id="theme-cranberry" value="cranberry">
        </label>
      </div>
      <p id="theme-description" role="status" class="small muted" aria-live="polite" data-theme-notice></p>
    </fieldset>
    <form class="card stack" id="preferences-form">
      <div><h3>打开页面时的默认显示</h3><p class="muted small">仅保存在这个浏览器。重新打开看板或周报中心时生效，不改变项目数据，也不改变通知规则。</p></div>
      <div class="prefs-fields">
        <label for="view-work-scope">首页关键工作范围
          <select id="view-work-scope" name="workScope">
            <option value="all">全部（至下周末）</option><option value="late">逾期</option>
            <option value="week">本周</option><option value="next">下周</option>
          </select>
        </label>
        <label for="view-agenda-order">首页待处理事项排序
          <select id="view-agenda-order" name="agendaOrder"><option value="new">最新登记优先</option><option value="due">到期优先</option></select>
        </label>
        <label for="view-report-source">周报默认数据来源
          <select id="view-report-source" name="reportSource">
            <option value="auto">自动（正式版默认 SQLite）</option><option value="sqlite">当前服务版 SQLite</option>
            <option value="project_json">优先原 JSON，备用 SQLite</option>
          </select>
        </label>
      </div>
      <p class="small muted">周报仍应在读取快照前核对实际来源。此偏好不会更改任何历史稿件。</p>
      <div class="controls">
        <button class="btn primary" type="submit" data-save-preferences>保存偏好</button>
        <button class="btn ghost" type="button" data-reset-preferences>恢复默认</button>
      </div>
      <p class="small" data-preference-notice role="status" aria-live="polite"></p>
    </form>
    <section class="card stack">
      <h3>项目运行口径（只读）</h3>
      <dl class="prefs-runtime">
        <div><dt>项目业务日期</dt><dd data-config-date></dd></div>
        <div><dt>项目时区</dt><dd data-config-zone></dd></div>
        <div><dt>看板数据同步</dt><dd>可见页面约每 5 秒检查，未保存的草稿不覆盖</dd></div>
      </dl>
      <p class="small muted">时区影响全项目日期、提醒与周报，不在此处修改。</p>
    </section>`;
  bindThemePicker(panel);
  const form = panel.querySelector('form');
  const save = panel.querySelector('[data-save-preferences]');
  const reset = panel.querySelector('[data-reset-preferences]');
  const notice = panel.querySelector('[data-preference-notice]');
  const read = () => Object.fromEntries(new FormData(form));
  const fill = data => { for (const [key,value] of Object.entries(data)) form.elements[key].value=value; };
  const changed = () => {
    const dirty = !compare(read(),previous);
    save.disabled = !dirty;
    ctx.setDirty(dirty);
    return dirty;
  };
  function confirmStore(operation, done) {
    try {
      previous = operation();
      fill(previous);
      changed();
      notice.textContent = done;
    } catch {
      notice.textContent = '此浏览器未允许本机存储，偏好没有保存。';
      ctx.toast(notice.textContent,true);
    }
  }
  fill(previous);
  changed();
  form.onchange = () => { notice.textContent=''; changed(); };
  form.onsubmit = e => {
    e.preventDefault();
    if(changed()) confirmStore(()=>pref.set(read()),'已保存。重新打开对应页面后生效。');
  };
  reset.onclick = () => confirmStore(()=>pref.reset(),'已恢复为原默认值。');
  panel.querySelector('[data-config-date]').textContent=ctx.project?.business_date || '未读取';
  panel.querySelector('[data-config-zone]').textContent=ctx.project?.timezone || '未读取';
}
