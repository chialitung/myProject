'use strict';
const byId = id => document.getElementById(id);
const api = '/api/v1/projects/1/reports';
const date = byId('report-date');
const mailDialog = byId('mail');
let csrf, scope, busy = false, epoch = 0, report, mail, capabilities, mailId='', mailEpoch=0;
let mailOpener = null, draftDirty = false, draftBase = {recipient:'', cc:''}, closeSeq = 0;
const theme = () => (globalThis.BoardTheme?.get() ?? document.documentElement.dataset.theme)==='cranberry'?'cranberry':'default';

async function request(url, body, headers={}, raw=false) {
  const opts = {cache:'no-store',mode:'same-origin',credentials:'same-origin',redirect:'error',signal:AbortSignal.timeout(120000)};
  if (body) Object.assign(opts,{method:'POST',body:JSON.stringify(body),
    headers:{'Content-Type':'application/json','X-CSRF-Token':csrf,...headers}});
  const response=await (globalThis.BoardFetch || fetch)(url,opts);
  if(!response.ok) {
    const error=await response.json().catch(()=>({}));
    const detail=error.error?.message || error.detail;
    throw Object.assign(new Error(typeof detail==='string'?detail:'操作未完成，请检查输入或刷新页面。'),{status:response.status});
  }
  return raw?response:response.json();
}
function setBadge(id, text, state='idle') {
  const badge=byId(id);
  badge.textContent=text;
  badge.dataset.state=state;
}
function message(text='',error=false) {
  byId('message').textContent=text;
  byId('message').classList.toggle('error',error);
}
function lock(value) {
  busy=value;
  date.disabled=busy || !csrf;
  byId('generate').disabled=busy || !scope;
  byId('result').inert=byId('recent').inert=busy;
  byId('delivery-body').inert=busy;
  byId('send-weekly').disabled=busy || !mail?.send_proof;
  byId('compose').disabled=busy || !mail;
  byId('weekly-refresh').disabled=busy || !mailId;
  byId('send').disabled=busy || !mail;
  byId('to').disabled=byId('cc').disabled=busy;
  byId('mail-close').disabled=byId('mail-cancel').disabled=busy;
  if(busy) mailDialog.setAttribute('aria-busy','true'); else mailDialog.removeAttribute('aria-busy');
}
function draftStatus(text='',error=false) {
  const status=byId('mail-status');
  status.textContent=text;
  status.dataset.error=String(error);
}
function syncDraftDirty() {
  draftDirty=mailDialog.open && (byId('to').value!==draftBase.recipient || byId('cc').value!==draftBase.cc);
}
function openMail() {
  if (busy || !mail) return;
  mailOpener=document.activeElement instanceof HTMLElement ? document.activeElement : byId('compose');
  draftBase={recipient:mail.defaults.recipient,cc:mail.defaults.cc};
  byId('to').value=draftBase.recipient;
  byId('cc').value=draftBase.cc;
  byId('draft-subject').textContent=mail.subject;
  byId('draft-attachment').textContent=mail.filename;
  byId('to').removeAttribute('aria-invalid');
  byId('cc').removeAttribute('aria-invalid');
  draftDirty=false;
  draftStatus();
  mailDialog.showModal();
  document.documentElement.classList.add('drawer-open');
  byId('to').focus();
}
async function closeMail(force=false) {
  if (!mailDialog.open || (!force && busy)) return;
  syncDraftDirty();
  if (!force && draftDirty && globalThis.BoardOverlay) {
    const seq=++closeSeq;
    const ok=await BoardOverlay.confirm({
      title:'放弃草稿修改？',
      message:'尚未下载的收件人修改将丢失，已保存的默认名单不受影响。',
      confirmText:'放弃修改',
      cancelText:'继续编辑',
      danger:true,
    });
    if (!ok || seq!==closeSeq || !mailDialog.open || busy) return;
  }
  mailDialog.close();
}
function onDraftInput(event) {
  syncDraftDirty();
  event.target.removeAttribute('aria-invalid');
}
mailDialog.addEventListener('cancel',event=>{event.preventDefault();closeMail();});
mailDialog.addEventListener('close',()=>{
  ++closeSeq;
  draftDirty=false;
  document.documentElement.classList.remove('drawer-open');
  const target=mailOpener;
  mailOpener=null;
  requestAnimationFrame(()=>{
    const fallback=byId('compose');
    const focusTarget=target?.isConnected && !target.disabled && !target.closest('[inert]') ? target
      : !fallback.disabled && !fallback.closest('[inert]') ? fallback : null;
    focusTarget?.focus({preventScroll:true});
  });
});
byId('mail-close').onclick=()=>closeMail();
byId('mail-cancel').onclick=()=>closeMail();
byId('to').oninput=byId('cc').oninput=onDraftInput;

