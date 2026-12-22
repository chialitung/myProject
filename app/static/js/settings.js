// 每个栏目只挂载一次。切换栏目隐藏而不销毁表单，已编辑的内容不会丢失。
const byId = id => document.getElementById(id);
const nav = byId('settings-nav');
const select = byId('settings-select');
const pending = byId('settings-pending');
const heading = byId('settings-title');
const pages = new Map();
const dirty = new Set();
const projectId = 1;
let project, initializing, current, toastTimer, toastHideTimer, routeSeq = 0, leaveGuard = null;

function toast(message, error = false) {
  const box = byId('settings-toast');
  clearTimeout(toastTimer);
  clearTimeout(toastHideTimer);
  box.dataset.error = String(Boolean(error));
  box.textContent = message;
  box.classList.add('show');
  toastTimer = setTimeout(() => {
    box.classList.remove('show');
    toastHideTimer = setTimeout(() => { box.textContent = ''; }, 160);
  }, error ? 7000 : 3500);
}

async function api(path, {body, method = body === undefined ? 'GET' : 'POST',
                          headers, timeout = 20000} = {}) {
  const options = new Headers(headers);
  options.set('Accept', 'application/json');
  if (method !== 'GET') {
    const session = path === '/database/check' || path === '/environment' ? await api('/database/session') : project;
    options.set('X-CSRF-Token', session.csrf_token);
    options.set('Content-Type', 'application/json');
    if (typeof body !== 'string' && !(body instanceof ArrayBuffer) && !ArrayBuffer.isView(body)) {
      body = JSON.stringify(body ?? {});
    }
  }
  let response;
  try {
    response = await (globalThis.BoardFetch || fetch)('/api/v1/projects/' + projectId + path, {
      method, body, headers:options, mode:'same-origin', credentials:'same-origin',
      redirect:'error', cache:'no-store', signal:AbortSignal.timeout(timeout)
    });
  } catch (cause) {
    const message = cause.name === 'TimeoutError' ? '等待本机服务响应超时。' : '暂时无法连接本机服务。';
    throw Object.assign(new Error(message), {status:0, cause});
  }
  if (response.status === 304) {
    const token = response.headers.get('X-CSRF-Token');
    if (token && project) project.csrf_token = token;
    return {unchanged:true, csrf_token:token};
  }
  const payload = await response.json().catch(() => null);
  if (!response.ok || !payload) {
    const error = payload?.error || {};
    throw Object.assign(new Error(error.message || (typeof payload?.detail==='string' && payload.detail) || '本机服务未返回有效数据。'), {
      status:response.ok ? 0 : response.status, fields:error.field_errors || [], code:error.code
    });
  }
  return payload;
}

function accept(snapshot) {
  if (!Number.isSafeInteger(snapshot?.revision) || !snapshot.data || !snapshot.csrf_token) {
    throw new Error('未能读取项目资料，请核对看板服务。');
  }
  if (project && snapshot.revision < project.revision) return;
  project = snapshot;
  const label = byId('settings-project');
  label.textContent = project.data.project?.name || '项目进展看板';
  label.title = label.textContent;
}

function protectDraft(event) {
  event.preventDefault();
  event.returnValue = true;
}

function setDirty(id, changed) {
  const {marker, option, label} = pages.get(id);
  if (changed) dirty.add(id); else dirty.delete(id);
  marker.hidden = !changed;
  option.textContent = label + (changed ? ' · 未保存' : '');
  pending.hidden = !dirty.size;
  pending.textContent = dirty.size + ' 项未保存';
  pending.setAttribute('aria-label', `查看未保存的栏目（${dirty.size} 项）`);
  pending.title = '前往第一个未保存的栏目';
  if (dirty.size) window.addEventListener('beforeunload', protectDraft);
  else window.removeEventListener('beforeunload', protectDraft);
}

async function activate(page) {
  const {panel, id} = page;
  if (page.busy) return;
  page.busy = true;
  panel.setAttribute('aria-busy', 'true');
  try {
    if (page.mounted) {
      if (typeof page.onReturn === 'function') await page.onReturn();
      return;
    }
    const loading = document.createElement('div');
    loading.className = 'card settings-state';
    loading.setAttribute('role', 'status');
    const spinner = document.createElement('span');
    spinner.className = 'settings-spinner';
    spinner.setAttribute('aria-hidden', 'true');
    loading.append(spinner, document.createTextNode('正在载入…'));
    panel.replaceChildren(loading);
    if (!project && id !== 'database') {
      initializing ??= api('/board').then(accept).finally(() => { initializing = null; });
      await initializing;
    }
    const module = await import('./settings-' + panel.dataset.module + '.js');
    if (current !== page) return;
    panel.replaceChildren();
    page.onReturn = await module.mount(panel, {
      id, projectId, get project() { return project; },
      api, accept, toast, navigate,
      setDirty: changed => setDirty(id, changed),
      firstDraft: () => dirty.values().next().value,
      isActive: () => current === page
    });
    page.mounted = true;
  } catch (error) {
    // A refresh failure must never replace an existing editor or its unsaved draft.
    if (page.mounted || dirty.has(id)) {
      if (current === page) toast(error.message || '暂时无法更新，已保留原有内容。', true);
      return;
    }
    const message = document.createElement('div');
    message.className = 'card settings-state settings-error';
    message.dataset.tone = 'error';
    message.setAttribute('role', 'alert');
    const reason = document.createElement('span');
    reason.textContent = error.status !== undefined || project === undefined
      ? error.message : '无法打开此栏目，请重试。';
    const retry = document.createElement('button');
    retry.type = 'button';
    retry.className = 'btn';
    retry.textContent = '重试';
    retry.onclick = () => { focusHeading(); activate(page); };
    message.append(reason, retry);
    panel.replaceChildren(message);
  } finally {
    page.busy = false;
    panel.removeAttribute('aria-busy');
  }
}

