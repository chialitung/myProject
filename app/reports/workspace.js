'use strict';
const byId = id => document.getElementById(id);
const api = '/api/v1/projects/1/reports';
const labels = {'0':'上周','1':'本周','2':'下周',open:'待解决',resolved:'已解决'};
const stages = {generating:'生成中',draft:'待审核',approved:'已定稿',exported:'已导出'};
const kinds = {stage:'阶段',task:'工作项',risk:'风险',agenda:'事项'};
let csrf, snapshot, report, editing, dirty = false, loading = false, visibleRows = 40;
let boardLabel, capabilities, downloaded;
let receipt='';
function el(tag, txt, cls) {
  const node = document.createElement(tag);
  if (txt !== undefined) node.textContent = txt;
  if (cls) node.className = cls;
  return node;
}
function announce(message, error=false) {
  byId('message').className = error ? 'error' : '';
  byId('message').textContent = message;
}
function warnings(id, messages) {
  const box=byId(id), [first,...rest]=messages.filter(Boolean);
  box.replaceChildren();
  if (first) box.append(el('p',first));
  if (!rest.length) return;
  const more=el('details'), list=el('ul');
  for (const text of rest) list.append(el('li',text));
  more.append(el('summary','另有 '+rest.length+' 条提示，展开核对'),list);
  box.append(more);
}
function sourceKind(data) {
  return data?.source?.kind || 'sqlite';
}
function sourceName(data) {
  const source=data.source;
  return sourceKind(data)==='project_json' ? (source.filename || source.label || '项目进展.json') :
    '看板 SQLite v'+data.project_revision;
}
function provenance(data) {
  const parts=[sourceName(data)];
  if(data.source?.exported_at) parts.push('文件导出时间 '+data.source.exported_at);
  if(data.captured_at_utc) parts.push('快照时间 '+new Date(data.captured_at_utc).toLocaleString());
  if(data.source?.sha256) parts.push('来源 SHA-256：'+data.source.sha256);
  if(data.facts_sha256) parts.push('快照 SHA-256：'+data.facts_sha256);
  return parts.join(' · ');
}
function describeSource() {
  const json=byId('source-kind').value==='project_json';
  byId('source').textContent=json ?
    (capabilities?.archived?'仅查看归档的「项目进展.json」。':'仅读取项目目录中已导出的「项目进展.json」。')+
    '看板后续修改不会写回该文件。如需最新改动，请选服务版看板。' :
    boardLabel+'。仅读取服务版当前数据，不与 JSON 合并。';
}
function filename(week) {
  return '项目周报_'+week+'.html';
}
function shiftDay(iso, days) {
  const date=new Date(iso+'T00:00:00Z');
  date.setUTCDate(date.getUTCDate()+days);
  return date.toISOString().slice(0,10);
}
function weekRange(adjust=false) {
  const field=byId('report-date'),date=field.valueAsDate, marker=byId('marker'), hint=byId('week-range');
  if(!date || !field.validity.valid) {
    marker.min=marker.max='';
    byId('monday').hidden=true;
    hint.dataset.alert='true';
    hint.textContent='请选择有效的汇报日期。';
    return false;
  }
  // Calendar days in the project are not instants in the browser's timezone.
  const start=shiftDay(field.value,-((date.getUTCDay()+6)%7));
  if(adjust && marker.min!==start) marker.value=start;
  marker.min=start;
  marker.max=shiftDay(start,6);
  const valid=marker.validity.valid;
  const manual=marker.value && marker.value!==start;
  byId('monday').hidden=!manual && valid;
  hint.dataset.alert=String(!valid);
  hint.textContent='汇报周：'+start+' 至 '+marker.max+' · '+(valid ?
    (manual ? '自定义橙线 '+marker.value+'，文件名仍用周一' : '周一橙线 '+start)+' · '+filename(start) :
    '标线日期须在本周内，请修改或恢复周一。');
  return valid;
}
function changedSnapshot() {
  return snapshot && (snapshot.report_date!==byId('report-date').value ||
    sourceKind(snapshot)!==byId('source-kind').value ||
    snapshot.marker_date!==(byId('marker').value || snapshot.week_start));
}
function differentSelection() {
  if (!snapshot || !report) return false;
  const sameFacts=report.facts_sha256 && report.facts_sha256===snapshot.facts_sha256;
  return changedSnapshot() || (!sameFacts && report.snapshot_id!==snapshot.snapshot_id) ||
    report.selected.length!==snapshot.selected_refs.length ||
    report.selected.some(item=>!snapshot.selected_refs.includes(item.ref));
}
async function request(url, method='GET', body, extra={}, raw=false) {
  const headers = {...extra};
  const opts = {method, headers, cache:'no-store', credentials:'same-origin'};
  if (method !== 'GET') {
    headers['Content-Type'] = 'application/json';
    headers['X-CSRF-Token'] = csrf;
    opts.body = JSON.stringify(body);
  }
  let response;
  // The server's optional model can spend up to 90s before producing a local fallback.
  const timeout = url === api && method === 'POST' && body?.provider === 'deepseek' ? 110000 : 30000;
  try { response = await fetch(url, {...opts, signal:AbortSignal.timeout(timeout)}); }
  catch { throw new Error(method==='GET' ? '暂时无法读取本机服务，请检查连接后重试。' :
    '未收到服务确认。请先保留当前页面，在新标签页核对最近的周报，避免重复提交。'); }
  if (!response.ok) {
    const result = await response.json().catch(()=>({}));
    if (response.status===412) throw new Error('稿件已在别处更新。请保留本页文案，在新标签页打开最近的周报，核对后再修改。');
    const reason = result.detail || result.error?.message;
    throw new Error(typeof reason === 'string' ? reason : '请求未完成，请核对输入或刷新后重试：' + response.status);
  }
  return raw ? response : response.json();
}
function guarded(fn) {
  return async () => {
    if (loading) return;
    loading = true;
    receipt='';
    announce('');
    controls();
    try { await fn(); }
    catch(err) { announce(err.message,true); }
    finally { loading=false; controls(); }
  };
}
function outputLabel() {
  return capabilities?.custom_output ? '指定目录' : capabilities?.archived ? '.archive/reports/' : '项目目录';
}
function destination() {
  const canPublish=!!capabilities?.project_publish;
  const folder=outputLabel();
  const only=byId('download-only').checked;
  byId('download-mode').hidden=!canPublish;
  byId('download-only').disabled=loading;
  const project=canPublish && !only;
  byId('export').textContent=project?'保存并下载':'下载离线版';
  byId('export').title=project?'将两页 HTML 保存到'+folder+'并下载；同名时保留原文件':'下载两页离线 HTML';
  if(downloaded) {
    byId('artifact').textContent=(downloaded.saved?'已保存到'+folder+'，并已请求下载：':'已请求浏览器下载：')+downloaded.filename;
  } else {
    const file=report.filename || filename(report.week_start);
    byId('artifact').textContent=(report.filename?'上次导出：':'导出文件：')+file+
      (project?' · '+folder+'另存，不覆盖旧文件':' · 浏览器下载');
  }
}
// Do not rebuild the editor, discard text, or re-fetch a snapshot on a palette change.
function currentTheme() {
  return document.documentElement.dataset.theme==='cranberry' ? 'cranberry' : 'default';
}
function previewLink() {
  const link=byId('view');
  link.setAttribute('aria-disabled',String(dirty));
  if (dirty || !report) { link.removeAttribute('href'); return; }
  const query=report.status==='draft' && currentTheme()==='cranberry' ? '?theme=cranberry' : '';
  link.href=api+'/'+report.report_id+'/view'+query+'#check';
}
window.addEventListener('boardthemechange',previewLink);
function controls() {
  const validDates=weekRange();
  byId('preview').disabled = loading || !csrf || !validDates;
  for(const id of ['report-date','marker','monday','keyword','group','picked','clear','more']) byId(id).disabled=loading;
  byId('source-kind').disabled=loading || !csrf;
  previewLink();
  const changed = !!changedSnapshot();
  byId('changed').textContent=changed?'来源或日期有变。下方仍为原快照，重新读取后再选择或生成。':'';
  byId('reload-settings').disabled = loading || changed || !snapshot;
  byId('provider').disabled=byId('allow-external').disabled=loading || changed;
  for (const button of byId('history').querySelectorAll('button')) button.disabled=loading;
  byId('generate').textContent=changed?'请先重新读取快照':
    (snapshot && !snapshot.selected_refs.length?'生成草稿（无工作与风险）':'生成草稿');
  byId('generate').disabled = loading || !validDates || changed || !snapshot || (byId('provider').value === 'deepseek' &&
    (!snapshot.deepseek_enabled || !snapshot.selected_refs.length || !byId('allow-external').checked));
  const finalized = ['approved','exported'].includes(report?.status);
  if (report) {
    destination();
    const workflow=byId('workflow'), different=differentSelection();
    workflow.dataset.alert=String(different || report.stale || dirty);
    const status=dirty?'尚未保存，保存后可预览':receipt || (finalized?'可下载离线版':'请先预览，定稿后可下载');
    const alert=different?'与上方选取不同':report.stale?'来源已变化':'';
    workflow.textContent=[report.week_start,'稿件 v'+report.version,alert,alert && !dirty && !receipt?'':status].filter(Boolean).join(' · ');
  }
  byId('save').disabled = loading || !dirty || !!document.querySelector('.editor [aria-invalid=true]');
  byId('approve').disabled = loading || dirty || finalized;
  byId('approve').hidden = finalized;
  byId('export').hidden = !finalized;
  byId('save').classList.toggle('primary',dirty);
  byId('approve').classList.toggle('primary',!dirty);
  byId('export').classList.toggle('primary',!dirty);
  byId('export').disabled = loading || dirty || !finalized;
  for (const field of document.querySelectorAll('.editor input,.editor textarea,#candidates button.toggle')) field.disabled=loading;
  for (const field of document.querySelectorAll('#candidates input,.swap button')) field.disabled=loading || changed;
}
function inputChanged() {
  byId('candidates').querySelector('.swap')?.remove();
  byId('allow-external').checked=false; showOutbound(); controls();
}
byId('report-date').oninput=()=>{weekRange(true);inputChanged();};
byId('marker').oninput=inputChanged;
byId('source-kind').onchange=()=>{describeSource();inputChanged();};
byId('monday').onclick=()=>{
  const marker=byId('marker');
  marker.value=marker.min;
  inputChanged();
  marker.focus();
};
byId('download-only').onchange=()=>{downloaded=null;destination();};
function warnDirty() {
  return !dirty || confirm('当前修改尚未保存。要放弃修改并继续吗？');
}
function providerChanged() {
  const external = byId('provider').value === 'deepseek';
  byId('consent').hidden = !external;
  byId('allow-external').checked = false;
  if (external) byId('outbound').open = true;
  showOutbound();
  controls();
}
function comparison(id, rows, privacy) {
  const area=byId(id);
  area.replaceChildren();
  if (!rows.length) { area.append(el('p','未选取记录，无项目字段可外发。','muted')); return; }
  const table=el('table',undefined,'audit-table');
  const titles=table.createTHead().insertRow();
  for(const text of ['引用','类型','日期依据','外发状态']) {
    const th=el('th',text); th.scope='col'; titles.append(th);
  }
  const body=table.createTBody();
  for(const c of rows) {
    const tr=body.insertRow();
    for(const value of [c.ref,kinds[c.kind],dateLabel(c)||'未提供日期',privacy]) tr.insertCell().textContent=value;
  }
  area.append(table);
}
function showOutbound() {
  if (!snapshot) return;
  const mode=byId('provider').value!=='deepseek'?'不外发':
    byId('allow-external').checked?'仅拟发脱敏字段':'待确认';
  comparison('send-table',snapshot.redacted,mode);
}
function payload() {
  byId('allow-external').checked = false;
  byId('model-state').textContent=snapshot.deepseek_enabled ? 'DeepSeek 已启用 · '+snapshot.model : 'DeepSeek 未启用';
  byId('model-settings').textContent=snapshot.deepseek_enabled ? '更改设置 ↗' : '前往配置 ↗';
  byId('payload').textContent = JSON.stringify(snapshot.redacted,null,2);
  byId('outbound-description').textContent = snapshot.deepseek_enabled ?
    '选择 DeepSeek 后只会发送下列匿名引用、类型、状态、周别、日期、预计及逾期标记。不发送标题、描述、联系人或原始数据。模型：' + snapshot.model :
    '本地模板不联网。DeepSeek 未启用；下方仅供核对可外发字段。';
  byId('provider').options[1].disabled = !snapshot.deepseek_enabled;
  byId('provider').options[1].textContent = snapshot.deepseek_enabled ? 'DeepSeek · 脱敏提炼' : 'DeepSeek · 需启用';
  if (!snapshot.deepseek_enabled) {
    byId('provider').value='local';
    byId('consent').hidden=true;
  }
  showOutbound();
  controls();
}
function renderOptions() {
  expandedRefs.clear();
  byId('snapshot-info').textContent=sourceName(snapshot)+' · '+snapshot.timezone;
  byId('snapshot-source').textContent=snapshot.project+' · '+provenance(snapshot);
  byId('window').textContent=snapshot.weeks.map(w=>w.label+' '+w.start+' 至 '+w.end).join('　|　');
  warnings('warnings',snapshot.warnings);
  clearFilters();
  payload(); providerChanged();
  byId('pick').hidden=false;
}
function clearFilters() {
  byId('keyword').value=byId('group').value='';
  byId('picked').checked=false;
  filterOptions();
}
byId('clear').onclick=()=>{ clearFilters(); byId('keyword').focus(); };
function dateLabel(c) {
  const basis=c.kind==='risk' ? (c.status==='resolved'?'解决':'目标') :
    c.status==='done'?'实际完成':c.estimated?'估算':c.overdue?'原定':'计划';
  return basis+' '+(c.date || '—');
}
function statusLabel(c) {
  return [c.overdue?'已逾期':'',c.label,c.status_label!==c.label?c.status_label:''].filter(Boolean).join(' · ');
}
const expandedRefs = new Set();
async function refreshSelection(refs) {
  const next=await request(api+'/preview','POST',{snapshot_id:snapshot.snapshot_id,selected_refs:refs,selection_only:true});
  snapshot={...snapshot,...next}; payload();
}
// Read only the settings and redacted preview. Never reset the candidate list,
// take a new project snapshot, or replace work in the editor.
const reloadSettings=guarded(async()=>{
  byId('allow-external').checked=false;
  showOutbound();
  await refreshSelection(snapshot.selected_refs);
  announce(snapshot.deepseek_enabled ? '已读取 DeepSeek 设置。使用前请重新核对脱敏字段。' :
    'DeepSeek 未启用，当前使用本地模板。');
});
byId('reload-settings').onclick=reloadSettings;
if (typeof BroadcastChannel === 'function') {
  const channel=new BroadcastChannel('tm-board-deepseek');
  channel.onmessage=({data})=>{
    if(data!=='changed' || !snapshot) return;
    if(!loading && !changedSnapshot()) return reloadSettings();
    byId('allow-external').checked=false;
    byId('model-state').textContent='DeepSeek 设置已变化，请重新读取设置。';
    showOutbound();
    controls();
  };
}
async function updateSelection(refs, ref) {
  await refreshSelection(refs); filterOptions(false);
  requestAnimationFrame(()=>{
    if(!loading) (byId('candidates').querySelector('input[value="'+ref+'"]') || byId('picked')).focus({preventScroll:true});
  });
}
function chooseReplacement(row, box, candidate, chosen) {
  const swap=el('div',undefined,'swap'), cancel=el('button','取消替换');
  const prompt=labels[candidate.group]+'已选满。将 '+candidate.ref+' 换入，请选一条移出：';
  swap.setAttribute('role','group'); swap.setAttribute('aria-label',prompt);
  swap.append(el('strong',prompt));
  const close=()=>{swap.remove(); announce(''); box.focus({preventScroll:true});};
  cancel.onclick=close;
  swap.onkeydown=e=>{if(e.key==='Escape'){e.preventDefault();close();}};
  announce(labels[candidate.group]+'已选满，原选择保持不变。');
  for (const old of snapshot.candidates.filter(v=>v.group===candidate.group && chosen.has(v.ref))) {
    const replace=el('button','替换 '+old.ref+' · '+old.title);
    replace.onclick=guarded(async()=>{
      const refs=[...chosen].map(v=>v===old.ref?candidate.ref:v);
      await updateSelection(refs,candidate.ref);
      announce('已用 '+candidate.ref+' 替换 '+old.ref+'，未改动已生成稿件。');
    });
    swap.append(replace);
  }
  swap.append(cancel); row.append(swap);
  requestAnimationFrame(()=>{if (swap.isConnected){cancel.focus({preventScroll:true});swap.scrollIntoView({block:'nearest'});}});
}
function filterOptions(reset=true) {
  const list = byId('candidates');
  if (list.querySelector('.swap')) announce('');
  if (reset) { visibleRows=40; list.scrollTop=0; }
  const text=byId('keyword').value.trim().toLowerCase(), group=byId('group').value;
  byId('clear').hidden = !text && !group && !byId('picked').checked;
  const chosen = new Set(snapshot.selected_refs);
  const counts = {0:0,1:0,2:0,open:0,resolved:0};
  const filtered = snapshot.candidates.filter(c=>{
    if(chosen.has(c.ref)) counts[c.group]++;
    return (!byId('picked').checked || chosen.has(c.ref)) && (!group || group===String(c.group)) &&
      (!text || [c.title,c.source,c.detail,c.ref,c.action,c.owner].some(v=>v?.toLowerCase().includes(text)));
  });
  byId('summary').textContent='匹配 '+filtered.length+' 条，共选 '+chosen.size+' 条　'+
    Object.keys(counts).map(k=>{
      const limit=Number.isInteger(+k)?3:1;
      return labels[k]+' '+counts[k]+'/'+limit+(counts[k]===limit?' 已满':'');
    }).join(' · ');
  const rows = document.createDocumentFragment();
  if (!filtered.length) rows.append(el('p',snapshot.candidates.length?'没有匹配记录，请调整筛选。':'此时段暂无候选，可以生成空白工作与风险页。','muted'));
  for(const c of filtered.slice(0,visibleRows)){
    const row=el('div',undefined,'candidate'), label=el('label');
    const box=el('input'); box.type='checkbox'; box.value=c.ref; box.checked=chosen.has(c.ref);
    box.disabled=!!changedSnapshot();
    box.onchange=guarded(async()=>{
      list.querySelector('.swap')?.remove();
      if(box.checked && counts[c.group]>=(c.kind==='risk'?1:3)) {
        box.checked=false;
        chooseReplacement(row,box,c,chosen);
        return;
      }
      const refs=box.checked?[...chosen,c.ref]:[...chosen].filter(r=>r!==c.ref);
      try { await updateSelection(refs,c.ref); }
      catch(err){ box.checked=chosen.has(c.ref); throw err; }
    });
    const desc=el('span'), meta=el('small',undefined,'meta');
    desc.id='candidate-'+c.ref;
    const detail=[c.source===c.title?'':c.source,c.kind==='risk'?'负责人 '+(c.owner||'待确认'):'',c.detail,c.action].filter(Boolean).join(' · ');
    const values=[labels[c.group]+' '+c.ref,statusLabel(c),dateLabel(c)];
    for (const text of values.filter(Boolean)) meta.append(el('span',text));
    desc.append(el('strong',c.title),meta);
    if(detail) desc.append(el('small',detail,'abstract'));
    label.append(box,desc);
    row.append(label);
    if(detail || c.title.length>12) {
      const toggle=el('button',undefined,'toggle');
      const paint=()=>{
        const open=expandedRefs.has(c.ref);
        row.classList.toggle('expanded',open);
        toggle.setAttribute('aria-expanded',String(open));
        toggle.textContent=open?'收起':'展开';
        toggle.setAttribute('aria-label',toggle.textContent+' '+c.ref+' 全文');
      };
      toggle.setAttribute('aria-controls',desc.id);
      toggle.onclick=()=>{if(expandedRefs.has(c.ref)) expandedRefs.delete(c.ref); else expandedRefs.add(c.ref); paint();};
      paint();row.append(toggle);
    }
    rows.append(row);
  }
  list.replaceChildren(rows);
  byId('more').hidden=filtered.length<=visibleRows;
  byId('more').textContent='再显示 '+Math.min(40,Math.max(0,filtered.length-visibleRows))+' 条';
}
for(const id of ['keyword','group','picked']) byId(id).oninput=()=>filterOptions();
byId('more').onclick=()=>{visibleRows+=40;filterOptions(false);};
byId('preview').onclick = guarded(async()=>{
  if (!warnDirty()) return;
  const input={report_date:byId('report-date').value,marker_date:byId('marker').value || null};
  if(capabilities) input.source=byId('source-kind').value;
  snapshot=await request(api+'/preview','POST',input);
  dirty=false; report=null;
  byId('provider').value='local';
  byId('draft').hidden=true;
  renderOptions();
  byId('pick').focus({preventScroll:true});
  byId('pick').scrollIntoView({block:'start'});
});
byId('provider').onchange = providerChanged;
byId('allow-external').onchange = ()=>{showOutbound();controls();};
byId('generate').onclick = guarded(async()=>{
  if (!warnDirty()) return;
  const provider = byId('provider').value;
  const body = {snapshot_id:snapshot.snapshot_id, selected_refs:snapshot.selected_refs, provider,
    payload_hash:snapshot.payload_hash, approve_external: provider==='deepseek' && byId('allow-external').checked};
  if (provider==='deepseek' && !confirm('确认仅将已核对的匿名结构化字段发送给 DeepSeek（'+snapshot.model+'）？此次请求可能产生费用。')) return;
  byId('allow-external').checked=false; showOutbound();
  announce(provider==='deepseek'?'正在生成周报，请勿重复提交。':'正在读取本地草稿…');
  const current = await request(api,'POST',body,{'Idempotency-Key':crypto.randomUUID()});
  if (current.status === 'generating') announce('正在生成，网络异常时将回退到本地模板。');
  await openReport(current.report_id);
});
function bindEditor(field, target, key, info) {
  field.value=target[key];
  function validate() {
    const missing=field.required && !field.value.trim();
    field.setAttribute('aria-invalid',String(missing));
    info.textContent=missing?'必填，请补充内容':field.value.length+' / '+field.maxLength;
    info.classList.toggle('limit',missing || field.value.length>=field.maxLength);
  }
  validate();
  field.oninput=()=>{
    const invalid=field.getAttribute('aria-invalid');
    target[key]=field.value;
    validate();
    const changed=JSON.stringify(editing)!==JSON.stringify(report.narrative);
    if (dirty!==changed || invalid!==field.getAttribute('aria-invalid')) {
      dirty=changed;
      receipt='';
      controls();
    }
  };
}
// A saved report may be older than the current selection or even use a
// different source. Never rebuild schedule evidence from the live board.
byId('schedule').ontoggle=async()=>{
  const section=byId('schedule'), area=byId('schedule-data');
  const sid=report?.snapshot_id;
  if(!section.open || !sid || area.dataset.snapshot===sid) return;
  area.dataset.snapshot=sid;
  area.textContent='正在核对原快照…';
  try {
    const facts=snapshot?.snapshot_id===sid ? snapshot : await request(api+'/preview','POST',{snapshot_id:sid});
    if(report?.snapshot_id!==sid) return;
    const list=el('dl');
    for(const module of facts.modules) {
      list.append(el('dt',module.name));
      for(const bar of module.bars) {
        const flags=[bar.estimated?'估算':'计划',bar.done?'已完成':''].filter(Boolean);
        list.append(el('dd',[bar.abbr,flags.join(' · '),bar.start+' 至 '+bar.end,bar.duration+' 天'].join(' · ')));
      }
      if(module.missing.length || !module.bars.length) list.append(el('dd',(module.missing.join('、')+' 待补排期').trim()));
    }
    area.replaceChildren(el('p',facts.modules.length+' 个模块 · 日期按计划排期，天数含首尾两天。'),list);
  } catch(err) {
    if(report?.snapshot_id!==sid) return;
    delete area.dataset.snapshot;
    area.textContent=err.message+' 收起再展开可重试。';
  }
};
function originalRecord(c) {
  const detail=el('details');
  detail.append(el('summary','核对原记录 '+c.ref));
  detail.append(el('p',[kinds[c.kind]+' #'+c.id,c.source===c.title?'':c.source,c.title].filter(Boolean).join(' · ')));
  if(c.detail) detail.append(el('p',c.detail));
  if(c.action) detail.append(el('p',(c.status==='resolved'?'处理结果：':'处理措施：')+c.action));
  if(c.agenda_ids?.length) detail.append(el('p','关联事项：#'+c.agenda_ids.join('、#')));
  if(c.same_issue_ref) detail.append(el('p','同一问题：'+c.same_issue_ref));
  return detail;
}
function editRow(item,c) {
  const risk=c.kind==='risk';
  const row=el('div',undefined,'edit-row'), meta=el('div',undefined,'edit-meta');
  row.dataset.ref=item.ref;
  if(risk) row.append(el('strong',c.title));
  const state=risk?'负责人 '+(c.owner||'待确认'):statusLabel(c);
  meta.append(el('small',state,c.overdue?'late':''),el('small',(risk && c.overdue?'已逾期 · ':'')+dateLabel(c)));
  row.append(meta);
  if(c.review) row.append(el('small',c.review,'review'));
  const fields=risk ? [['summary','风险描述'],['action',c.status==='resolved'?'处理结果':'处理措施或下一步']] :
    [['title','工作名称'],['detail',c.status==='done'?'实际交付':'进展或计划']];
  for(const [key,label] of fields) {
    const field=el('label'), caption=el('span',label), area=el('textarea'), info=el('span','','field-info');
    area.setAttribute('aria-label',labels[c.group]+' '+item.ref+' '+label);
    area.rows=key==='title'?1:2;
    area.maxLength=key==='title'?60:90;
    area.required=key==='title';
    bindEditor(area,item,key,info);
    caption.append(info);field.append(caption,area);row.append(field);
  }
  row.append(originalRecord(c));
  return row;
}
function paintLines() {
  const weeks=el('div',undefined,'weeks'), risks=el('div',undefined,'risks');
  const records=new Map(report.selected.map(c=>[c.ref,c]));
  for(const key of [0,1,2,'resolved','open']) {
    const risk=typeof key==='string';
    const group=el('article'), heading=el('h4',labels[key]+(risk?'风险':''));
    group.dataset.group=key;
    if(!risk) {
      const start=report.weeks?.[key].start || shiftDay(report.week_start,(key-1)*7);
      const end=report.weeks?.[key].end || shiftDay(start,6);
      heading.append(el('small',start+' 至 '+end));
    }
    group.append(heading);
    const items=(risk?editing.risks:editing.items).filter(item=>records.get(item.ref).group===key);
    for(const item of items) group.append(editRow(item,records.get(item.ref)));
    if(!items.length) group.append(el('p',risk?'未选入风险。':'未选入工作。','muted'));
    (risk?risks:weeks).append(group);
  }
  byId('lines').replaceChildren(weeks,risks);
}
function paintDraft() {
  byId('draft').hidden = false;
  byId('state').textContent = 'v'+report.version+' · '+stages[report.status];
  const marker=report.marker_date || report.week_start;
  byId('origin').textContent=[report.week_start+' 至 '+shiftDay(report.week_start,6),report.timezone,
    marker===report.week_start?'周一橙线':'自定义橙线 '+marker,sourceName(report),
    report.audit.provider==='deepseek'?'DeepSeek 提炼 · 需核准内容':'本地模板'].filter(Boolean).join(' · ');
  byId('provenance').textContent=provenance(report);
  const priority=[report.stale?'数据来源已有变化，当前显示早前的快照。':null,report.audit.fallback_reason].filter(Boolean);
  const messages=[priority.join(' '),...report.warnings];
  if (JSON.stringify(report.narrative).includes('…')) messages.push('部分原文较长，草稿已标注省略号。请对照快照依据改写精简。');
  warnings('notice',messages);
  const audit=report.audit, refs=audit.evidence || {};
  // A local fallback may follow an attempted remote call; never infer non-disclosure from its label.
  const transmission=audit.provider==='deepseek'?'已发脱敏字段':audit.attempts>0?'尝试过请求':
    audit.attempts===0?'未外发':'无法核实';
  comparison('audit-table',report.selected,transmission);
  byId('reference-use').textContent=[['一句话总结',refs.headline],['甘特图点评',refs.gantt_comment]]
    .filter(([,items])=>items?.length).map(([name,items])=>name+'：'+items.join('、')).join('；') ||
    (audit.attempts>0?'曾尝试请求，无法据此确认外部收到哪些字段。':'没有模型引用。');
  byId('evidence').textContent = JSON.stringify({数据来源:report.source,原稿引用:refs,记录:report.selected},null,2);
  editing=structuredClone(report.narrative);
  bindEditor(byId('headline'),editing,'headline',byId('headline-info'));
  bindEditor(byId('comment'),editing,'gantt_comment',byId('comment-info'));
  paintLines();
  const base=api+'/'+report.report_id+'/view';
  byId('versions').replaceChildren();
  for (const ver of report.versions.filter(v=>v.approved_at)) {
    const a=el('a','查看定稿 v'+ver.version);
    a.href=base+'?version='+ver.version;a.target='_blank';a.rel='noopener';
    byId('versions').append(a);
  }
  dirty=false;controls();
}
async function openReport(id, scroll=true) {
  for(let i=0;i<95;i++) {
    const current = await request(api+'/'+id);
    if(current.recoverable) {
      await request(api+'/'+id+'/recover','POST',{});
      continue;
    }
    if (current.status!=='generating') {
      if(current.snapshot_id!==report?.snapshot_id) {
        byId('schedule').open=false;
        byId('schedule-data').replaceChildren();
        delete byId('schedule-data').dataset.snapshot;
        byId('audit').open=false;
      }
      downloaded=null;
      report=current; paintDraft(); announce('');
      if (scroll) {
        byId('draft').focus({preventScroll:true});
        byId('draft').scrollIntoView({block:'start'});
      }
      await history();
      return;
    }
    if(i===0) await history();
    await new Promise(resolve=>setTimeout(resolve,1100));
  }
  throw new Error('生成尚未结束，请稍后从最近的周报查看。');
}
byId('save').onclick=guarded(async()=>{
  await request(api+'/'+report.report_id,'PATCH',editing,{'If-Match':report.etag});
  await openReport(report.report_id,false);
  receipt='已保存，定稿前请预览';
});
byId('approve').onclick=guarded(async()=>{
  const theme=currentTheme();
  const marker=report.marker_date || report.week_start;
  const context='汇报周 '+report.week_start+' 至 '+shiftDay(report.week_start,6)+'，稿件 v'+report.version+
    '，共 '+report.selected.length+' 条。\n来源：'+sourceName(report)+'。'+
    (marker!==report.week_start?'采用自定义橙线 '+marker+'。':'')+'\n'+
    '将固定'+(theme==='cranberry'?'莓红（#D31145）':'青绿')+'配色，后续切换主题不会更改这份定稿。\n';
  if(!confirm(context+(report.stale?'来源已变化或不可读，本次沿用旧快照。\n':'')+
    (differentSelection()?'此稿与上方选取不同，定稿不包含新选取。\n':'')+'已核对内容，确认定稿？')) return;
  try {
    await request(api+'/'+report.report_id+'/approve','POST',{confirm:true,allow_stale:!!report.stale,theme},{'If-Match':report.etag});
  } catch (err) {
    if(/看板已更新|JSON已更新/.test(err.message)) { report.stale=true; warnings('notice',[err.message,report.audit.fallback_reason,...report.warnings]); }
    throw err;
  }
  await openReport(report.report_id,false);
  receipt='已定稿，可下载离线版';
});
byId('export').onclick=guarded(async()=>{
  const only=!capabilities?.project_publish || byId('download-only').checked;
  const url=api+'/'+report.report_id+'/export'+(only?'?download_only=true':'');
  const response=await request(url,'POST',{}, {'If-Match':report.etag},true);
  const encoded=response.headers.get('Content-Disposition')?.split("UTF-8''")[1];
  const saved=response.headers.get('X-Report-Saved-To-Directory')==='1' ||
    response.headers.get('X-Report-Saved-To-Project')==='1';
  const a=el('a');a.download=encoded?decodeURIComponent(encoded):filename(report.week_start);
  a.href=URL.createObjectURL(await response.blob());a.click();setTimeout(()=>URL.revokeObjectURL(a.href),30000);
  await openReport(report.report_id,false);
  downloaded={saved,filename:a.download};
  receipt=saved?'已保存到'+outputLabel()+'并请求下载':'已请求下载，未发送邮件';
});
async function history(){
  const recent=await request(api);
  const select=byId('source-kind');
  const available=!!recent.capabilities?.project_json;
  select.options[0].disabled=!available;
  const archived=!!recent.capabilities?.archived;
  select.options[0].textContent='项目进展.json · '+(!available?'当前不可用':archived?'原版归档':'项目目录');
  if(capabilities===undefined) {
    const pref = globalThis.BoardPreferences?.get().reportSource || 'auto';
    const preferJSON = pref==='project_json' || (pref==='auto' && !archived);
    select.value=available && preferJSON ? 'project_json' : 'sqlite';
  }
  capabilities=recent.capabilities || null;
  describeSource();
  const list=byId('history'); list.replaceChildren();
  byId('recent-count').textContent='（'+recent.reports.length+'）';
  if (!recent.reports.length) list.append(el('p','暂无历史稿件。','muted'));
  for (const r of recent.reports) {
    const line=el('div',undefined,'history-entry');
    const button=el('button','打开');
    button.onclick=guarded(async()=>{if(warnDirty()) await openReport(r.report_id);});
    button.setAttribute('aria-label','打开 '+r.week_start+' 周报 v'+r.version+' '+stages[r.status]);
    line.append(el('span',r.week_start+'　'+stages[r.status]+' v'+r.version+' · '+sourceName(r)+
      ' · '+new Date(r.created_utc).toLocaleString()),button);list.append(line);
  }
}
window.addEventListener('beforeunload',e=>{if(dirty){e.preventDefault();e.returnValue='';}});
guarded(async()=>{
  const board=await request('/api/v1/projects/1/board');
  csrf=board.csrf_token;
  if(!byId('report-date').value) byId('report-date').value=board.business_date;
  weekRange(true);
  boardLabel=(board.data.project?.name||'项目')+' · 打开时版本 v'+board.revision;
  byId('timezone').textContent='项目当地日期 '+board.business_date+' · '+board.timezone;
  describeSource();
  await history();
})();
