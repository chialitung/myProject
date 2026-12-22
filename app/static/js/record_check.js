'use strict';
const BoardRecordCheck = (() => {
  const KIND = {task: '工作项', risk: '风险项', agenda: '事项', progress: '进展', requirement: '需求'};
  const AGENDA_TYPE = {report: '汇报', communicate: '沟通', decide: '决策'};
  const STATUS_LABEL = {todo: '待开始', doing: '进行中', done: '已完成', open: '待处理', resolved: '已解决', ignored: '可忽略', review: '待评估', deferred: '暂缓', scheduled: '已进版', discarded: '已废弃'};
  const REL_RECORD = {related: '其他相关', depends: '前置依赖', next: '下一步', progress: '关联进展'};
  const REL_REQUIREMENT = {contains: '包含子功能', depends: '依赖', evolves: '演进自', replaces: '取代', duplicate: '重复于'};
  const esc = v => String(v == null ? '' : v).replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
  const text = v => String(v == null ? '' : v).trim();

  function relLabel(type, kind) {
    return (kind === 'requirement' ? REL_REQUIREMENT : REL_RECORD)[type] || type;
  }

  function keyLabel(key) {
    const value = String(key || '');
    if (value.startsWith('draft:')) return '草稿进展';
    if (value.includes('/progress:')) return keyLabel(value.split('/progress:')[0]) + ' 进展';
    const at = value.indexOf(':');
    if (at < 0) return value;
    const kind = value.slice(0, at), id = value.slice(at + 1);
    if (kind === 'task') return 'T' + id;
    if (kind === 'risk') return 'R' + id;
    if (kind === 'agenda') return 'A' + id;
    if (kind === 'requirement') return '需求 ' + String(id).slice(0, 8);
    return value;
  }

  function displayValue(field, value, opts) {
    if (value === null || value === undefined || value === '') return '';
    if (opts.adapters?.display) {
      const shown = opts.adapters.display(field, value);
      if (shown !== undefined && shown !== null && shown !== '') return String(shown);
    }
    if (field === 'type') return AGENDA_TYPE[value] || String(value);
    if (field === 'status') return STATUS_LABEL[value] || String(value);
    return String(value);
  }

  function previewMeta(kind, rec, opts) {
    const rows = [];
    const add = (label, field) => {
      const value = displayValue(field, rec[field], opts);
      if (value) rows.push([label, value]);
    };
    if (kind === 'task') { add('经办人', 'owner'); add('计划完成', 'dueDate'); add('计划开始', 'planStart'); }
    if (kind === 'risk') { add('经办人', 'owner'); add('计划完成', 'due'); }
    if (kind === 'agenda') { add('类型', 'type'); add('经办人', 'owner'); add('计划完成', 'dueDate'); }
    if (kind === 'requirement') { add('提出人', 'requester'); add('提出日期', 'proposedAt'); add('所属模块', 'moduleId'); }
    if (kind === 'progress') { add('日期', 'date'); }
    return rows;
  }

  function excerpt(kind, rec) {
    const raw = kind === 'task' ? rec.detail : kind === 'risk' ? [rec.desc, rec.action].filter(Boolean).join('\n') : kind === 'agenda' ? rec.detail : kind === 'requirement' ? rec.description : rec.body;
    const value = text(raw);
    return value.length > 220 ? value.slice(0, 220) + '…' : value;
  }

  function newTitle(kind, rec) {
    if (kind === 'progress') return '新进展';
    const title = text(rec.title) || (kind === 'risk' ? text(rec.desc).split('\n')[0] : '');
    return title || '新' + KIND[kind];
  }

  function relationText(rel, kind) {
    const newLabel = '新建' + KIND[kind];
    const oldLabel = `已有${KIND[rel.kind] || '记录'} ${keyLabel(rel.key)}「${rel.title || ''}」`;
    const label = relLabel(rel.type, kind);
    return rel.direction === 'old_to_new'
      ? `${oldLabel} → ${label} → ${newLabel}`
      : `${newLabel} → ${label} → ${oldLabel}`;
  }

  function aiHtml(result, state) {
    const ai = result.ai || {};
    if (state.aiRunning) return '<div class="rc-ai"><span class="rc-ai-state" role="status">正在用 DeepSeek 检查…</span></div>';
    if (ai.state === 'not_requested') {
      if (!ai.available) return '<div class="rc-ai"><span class="rc-ai-state">未启用 DeepSeek，仅显示本地检查结果。</span></div>';
      const count = Number(ai.candidateCount) || 0;
      return `<div class="rc-ai"><button type="button" class="btn tiny" data-rc-ai>AI 检查</button><span class="rc-ai-disclosure">发送本条记录与 ${count} 条候选记录至 DeepSeek，按量计费。</span></div>`;
    }
    if (ai.state === 'ready') return '<div class="rc-ai"><span class="rc-ai-state">AI 检查完成</span></div>';
    if (ai.state === 'disabled') return `<div class="rc-ai"><span class="rc-ai-state">${esc(ai.message || '未启用 DeepSeek，仅显示本地检查结果。')}</span></div>`;
    return `<div class="rc-ai"><span class="rc-ai-state rc-ai-warn">检查未完成（AI）：${esc(ai.message || '模型检查未完成')}</span></div>`;
  }

  function completenessHtml(result, state, opts) {
    const gaps = result.completeness || [];
    if (!gaps.length) return '<section class="rc-section"><h3>信息完整性</h3><p class="rc-none">未发现缺少的必填或建议字段</p></section>';
    const items = gaps.map(g => {
      const suggestion = g.suggestion;
      let extra = '';
      if (suggestion) {
        const applied = state.applied.has(g.field);
        const shown = displayValue(g.field, suggestion.value, opts);
        extra = `<div class="rc-suggestion"><span>建议：<b>${esc(shown)}</b></span><small>${esc(suggestion.reason || '')} · ${suggestion.source === 'ai' ? 'AI 建议' : '本地建议'}</small>${applied ? '<span class="rc-applied">已采用</span>' : `<button type="button" class="btn tiny" data-rc-apply="${esc(g.field)}">采用</button>`}</div>`;
      }
      return `<li class="rc-gap" data-level="${esc(g.level)}"><span class="rc-badge">${g.level === 'required' ? '必填' : '建议'}</span><b>${esc(g.label)}</b> ${esc(g.message)}${extra}</li>`;
    }).join('');
    return `<section class="rc-section"><h3>信息完整性 <small>${gaps.length} 项</small></h3><ul class="rc-gaps">${items}</ul></section>`;
  }

  function duplicatesHtml(result, state, opts) {
    const dups = result.duplicates || [];
    if (!dups.length) return '<section class="rc-section"><h3>疑似重复</h3><p class="rc-none">未发现疑似重复</p></section>';
    const meta = previewMeta(opts.kind, state.record, opts);
    const ex = excerpt(opts.kind, state.record);
    const newCard = `<div class="rc-card rc-card-new"><h4>新建${esc(KIND[opts.kind] || '记录')}</h4><strong>${esc(newTitle(opts.kind, state.record))}</strong>${meta.length ? `<div class="rc-card-meta">${meta.map(([k, v]) => `<span><b>${esc(k)}</b> ${esc(v)}</span>`).join('')}</div>` : ''}${ex ? `<p class="rc-card-text">${esc(ex)}</p>` : ''}</div>`;
    const cards = dups.map(d => {
      const line = [d.statusLabel, d.owner, d.date, d.module, d.stage].map(text).filter(Boolean).join(' · ');
      const oldCard = `<div class="rc-card rc-card-old"><h4>已有${esc(KIND[d.kind] || '记录')} <small>${esc(keyLabel(d.key))}</small></h4><strong>${esc(d.title || '未命名')}</strong>${line ? `<div class="rc-card-meta">${esc(line)}</div>` : ''}${d.text ? `<p class="rc-card-text">${esc(d.text)}</p>` : ''}</div>`;
      return `<article class="rc-dup" data-verdict="${esc(d.verdict)}"><div class="rc-compare">${newCard}${oldCard}</div><div class="rc-verdict-row"><span class="rc-verdict" data-verdict="${esc(d.verdict)}">${esc(d.verdict)}</span><span class="rc-source">${d.source === 'ai' ? 'AI 判定' : '本地规则'}</span><span class="rc-reason">${esc(d.reason || '')}</span>${d.differences ? `<span class="rc-diff">${esc(d.differences)}</span>` : ''}</div></article>`;
    }).join('');
    return `<section class="rc-section"><h3>疑似重复 <small>${dups.length} 条</small></h3>${cards}</section>`;
  }

  function relationsHtml(result, state, opts) {
    const rels = result.relations || [];
    if (!rels.length) return '<section class="rc-section"><h3>可能关联</h3><p class="rc-none">未发现可能关联的记录</p></section>';
    const items = rels.map(r => {
      const marker = `${r.key}|${r.type}|${r.direction}`;
      const checked = state.selected.has(marker) ? ' checked' : '';
      return `<li class="rc-relation"><label><input type="checkbox" data-rc-rel="${esc(r.key)}" data-type="${esc(r.type)}" data-direction="${esc(r.direction)}"${checked}><span>${esc(relationText(r, opts))}</span></label><small>${esc(r.reason || '')} · ${r.source === 'ai' ? 'AI 建议' : '本地建议'}</small></li>`;
    }).join('');
    return `<section class="rc-section"><h3>可能关联 <small>${rels.length} 条</small></h3><ul class="rc-relations">${items}</ul></section>`;
  }

  function open(opts) {
    return new Promise(resolve => {
      const dialog = document.createElement('dialog');
      dialog.className = 'record-check';
      dialog.setAttribute('aria-label', '保存前检查');
      dialog.innerHTML = `<div class="rc-bar"><strong>保存前检查 · 新${esc(KIND[opts.kind] || '记录')}</strong></div><div class="rc-main"></div><footer class="rc-foot"><div class="rc-error" role="status"></div><button type="button" class="btn ghost" data-rc-cancel>返回修改</button><button type="button" class="btn primary" data-rc-confirm disabled>继续创建</button></footer>`;
      document.body.append(dialog);
      const main = dialog.querySelector('.rc-main');
      const state = {
        record: {...opts.record},
        result: null,
        loading: true,
        error: '',
        message: '',
        aiRunning: false,
        applied: new Set(),
        selected: new Set(),
        done: false,
      };
      function close(answer) {
        if (state.done) return;
        state.done = true;
        dialog.close();
        dialog.remove();
        resolve(answer);
      }
      const request = mode => repository.request('/record-check', {
        body: JSON.stringify({
          kind: opts.kind,
          record: state.record,
          owner: opts.owner || null,
          previous: Array.isArray(opts.previous) ? opts.previous : [],
          linkedKeys: Array.isArray(opts.linkedKeys) ? opts.linkedKeys : [],
          mode,
          consent: mode === 'ai',
        }),
        timeout: mode === 'ai' ? 45000 : 20000,
      });
      function paint() {
        if (state.loading) {
          main.innerHTML = '<p class="rc-loading" role="status">正在检查内容完整性和重复记录…</p>';
        } else if (state.error) {
          main.innerHTML = `<p class="rc-loading" role="alert">${esc(state.error)}</p>`;
        } else if (state.result) {
          let html = aiHtml(state.result, state);
          html += completenessHtml(state.result, state, opts);
          html += duplicatesHtml(state.result, state, opts);
          if (opts.allowRelations !== false) html += relationsHtml(state.result, state, opts);
          main.innerHTML = html;
        }
        const confirm = dialog.querySelector('[data-rc-confirm]');
        confirm.textContent = (state.result?.duplicates || []).length ? '仍然创建' : '继续创建';
        confirm.disabled = state.loading;
        dialog.querySelector('.rc-error').textContent = state.message || '';
      }
      async function runAI() {
        if (state.aiRunning || !state.result || state.done) return;
        state.aiRunning = true;
        state.message = '';
        paint();
        try {
          const result = await request('ai');
          if (state.done) return;
          state.result = result;
        } catch (err) {
          if (state.done) return;
          state.message = (err?.message || 'AI 检查未完成') + '，已显示本地检查结果。';
        } finally {
          if (!state.done) {
            state.aiRunning = false;
            paint();
          }
        }
      }
      dialog.addEventListener('click', async event => {
        const button = event.target.closest('button');
        if (!button) return;
        if (button.matches('[data-rc-cancel]')) {
          close({action: 'cancel', relations: []});
          return;
        }
        if (button.matches('[data-rc-confirm]')) {
          const relations = (state.result?.relations || []).filter(r =>
            state.selected.has(`${r.key}|${r.type}|${r.direction}`));
          close({action: 'confirm', relations});
          return;
        }
        if (button.matches('[data-rc-ai]')) {
          await runAI();
          return;
        }
        if (button.matches('[data-rc-apply]')) {
          const field = button.dataset.rcApply;
          const gap = (state.result?.completeness || []).find(g => g.field === field);
          if (!gap?.suggestion) return;
          try {
            opts.adapters?.apply?.(field, gap.suggestion.value);
          } catch (err) {
            state.message = err?.message || '无法应用该建议';
            paint();
            return;
          }
          state.record[field] = gap.suggestion.value;
          state.applied.add(field);
          state.message = '';
          paint();
        }
      });
      dialog.addEventListener('change', event => {
        const box = event.target.closest('input[data-rc-rel]');
        if (!box) return;
        const marker = `${box.dataset.rcRel}|${box.dataset.type}|${box.dataset.direction}`;
        if (box.checked) state.selected.add(marker);
        else state.selected.delete(marker);
      });
      dialog.addEventListener('cancel', event => {
        event.preventDefault();
        close({action: 'cancel', relations: []});
      });
      paint();
      dialog.showModal();
      dialog.setAttribute('tabindex', '-1');
      dialog.focus();
      request('local').then(result => {
        if (state.done) return;
        state.result = result;
        state.loading = false;
        const clean = !(result.duplicates || []).length && !(result.relations || []).length && !(result.completeness || []).length;
        if (clean && !result.ai?.available) {
          close({action: 'confirm', relations: []});
          return;
        }
        paint();
      }).catch(err => {
        if (state.done) return;
        state.loading = false;
        state.error = (err?.message || '检查服务暂不可用') + '。未完成检查，仍可继续创建。';
        paint();
      });
    });
  }

  function parse(textValue, hint = '', day = '') {
    return repository.request('/record-check/parse', {
      body: JSON.stringify({text: textValue, hint, day: day || '', consent: true}),
      timeout: 45000,
    });
  }

  return {open, parse};
})();