function focusHeading() {
  (select.offsetWidth ? select : heading).focus({preventScroll:true});
}

async function route(focus = true) {
  const seq = ++routeSeq;
  const page = pages.get(location.hash.slice(1)) || pages.get('mail-plans');
  if (location.hash !== '#' + page.id) history.replaceState(null, '', '#' + page.id);
  if (current === page) return;
  if (current) {
    const leaving = current;
    leaveGuard ??= Promise.resolve().then(() => leaving.onReturn?.beforeLeave?.()).finally(() => { leaveGuard = null; });
    const allowed = await leaveGuard;
    if (seq !== routeSeq) return;
    if (allowed === false) {
      history.replaceState(null, '', '#' + leaving.id);
      select.value = leaving.id;
      return;
    }
    leaving.panel.querySelector('dialog[open]')?.close();
    leaving.panel.hidden = true;
    leaving.link.removeAttribute('aria-current');
  }
  current = page;
  page.panel.hidden = false;
  page.link.setAttribute('aria-current', 'page');
  select.value = page.id;
  heading.textContent = page.label;
  const guide = byId('settings-guide');
  guide.open = false;
  guide.hidden = !page.link.dataset.description;
  byId('settings-description').textContent = page.link.dataset.description || '';
  document.title = page.label + ' · 配置中心 · 项目进展看板';
  window.scrollTo(0, 0);
  if (focus) focusHeading();
  await activate(page);
}

function navigate(id) {
  if (!pages.has(id)) return;
  if (current?.id === id) {
    window.scrollTo(0, 0);
    focusHeading();
    return;
  }
  history.pushState(null, '', '#' + id);
  route();
}

for (const group of nav.querySelectorAll('[role=group]')) {
  const options = document.createElement('optgroup');
  options.label = group.querySelector('h2').textContent;
  select.append(options);
  for (const link of group.querySelectorAll('a')) {
    const id = link.hash.slice(1);
    const label = link.querySelector('span').textContent;
    const marker = document.createElement('small');
    marker.hidden = true;
    marker.textContent = '未保存';
    link.append(marker);
    link.setAttribute('aria-controls', id);
    link.onclick = event => {
      if (event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      navigate(id);
    };
    const option = new Option(label, id);
    options.append(option);
    pages.set(id, {id, label, link, option, marker, panel:byId(id)});
  }
}
nav.addEventListener('keydown', event => {
  const links = [...nav.querySelectorAll('a')];
  const index = links.indexOf(event.target);
  if (index < 0 || event.altKey || event.metaKey || event.ctrlKey || event.shiftKey) return;
  const next = {ArrowUp:index-1, ArrowDown:index+1, Home:0, End:links.length-1}[event.key];
  if (!Number.isInteger(next)) return;
  event.preventDefault();
  links.at(next % links.length).focus();
});
pending.onclick = () => navigate(dirty.values().next().value);
select.onchange = () => navigate(select.value);
history.scrollRestoration = 'manual';
window.addEventListener('popstate', () => route());
window.addEventListener('hashchange', () => route());
route(false);

const environmentSwitch = byId('environment-switch');
environmentSwitch.onclick = async event => {
  const button = event.target.closest('button');
  if (!button || button.getAttribute('aria-pressed') === 'true' || environmentSwitch.inert) return;
  if (dirty.size) {
    toast('请先保存或取消当前配置修改，再切换环境。', true);
    return;
  }
  const target = button.dataset.environment;
  const testing = target === 'test';
  const confirmed = await BoardOverlay.confirm({
    title:'切换到' + button.textContent + '？',
    message:(testing
      ? '首次使用会复制生产库，工作项、风险项和事项标题加 T 前缀。以后使用原测试库，测试环境禁止发信。'
      : '切换后将读写生产库。测试数据会保留，不会合并到生产库。') +
      '\n本机看板将切换数据库，未暂存的分析会结束。请先保存其他页面的草稿，切换后刷新。',
    confirmText:'切换到' + button.textContent, danger:!testing
  });
  if (!confirmed || dirty.size) return;
  document.body.inert = true;
  try {
    await api('/environment', {body:{environment:target}, timeout:60000});
    try { localStorage.setItem('tm-board-environment', target); } catch { /* Server also guards stale pages. */ }
    location.reload();
  } catch (error) {
    document.body.inert = false;
    toast(error.message, true);
  }
};
