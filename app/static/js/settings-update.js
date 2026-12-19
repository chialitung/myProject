// Only the two explicit user actions issue POSTs. A plan is an opaque reference, never a URL.
const titles = {
  idle:'尚未检查更新', current:'已是最新版本', manual:'需要手动更新',
  available:'有新版本可用', installed:'更新已安装', pending:'已下载，等待重启',
  unavailable:'暂时无法更新'
};
const kinds = {add:'新增', change:'修改', remove:'移除'};
function size(n) {
  if (n < 1024) return n + ' B';
  return n < 1048576 ? (n / 1024).toFixed(1) + ' KB' : (n / 1048576).toFixed(1) + ' MB';
}

export async function mount(panel, ctx) {
  panel.innerHTML = `
    <section class="card stack" aria-label="版本信息">
      <div class="up-line">
        <dl class="up-versions settings-readonly">
          <div><dt>当前版本</dt><dd data-current>读取中</dd></div>
          <div hidden><dt>目标版本</dt><dd data-target></dd></div>
        </dl>
        <div class="controls">
          <button class="btn primary" type="button" id="check-updates">检查更新</button>
          <button class="btn primary" type="button" id="install-update" hidden></button>
          <button class="btn primary" type="button" id="reload-update" hidden>刷新此页</button>
        </div>
      </div>
      <div class="up-status" role="status" aria-live="polite" aria-atomic="true">
        <h3 tabindex="-1"></h3>
        <p class="muted"></p>
      </div>
      <div class="up-line up-draft settings-notice" data-tone="warning" hidden>
        <span>有未保存的配置。请先保存或撤销修改。</span>
        <button class="btn tiny" type="button">查看未保存项</button>
      </div>
      <div class="up-restart settings-notice" data-tone="ok" hidden>
        <p>保存所有页面的编辑，在服务窗口按 <kbd>Ctrl + C</kbd> 停止服务。</p>
        <p>Linux 运行 <code>./start-linux.sh</code>，Windows 11 双击 <code>start-windows.bat</code>。服务启动后刷新页面，核对当前版本。</p>
      </div>
    </section>
    <section class="card" aria-labelledby="up-files-title" hidden>
      <div class="up-line"><h3 id="up-files-title">变更清单</h3><span class="muted" data-total></span></div>
      <ul class="up-files"></ul>
    </section>
    <details class="card up-help">
      <summary>哪些文件会更新？</summary>
      <p>检查时只读取 GitHub 上的签名清单。更新时逐个校验程序文件，未变化的文件、项目数据库、邮件配置和历史周报不动。</p>
      <p>只改界面时，更新后刷新页面即可。涉及服务端代码时，先下载，再通过启动脚本重启。需要手动升级时，不会自动改用全量安装。</p>
      <p>Git 开发目录只能检查，不能在这里安装。旧版没有可验证的签名清单时，需先手动升级到带签名的交付版。</p>
    </details>
    <dialog class="up-dialog" aria-labelledby="up-question" aria-describedby="up-plan up-effect">
      <h3 id="up-question"></h3><p id="up-plan"></p><p id="up-effect" class="muted"></p>
      <div class="controls">
        <button class="btn" type="button" autofocus>取消</button>
        <button class="btn primary" type="button" id="confirm-update"></button>
      </div>
    </dialog>`;
  const $ = selector => panel.querySelector(selector);
  const check = $('#check-updates'), install = $('#install-update'), reload = $('#reload-update');
  const dialog = $('dialog'), confirm = $('#confirm-update'), status = $('.up-status');
  const draft = $('.up-draft'), list = $('.up-files');
  let info = {}, busy = false, retryLocal = true, expires;

  function showDraft() {
    const blocked = Boolean(ctx.firstDraft());
    draft.hidden = !blocked;
    install.disabled = reload.disabled = blocked;
    return blocked;
  }
  draft.querySelector('button').onclick = () => ctx.navigate(ctx.firstDraft());
  function report(title, message = '', tone = '') {
    status.dataset.tone = tone;
    $('.up-status h3').textContent = title;
    $('.up-status p').textContent = message;
  }
  function render() {
    const {state, version, latest, mode, files, message, plan_id} = info;
    const offer = state === 'available' && ['hot','restart'].includes(mode) && latest && plan_id;
    $('[data-current]').textContent = version || '未识别';
    $('[data-target]').parentElement.hidden = !latest || latest === version;
    $('[data-target]').textContent = latest || '';
    check.hidden = state === 'installed' || state === 'pending';
    check.textContent = offer ? '重新检查' : '检查更新';
    check.classList.toggle('primary', !offer);
    install.hidden = !offer;
    install.textContent = mode === 'hot' ? '热更新' : '下载更新';
    reload.hidden = state !== 'installed';
    $('.up-restart').hidden = state !== 'pending';
    showDraft();
    let title = titles[state];
    if (offer) title = mode === 'hot' ? '仅界面变更，无需重启服务' : '下载后需重启服务';
    if (state === 'manual' && !latest) title = '仅支持检查更新';
    const tone = ['manual','unavailable','pending'].includes(state) ? 'warning' :
      ['current','installed'].includes(state) ? 'ok' : '';
    report(title, state === 'idle' ? '检查更新不会上传项目数据，也不会自动安装。' : message, tone);
    list.closest('section').hidden = !files?.length;
    list.replaceChildren();
    if (!files?.length) return;
    $('[data-total]').textContent = files.length + ' 个文件 · ' + size(info.bytes);
    for (const file of files) {
      const row = document.createElement('li');
      row.innerHTML = '<span></span><code></code><small></small>';
      row.firstChild.textContent = kinds[file.kind];
      row.querySelector('code').textContent = file.path;
      row.lastChild.textContent = file.kind === 'remove' ? '—' : size(file.size);
      list.append(row);
    }
  }

  async function request(action) {
    if (busy) return;
    busy = true;
    clearTimeout(expires);
    check.disabled = install.disabled = true;
    const applying = action === 'install';
    const title = applying ? '正在下载并校验文件…' :
      action === 'check' ? '正在检查更新…' : '正在读取本机版本…';
    report(title);
    try {
      const result = await ctx.api('/updates' + (action ? '/' + action : ''),
        applying ? {body:{plan_id:info.plan_id, confirm:true},timeout:150000} :
          action ? {body:{},timeout:30000} : {});
      if (!Object.hasOwn(titles, result.state) ||
          (applying && !['pending','installed','manual','unavailable'].includes(result.state))) {
        throw new Error('未能确认更新状态，请重新读取本机版本。');
      }
      info = result;
      retryLocal = false;
      render();
      if (info.state === 'available') {
        expires = setTimeout(() => {
          dialog.close();
          info = {version:info.version, state:'idle'};
          render();
          report('更新计划已过期', '请重新检查更新。', 'warning');
        }, 600000);
      }
    } catch (error) {
      // Never re-enable a stale plan or retry an install after a lost response.
      retryLocal = !action || (applying && !error.status);
      info = {state:'idle', version:retryLocal ? null : info.version};
      render();
      if (retryLocal) check.textContent = '读取本机状态';
      report(applying ? '未能确认更新结果' : action ? '检查更新失败' : '无法读取本机版本',
        error.message, 'error');
    } finally {
      busy = check.disabled = false;
      if (action && ctx.isActive()) $('.up-status h3').focus({preventScroll:true});
    }
  }

  check.onclick = () => request(retryLocal ? '' : 'check');
  install.onclick = () => {
    if (busy || install.hidden || showDraft()) return;
    const hot = info.mode === 'hot';
    $('#up-question').textContent = hot ? '确认热更新？' : '确认下载更新？';
    $('#up-plan').textContent = info.version + ' → ' + info.latest + ' · ' + $('[data-total]').textContent;
    $('#up-effect').textContent = '请先保存其他页面的编辑。' + (hot
      ? '将立即替换变更的界面文件，安装后请刷新已打开的看板页面。'
      : '本次只下载文件。停止服务并重新运行启动脚本后，才会安装新版本。');
    confirm.textContent = hot ? '确认热更新' : '确认下载';
    dialog.showModal();
  };
  dialog.querySelector('button').onclick = () => dialog.close();
  confirm.onclick = () => {
    if (!dialog.open) return;
    dialog.close();
    if (ctx.isActive() && !install.hidden && !showDraft()) request('install');
  };
  reload.onclick = () => { if (!showDraft()) location.reload(); };

  await request('');
  return () => {
    // Preserve a reviewed plan when returning from saving a draft; the engine checks it again.
    if (['available','installed'].includes(info.state)) showDraft();
    else return request('');
  };
}