async function prepare() {
  if(busy) return;
  const seq=++epoch;
  scope=null;
  byId('scope').open=false;
  byId('notice').textContent='';
  byId('week-range').textContent='';
  byId('payload').textContent='';
  byId('scope').hidden=byId('mark').hidden=byId('result').hidden=true;
  byId('scope-box').dataset.active='false';
  resetDelivery();
  lock(false);
  setBadge('generate-state','待核对范围','idle');
  if(!date.value || !date.validity.valid) {
    setBadge('scope-state','待选择日期','warn');
    return message('请选择有效的汇报日期。',true);
  }
  setBadge('scope-state','正在核对范围','busy');
  message('正在核对汇报范围…');
  try {
    const data=await request(api+'/scope?report_date='+date.value);
    if(seq!==epoch) return;
    scope=data.model ? data : null;
    const week=data.weeks[1];
    byId('week-range').textContent='汇报周 '+week.start+' 至 '+week.end;
    byId('mark').hidden=false;
    byId('mark').textContent='橙线 '+date.value;
    byId('notice').textContent=data.model?'':
      data.count?'请在配置中心配置并启用 DeepSeek 后再生成。':'本期没有可分析的记录，请调整汇报日期。';
    byId('scope').hidden=!data.model;
    byId('scope-box').dataset.active=String(!!data.model);
    if(data.model) {
      byId('scope-label').textContent=`DeepSeek 外发明细 · ${data.count} 条记录 · 可能产生费用`;
      byId('scope-info').textContent=`点击生成即授权将以下记录的标题、正文、关联、周报背景、甘特计划及相关联系人的编号和职责提交给 DeepSeek。生成和复核使用同一份快照，最多调用 ${data.max_analysis_calls} 次。`;
      byId('payload').textContent=JSON.stringify(data.analysis,null,2);
    }
    setBadge('scope-state',data.model?'范围已核对':data.count?'待启用 DeepSeek':'本期无记录',data.model?'ready':'warn');
    setBadge('generate-state',data.model?'可生成':'待核对范围',data.model?'ready':'idle');
    message('');
    lock(false);
  } catch(err) {
    if(seq===epoch) {
      setBadge('scope-state','核对失败','error');
      setBadge('generate-state','待核对范围','idle');
      message(err.message,true);
    }
  }
}
async function history() {
  const data=await request(api);
  capabilities=data.capabilities;
  const list=byId('history');
  list.replaceChildren();
  for(const r of data.reports.filter(r=>['approved','exported'].includes(r.status))) {
    const row=document.createElement('div'), label=document.createElement('span'), link=document.createElement('a');
    row.className='row separator';
    label.className='history-label';
    label.textContent=(r.report_date || r.week_start)+' · '+new Date(r.created_utc).toLocaleString();
    link.href=api+'/'+r.report_id+'/view?version='+r.version;
    link.target='_blank';link.rel='noopener';link.textContent='打开周报 ↗';
    const actions=document.createElement('div'), delivery=document.createElement('button');
    actions.className='row';
    delivery.type='button'; delivery.className='weekly-secondary';
    delivery.textContent='邮件状态';
    delivery.onclick=()=>{if(!busy) showDelivery(r.report_id,true);};
    actions.append(link,delivery);
    row.append(label,actions);
    list.append(row);
  }
  byId('recent').hidden=!list.childElementCount;
}
function fileLink(link,blob,filename) {
  if(link.href.startsWith('blob:')) URL.revokeObjectURL(link.href);
  link.href=URL.createObjectURL(blob);
  link.download=filename;
  link.textContent=filename;
  link.click();
}
byId('make').onsubmit=async event=>{
  event.preventDefault();
  if(busy || !scope || !date.validity.valid) return;
  lock(true);
  byId('result').hidden=true;
  resetDelivery();
  byId('scope').open=false;
  setBadge('generate-state','正在生成与复核','busy');
  message('DeepSeek 正在生成并复核周报，通过后才会下载…');
  try {
    report=await request(api+'/quick',{report_date:date.value,theme:theme(),
      scope_hash:scope.scope_hash,approve_external:!!scope.model},{'Idempotency-Key':crypto.randomUUID()});
    if(report.audit?.provider!=='deepseek' || report.audit?.quality_review!=='passed') throw new Error('周报未通过 DeepSeek 复核。');
    const url=api+'/'+report.report_id;
    byId('view').href=url+'/view?version='+report.version;
    byId('title').textContent=date.value+' 周报';
    byId('summary').textContent=report.narrative.headline;
    byId('origin').textContent='DeepSeek · '+(report.audit.revised?'修订后复核通过':'复核通过')+' · '+report.selected.length+' 项入选。';
    byId('evidence').textContent=JSON.stringify({提示词版本:report.audit.prompt_version,复核版本:report.audit.review_version,调用次数:report.audit.attempts,复核步骤:report.audit.quality_checks,数量上下限:report.audit.quantities,程序实数:report.audit.verified_counts,修订原因:report.audit.errors,提示:report.warnings,引用:report.audit.evidence,
      入选:report.selected,分析范围:report.analysis},null,2);
    let response;
    const download=only=>request(url+'/export'+(only?'?download_only=true':''),{}, {'If-Match':report.etag},true);
    try {response=await download(!capabilities?.project_publish);}
    catch(err) {if(!capabilities?.project_publish) throw err; response=await download(true);}
    const filename=decodeURIComponent(response.headers.get('Content-Disposition').split("UTF-8''")[1]);
    fileLink(byId('download'),await response.blob(),filename);
    byId('result').hidden=false;
    byId('audit').open=false;
    setBadge('generate-state','已生成','done');
    message('周报已生成。若未自动下载，请点击文件名。');
    history().catch(()=>{});
    await showDelivery(report.report_id);
  } catch(err) {
    lock(false);
    await prepare();
    setBadge('generate-state','生成失败','error');
    message(err.message+' 请重试。',true);
  } finally {lock(false);}
};
const deliveryMessages = {
  off:'周报手动投递未开启。可在设置中开启，或下载邮件草稿。',
  smtp_missing:'请先在配置中心设置 SMTP。仍可下载邮件草稿。',
  smtp_changed:'发件账号已更改。请核对后重新开启周报手动投递。',
  recipient_missing:'没有默认收件人。请先在设置中保存名单。',
  recipient_invalid:'默认名单无效或含无权接收完整周报的邮箱。请先在设置中核对。',
  pending:'上次提交尚未确认。若长时间没有结果，请核对收件箱或 SMTP 日志，不要重发。',
  accepted:'邮件服务器已接收该附件。上方是当前默认名单，不代表历史收件人。',
  unknown:'无法确认邮件服务器是否接收。请核对收件箱或 SMTP 日志，不要重发。',
};
const deliveryBadges = {
  off:'手动投递未开启',
  smtp_missing:'未配置 SMTP',
  smtp_changed:'发件账号已变化',
  recipient_missing:'缺少默认收件人',
  recipient_invalid:'名单无权接收',
  pending:'投递待确认 · 勿重发',
  accepted:'服务器已接收',
  unknown:'结果未知 · 勿重发',
};
function setReceiptTone(tone) {
  byId('receipt-box').dataset.tone=tone;
}
function mailStatus(text,error=false) {
  const status=byId('weekly-status');
  status.textContent=text;
  status.dataset.error=String(error);
  if(error) setReceiptTone('danger');
}
function resetDelivery() {
  ++mailEpoch;
  mailId='';
  mail=null;
  if(mailDialog.open) closeMail(true);
  byId('delivery-body').hidden=true;
  byId('delivery-empty').hidden=false;
  byId('delivery-preview').open=false;
  setReceiptTone('info');
  setBadge('delivery-state','待生成周报','idle');
  lock(busy);
}
function renderDelivery() {
  byId('weekly-to').textContent=mail.defaults.recipient || '未设置';
  byId('weekly-cc').textContent=mail.defaults.cc || '无';
  byId('subject').textContent=mail.subject;
  byId('body').textContent=mail.body;
  byId('attachment').textContent=mail.filename;
  const blocked=mail.send_blocked, status=mail.delivery?.status;
  let note, tone='ok', badgeState='ready', badgeText='名单已就绪', error=false;
  if(blocked) {
    note=deliveryMessages[blocked] || '暂不可发送，请核对设置。';
    error=['recipient_invalid','unknown'].includes(blocked);
    if(blocked==='accepted') {tone='ok';badgeState='done';}
    else if(blocked==='unknown' || blocked==='recipient_invalid') {tone='danger';badgeState='error';}
    else {tone='warn';badgeState='warn';}
    badgeText=deliveryBadges[blocked] || '暂不可发送';
  } else if(status==='not_sent') {
    note='上次确认未被邮件服务器接收。请核对设置与名单后再手动发送。';
    error=true; tone='danger'; badgeState='error'; badgeText='上次未接收';
  } else {
    note='名单已就绪。';
  }
  mailStatus(note,error);
  setReceiptTone(tone);
  setBadge('delivery-state',badgeText,badgeState);
  const messageId=byId('weekly-message-id');
  messageId.hidden=!mail.delivery?.message_id;
  messageId.textContent=mail.delivery?.message_id ? '邮件编号：'+mail.delivery.message_id : '';
  const receiptTime=byId('weekly-receipt-time');
  const updated=Date.parse(mail.delivery?.updated_at || '');
  receiptTime.hidden=!mail.delivery?.updated_at || Number.isNaN(updated);
  receiptTime.textContent=!receiptTime.hidden ? '回执更新：'+new Date(updated).toLocaleString() : '';
}
async function showDelivery(id,focus=false) {
  const seq=++mailEpoch;
  mailId=id;
  mail=null;
  if(mailDialog.open) closeMail(true);
  byId('delivery-empty').hidden=true;
  byId('delivery-body').hidden=false;
  byId('delivery-preview').open=false;
  for (const key of ['weekly-to','weekly-cc','subject','attachment','body','weekly-message-id','weekly-receipt-time']) byId(key).textContent='';
  byId('weekly-message-id').hidden=byId('weekly-receipt-time').hidden=true;
  setReceiptTone('info');
  setBadge('delivery-state','正在核对名单','busy');
  lock(busy);
  mailStatus('正在核对投递条件…');
  if (focus) byId('delivery-title').focus();
  try {
    const info=await request(api+'/'+id+'/mail');
    if(seq!==mailEpoch || id!==mailId) return;
    mail=info;
    renderDelivery();
  } catch(err) {
    if(seq===mailEpoch) {
      setBadge('delivery-state','核对失败','error');
      mailStatus(err.message,true);
    }
  } finally {if(seq===mailEpoch) lock(busy);}
}
byId('compose').onclick=openMail;
byId('weekly-refresh').onclick=()=>{if(!busy && mailId) showDelivery(mailId);};
byId('send-weekly').onclick=async()=>{
  if (busy || !mailId || !mail?.send_proof) return;
  const id=mailId, proof=mail.send_proof;
  lock(true);
  if(mailDialog.open) closeMail(true);
  setBadge('delivery-state','正在投递','busy');
  setReceiptTone('info');
  mailStatus('正在向已显示的名单提交周报…');
  try {
    const receipt=await request(api+'/'+id+'/mail/send',{confirm_send:true,proof});
    if(receipt.status!=='accepted') throw new Error('没有收到明确的投递结果，请刷新查看。');
    mail={...mail,send_proof:null,send_blocked:'accepted',delivery:receipt};
    renderDelivery();
  } catch(err) {
    // No retry here, even if the browser lost the response. Rechecking is GET only.
    mail=null;
    setBadge('delivery-state',err.status?'投递未完成':'结果未知 · 勿重发','error');
    mailStatus(err.status ? err.message+' 请刷新投递状态。'
      : '未收到明确的投递结果。请刷新投递状态并核对邮件，不要重复发送。',true);
  } finally {lock(false);}
};
byId('send-form').onsubmit=async event=>{
  event.preventDefault();
  if(busy || !mailId || !mail) return;
  const list=id=>byId(id).value.split(/[,，;；、\r\n]+/).map(v=>v.trim()).filter(Boolean);
  const to=list('to'), cc=list('cc'), all=[...to,...cc];
  const invalidTo=!to.length || to.some(v=>!/^\S+@[^\s@]+\.[^\s@]+$/.test(v));
  const invalidCc=cc.some(v=>!/^\S+@[^\s@]+\.[^\s@]+$/.test(v));
  const issue=invalidTo && !to.length?'请至少填写一位收件人。':
    invalidTo || invalidCc?'请检查邮箱格式。':
    new Set(all.map(v=>v.toLowerCase())).size!==all.length?'收件人和抄送人中有重复邮箱，请删除重复地址。':'';
  if(issue) {
    draftStatus(issue,true);
    if(invalidTo) byId('to').setAttribute('aria-invalid','true'); else byId('to').removeAttribute('aria-invalid');
    if(!invalidTo && invalidCc) byId('cc').setAttribute('aria-invalid','true'); else byId('cc').removeAttribute('aria-invalid');
    (invalidTo ? byId('to') : invalidCc ? byId('cc') : byId('to')).focus();
    return;
  }
  lock(true);
  draftStatus('正在生成邮件草稿…');
  try {
    const result=await request(api+'/'+mailId+'/mail',{
      recipient:to.join(", "),cc:cc.join(", "),confirm_send:false,proof:mail.proof,
    },{},true);
    const link=document.createElement('a');
    fileLink(link,await result.blob(),mail.filename.replace(/\.html$/,'.eml'));
    setTimeout(()=>URL.revokeObjectURL(link.href),30000);
    draftBase={recipient:byId('to').value,cc:byId('cc').value};
    syncDraftDirty();
    draftStatus('已下载邮件草稿，未发送。');
  } catch(err) { draftStatus(err.message,true); }
  finally {lock(false);}
};
date.oninput=prepare;
if(typeof BroadcastChannel==='function') {
  const channel=new BroadcastChannel('tm-board-deepseek');
  channel.onmessage=()=>{if(!busy && csrf) prepare();};
  const deliveryChannel=new BroadcastChannel('tm-board-report-mail');
  deliveryChannel.onmessage=()=>{
    if(busy || !mailId) return;
    if(mailDialog.open) {
      draftStatus('默认名单或投递设置已在其他页面更新，重新打开草稿可载入最新名单。');
      return;
    }
    showDelivery(mailId);
  };
}
(async()=>{
  const board=await request('/api/v1/projects/1/board');
  csrf=board.csrf_token;
  byId('project').textContent=(board.data.project?.name||'项目')+' · 周报';
  date.value=board.business_date;
  await Promise.all([prepare(),history()]);
})().catch(err=>{
  setBadge('scope-state','读取失败','error');
  message(err.message,true);
});
