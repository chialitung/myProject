// Never round-trip saved credentials. Only explicit replacement includes api_key.
// A plain change signal lets an open report refresh without sharing any settings.
function notifyReports() {
  try {
    const channel = new BroadcastChannel('tm-board-deepseek');
    channel.postMessage('changed');
    channel.close();
  } catch { /* The report can also read a new snapshot manually. */ }
}

export async function mount(panel, ctx) {
  panel.textContent = '正在读取本机配置…';
  let saved = await ctx.api('/deepseek');
  let busy = false, stale = false, replacing = false;
  panel.innerHTML = `
    <form class="card stack" autocomplete="off" novalidate>
      <fieldset class="stack" aria-label="DeepSeek 配置">
        <div class="ds-row">
          <label class="ds-switch"><input id="deepseek-enabled" type="checkbox">启用 DeepSeek 周报提炼</label>
          <span id="deepseek-state" class="ds-state"></span>
        </div>
        <div class="ds-fields">
          <div class="ds-field">
            <label for="deepseek-key">API 密钥（API Key）</label>
            <strong hidden>API 密钥（API Key）</strong>
            <div class="ds-source ds-row" hidden>
              <span></span><button id="deepseek-replace" class="btn tiny" type="button">更换密钥</button>
            </div>
            <input id="deepseek-key" type="password" placeholder="粘贴 DeepSeek API 密钥"
              autocomplete="new-password" autocapitalize="none" spellcheck="false" aria-describedby="deepseek-help">
          </div>
          <div class="ds-field">
            <label for="deepseek-model">周报模型</label>
            <select id="deepseek-model" required></select>
          </div>
          <p id="deepseek-help" class="ds-help"></p>
        </div>
        <div class="ds-row">
          <div class="controls">
            <button id="deepseek-save" class="btn primary" type="submit">保存配置</button>
            <button id="deepseek-test" class="btn" type="button">测试连接</button>
          </div>
          <button id="deepseek-clear" class="btn ghost danger" type="button" hidden>清除密钥</button>
        </div>
      </fieldset>
      <div class="ds-row" data-feedback>
        <p id="deepseek-status" role="status" aria-live="polite" aria-atomic="true"></p>
        <button class="btn tiny" type="button" id="deepseek-reset" hidden>撤销修改</button>
      </div>
    </form>
    <section class="card stack ds-usage">
      <div class="ds-row">
        <h3>如何用于周报？</h3>
        <a href="/reports" target="_blank" rel="noopener" title="在新标签页打开周报中心">打开周报中心 <span aria-hidden="true">↗</span></a>
      </div>
      <p>启用并保存后，在周报中心选定汇报日期，点击「生成并下载周报」。</p>
      <p class="ds-help">点击生成即授权本次向 DeepSeek 发送相关记录的标题、正文和关联，调用可能产生费用。关闭后暂停生成周报，仍可查看历史周报。</p>
    </section>
    <dialog aria-labelledby="deepseek-question" aria-describedby="deepseek-effect">
      <h3 id="deepseek-question"></h3><p id="deepseek-effect"></p>
      <div class="controls">
        <button class="btn" type="button" autofocus>取消</button>
        <button id="deepseek-confirm" class="btn" type="button"></button>
      </div>
    </dialog>`;

  const $ = selector => panel.querySelector(selector);
  const enabled = $('#deepseek-enabled'), model = $('#deepseek-model'), key = $('#deepseek-key');
  const save = $('#deepseek-save'), test = $('#deepseek-test'), clear = $('#deepseek-clear');
  const reset = $('#deepseek-reset'), status = $('#deepseek-status');
  const dialog = $('dialog'), confirm = $('#deepseek-confirm');
  const unavailable = () => saved.source === 'unavailable';
  const known = () => saved.models.some(item => item.id === saved.model);
  const changed = () => enabled.checked !== saved.enabled || model.value !== (known() ? saved.model : '') ||
    (!key.hidden && key.value !== '');

  function notice(text = '', tone = '') {
    status.textContent = text;
    status.dataset.tone = tone;
  }

  function sync() {
    const dirty = changed();
    const blocked = unavailable() || stale;
    ctx.setDirty(dirty);
    $('fieldset').disabled = busy || blocked;
    $('#deepseek-state').textContent = unavailable() ? '配置不可用' : stale ? '请重新读取' :
      enabled.checked !== saved.enabled ? (enabled.checked ? '保存后启用' : '保存后关闭') :
      saved.enabled ? '当前已启用' : '当前未启用';
    test.disabled = dirty || !saved.has_key || !known() || replacing;
    save.disabled = !dirty;
    clear.hidden = !saved.has_key || dirty || replacing;
    reset.disabled = busy;
    reset.hidden = !dirty && !blocked && !replacing;
    reset.textContent = blocked ? (dirty ? '放弃修改并重新读取' : '重新读取') : '撤销修改';
    $('[data-feedback]').hidden = !status.textContent && reset.hidden;
  }

  function render(data) {
    saved = data;
    stale = replacing = false;
    key.value = '';
    key.removeAttribute('aria-invalid');
    key.hidden = key.disabled = $('label[for=deepseek-key]').hidden = saved.has_key;
    $('.ds-source').hidden = $('.ds-field strong').hidden = !saved.has_key;
    $('.ds-source span').textContent = saved.source === 'environment' ? '来自环境变量' : '已保存在本机';
    clear.textContent = saved.source === 'environment' ? '停用环境密钥' : '清除密钥';
    enabled.checked = saved.enabled;
    model.replaceChildren(...saved.models.map(item => new Option(item.label, item.id)));
    if (!known()) model.add(new Option('请选择可用模型', '', true, true), 0);
    model.value = known() ? saved.model : '';
    $('#deepseek-help').textContent = saved.has_key
      ? '关闭周报提炼会保留密钥。测试连接只查询官方模型列表，不生成周报。'
      : '新密钥以明文保存在本机当前用户的私有配置文件中，不写入项目或导出文件。';
    notice();
    if (unavailable()) notice('无法读取本机配置，请检查当前用户的私有配置文件和目录权限。', 'error');
    else if (!known()) notice('原模型不在当前列表中，请重新选择后保存。', 'warning');
    sync();
  }

  function edited() {
    key.removeAttribute('aria-invalid');
    notice(changed() ? '修改尚未生效。请先保存，再测试连接。' : '');
    sync();
  }
  $('fieldset').oninput = edited;
  $('#deepseek-replace').onclick = () => {
    replacing = true;
    $('.ds-source').hidden = $('.ds-field strong').hidden = true;
    key.hidden = key.disabled = $('label[for=deepseek-key]').hidden = false;
    $('#deepseek-help').textContent = '留空保留原密钥。新密钥以明文保存在本机当前用户的私有配置文件中。';
    edited();
    key.focus();
  };

  async function request(action, body) {
    if (busy) return;
    busy = true;
    notice({load:'正在读取本机配置…', save:'正在保存…', clear:'正在停用密钥…', test:'正在测试连接…'}[action]);
    sync();
    try {
      if (action === 'test') {
        const result = await ctx.api('/deepseek/test', {body:{confirm:true}, timeout:30000});
        notice(result.message, result.ok ? 'ok' : 'error');
        return;
      }
      const result = await ctx.api('/deepseek', {body});
      render(result);
      if (action !== 'load') {
        notifyReports();
        notice(action === 'clear' ? '已停用密钥并关闭周报提炼。' :
          result.enabled ? '已保存并启用。周报中心会自动使用新设置。' : '已保存，周报提炼已关闭。', 'ok');
      }
    } catch (error) {
      // Never echo a raw credential or upstream failure in the page.
      if (action === 'test') notice('未能完成连接测试，请检查本机服务和网络。', 'error');
      else if (error.status === 409) {
        stale = true;
        notice('配置已在其他窗口更改。请重新读取后再编辑。', 'warning');
      } else if (error.status === 422) notice('无法保存，请检查密钥格式和所选模型。', 'error');
      else {
        stale = true;
        notice('未能确认当前设置。请检查本机服务及配置文件权限，再重新读取。', 'error');
      }
    } finally {
      busy = false;
      sync();
    }
  }

  $('form').onsubmit = event => {
    event.preventDefault();
    if (busy || stale || unavailable() || !changed()) return;
    const value = key.hidden ? '' : key.value;
    if ((enabled.checked && !saved.has_key && !value) ||
        (value && (value.length > 512 || !/^[A-Za-z0-9._~+/-]+=*$/.test(value)))) {
      notice(value ? '请输入完整密钥，不要包含空格或 Bearer 前缀。' : '请先填写 API 密钥再启用。', 'error');
      key.setAttribute('aria-invalid', 'true');
      key.focus();
      return;
    }
    if (!model.value) {
      notice('请选择周报模型。', 'error');
      model.focus();
      return;
    }
    const body = {revision:saved.revision, enabled:enabled.checked, model:model.value};
    if (value) body.api_key = value;
    request('save', body);
  };
  reset.onclick = () => stale || unavailable() ? request('load') : render(saved);

  function ask(action) {
    if (busy || stale || unavailable() || changed() || replacing || !saved.has_key) return;
    const testing = action === 'test';
    $('#deepseek-question').textContent = testing ? '测试 DeepSeek 连接？' : '停用密钥并关闭周报提炼？';
    const effect = saved.source === 'environment'
      ? '将停止使用环境密钥，不修改系统环境变量。' : '将删除本机保存的密钥，不会改用环境变量。';
    $('#deepseek-effect').textContent = testing
      ? '本次会将已保存的密钥发送到 DeepSeek 官方接口（api.deepseek.com），仅查询模型列表。不会发送项目数据，也不会生成周报。'
      : effect + '再次启用需要重新输入密钥。' + (known() ? '' : '模型将重置为 ' + saved.models[0].label + '。');
    confirm.className = testing ? 'btn primary' : 'btn danger';
    confirm.textContent = testing ? '确认测试' : '确认停用';
    confirm.onclick = () => {
      if (!dialog.open) return;
      dialog.close();
      if (!ctx.isActive() || changed()) return;
      if (testing) request('test');
      else request('clear', {revision:saved.revision, enabled:false, clear_key:true,
        model:known() ? saved.model : saved.models[0].id});
    };
    dialog.showModal();
  }
  $('dialog button').onclick = () => dialog.close();
  test.onclick = () => ask('test');
  clear.onclick = () => ask('clear');

  // Leave no unsaved credential on a page restored from the back/forward cache.
  window.addEventListener('pagehide', () => {
    if (key.value) { key.value = ''; edited(); }
  });
  render(saved);
  return () => {
    if (!busy && !changed() && !replacing) return request('load');
  };
}
