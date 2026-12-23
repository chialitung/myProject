'use strict';
const BoardQuickCreate = (() => {
  const KIND = {task: '工作项', risk: '风险项', agenda: '事项', progress: '进展', requirement: '需求'};
  const TYPE = {report: '汇报', communicate: '沟通', decide: '决策'};
  const FIELD_LABEL = {
    detail: '描述', desc: '风险描述', action: '避险举措', type: '类型', owner: '经办人',
    requester: '提出人', planStart: '计划开始', dueDate: '计划完成', due: '计划完成',
    proposedAt: '提出日期', date: '日期', body: '内容', version: '目标版本',
    moduleId: '所属模块', stageId: '所属阶段',
  };
  const esc = v => String(v == null ? '' : v).replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));

  function keyLabel(key) {
    const value = String(key || '');
    const at = value.indexOf(':');
    if (at < 0) return value;
    const kind = value.slice(0, at), id = value.slice(at + 1);
    if (kind === 'task') return 'T' + id;
    if (kind === 'risk') return 'R' + id;
    if (kind === 'agenda') return 'A' + id;
    if (kind === 'requirement') return '需求 ' + String(id).slice(0, 8);
    return value;
  }

  function displayField(field, value, opts) {
    if (field === 'moduleId') return opts.resolveModule ? opts.resolveModule(value) : String(value);
    if (field === 'stageId') return opts.resolveStage ? opts.resolveStage(value) : String(value);
    if (field === 'type') return TYPE[value] || value;
    return String(value);
  }

  function fieldsHtml(item, opts) {
    const f = item.fields || {};
    const rows = [];
    for (const [field, label] of Object.entries(FIELD_LABEL)) {
      if (field === 'body' || field === 'detail' || field === 'desc' || field === 'action') continue;
      const value = f[field];
      if (value === null || value === undefined || value === '') continue;
      rows.push(`<span><b>${esc(label)}</b> ${esc(displayField(field, value, opts))}</span>`);
    }
    const prose = item.kind === 'progress' ? f.body : item.kind === 'risk' ? [f.desc, f.action].filter(Boolean).join('\n') : item.kind === 'requirement' ? f.description : item.kind === 'agenda' ? f.detail : f.detail;
    const excerpt = String(prose || '').trim();
    const text = excerpt.length > 180 ? excerpt.slice(0, 180) + '…' : excerpt;
    return `${rows.length ? `<div class="qc-fields">${rows.join('')}</div>` : ''}${text ? `<p class="qc-text">${esc(text)}</p>` : ''}`;
  }

  function gapsHtml(item) {
    const gaps = item.gaps || [];
    const required = gaps.filter(g => g.level === 'required').map(g => g.label);
    const recommended = gaps.filter(g => g.level === 'recommended').map(g => g.label);
    if (!required.length && !recommended.length) return '';
    return `<p class="qc-gaps">${required.length ? `<span class="qc-required">缺少必填：${esc(required.join('、'))}</span>` : ''}${recommended.length ? `<span>建议补充：${esc(recommended.join('、'))}</span>` : ''}</p>`;
  }

  function targetHtml(item, index, selections) {
    if (item.kind !== 'progress') return '';
    const candidates = item.fields?.targetCandidates || [];
    if (!candidates.length) return '<p class="qc-gaps">未找到可关联的记录，请在对应记录中直接记录进展。</p>';
    const selected = selections.get(index) ?? item.fields?.targetKey ?? '';
    return `<label class="qc-target">所属记录<select data-qc-target="${index}"><option value="">选择所属记录</option>${candidates.map(c => `<option value="${esc(c.key)}"${c.key === selected ? ' selected' : ''}>${esc(KIND[c.kind] || '记录')} ${esc(keyLabel(c.key))} · ${esc(c.title)}</option>`).join('')}</select></label>`;
  }

  function mount(container, opts = {}) {
    const root = document.createElement('div');
    root.className = 'quick-create qc-embed';
    root.innerHTML = '<div class="qc-status" role="status"></div><div class="qc-error" role="alert"></div><div class="qc-results"></div>';
    container.replaceChildren(root);
    const results = root.querySelector('.qc-results');
    const error = root.querySelector('.qc-error');
    const status = root.querySelector('.qc-status');
    const selections = new Map();
    let cache = [];
    let busy = false;
    let parsing = false;
    let generation = 0;
    let destroyed = false;

    function render() {
      if (destroyed) return;
      if (!cache.length) {
        results.innerHTML = '';
        return;
      }
      results.innerHTML = `<h3 class="qc-results-title">解析结果 <small>${cache.length} 条</small></h3>` + cache.map((item, index) => {
        const blocked = item.kind === 'progress' && !(item.fields?.targetCandidates || []).length;
        return `<article class="qc-item" data-qc-item="${index}">
          <header><span class="qc-kind">${esc(KIND[item.kind] || item.kind)}</span><strong>${esc(item.title || '')}</strong></header>
          ${fieldsHtml(item, opts)}
          ${gapsHtml(item)}
          ${targetHtml(item, index, selections)}
          <div class="qc-actions"><button type="button" class="btn" data-qc-open="${index}"${blocked ? ' disabled' : ''}>打开创建</button></div>
        </article>`;
      }).join('');
    }

    async function parse(textValue, hint = '', day = '') {
      if (busy || destroyed) return false;
      const text = String(textValue || '').trim();
      if (!text) {
        error.textContent = '请粘贴或输入待解析的文字';
        return false;
      }
      if (String(textValue).length > 4000) {
        error.textContent = '解析内容请控制在 4000 字内';
        return false;
      }
      busy = true;
      parsing = true;
      const gen = ++generation;
      error.textContent = '';
      status.textContent = '正在解析…';
      try {
        const result = await BoardRecordCheck.parse(textValue, hint, day || '');
        if (destroyed || gen !== generation) return false;
        cache = Array.isArray(result.items) ? result.items : [];
        selections.clear();
        render();
        if (!cache.length) error.textContent = '未识别出可创建的记录，可补充细节后重试或切换深度整理';
        return true;
      } catch (err) {
        if (!destroyed && gen === generation) error.textContent = err?.message || '解析未完成，请稍后重试';
        return false;
      } finally {
        busy = false;
        parsing = false;
        if (!destroyed) status.textContent = '';
      }
    }

    root.addEventListener('click', async event => {
      const button = event.target.closest('button[data-qc-open]');
      if (!button || busy || destroyed) return;
      const index = Number(button.dataset.qcOpen);
      const item = cache[index];
      if (!item) return;
      const fields = {...(item.fields || {})};
      if (item.kind === 'progress') {
        const select = root.querySelector(`[data-qc-target="${index}"]`);
        const target = select?.value || selections.get(index) || '';
        if (!target) {
          error.textContent = '请先选择所属记录';
          select?.focus();
          return;
        }
        fields.targetKey = target;
      }
      busy = true;
      button.disabled = true;
      try {
        const opened = await opts.openItem?.({kind: item.kind, fields});
        if (destroyed || opened === false) return;
        cache.splice(index, 1);
        selections.clear();
        render();
      } catch (err) {
        if (!destroyed) error.textContent = err?.message || '打开创建表单失败，请重试';
      } finally {
        busy = false;
        if (!destroyed && button.isConnected) button.disabled = false;
      }
    });
    root.addEventListener('change', event => {
      const select = event.target.closest('[data-qc-target]');
      if (!select) return;
      selections.set(Number(select.dataset.qcTarget), select.value);
      error.textContent = '';
    });

    return {
      parse,
      clear() {
        generation++;
        cache = [];
        selections.clear();
        error.textContent = '';
        render();
      },
      hasResults: () => cache.length > 0,
      isBusy: () => parsing,
      destroy() {
        destroyed = true;
        root.remove();
      },
    };
  }

  return {mount};
})();
