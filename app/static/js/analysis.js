'use strict';
const BoardAnalysis = (() => {
  const escape = value => String(value ?? '').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;');
  // Only render bold text. Keep model HTML escaped and all offsets in the original Markdown.
  function styled(value,tag='',start=0,end=0){
    const text=String(value??'');
    function segment(from,to){
      const a=Math.max(from,start),b=Math.min(to,end);
      if(!tag||a>=b)return escape(text.slice(from,to));
      return escape(text.slice(from,a))+'<'+tag+'>'+escape(text.slice(a,b))+'</'+tag+'>'+escape(text.slice(b,to));
    }
    let html='',at=0;
    for(const match of text.matchAll(/\*\*([^*\r\n]+)\*\*/g)){
      const next=match.index+match[0].length;
      html+=segment(at,match.index)+'<strong>'+segment(match.index+2,next-2)+'</strong>';
      at=next;
    }
    return html+segment(at,text.length);
  }
  const styledDetails=(label,text)=>`<details><summary>${escape(label)}</summary><pre>${styled(text)}</pre></details>`;
  const api = (path,body={}) => repository.request('/analysis/'+path,{body:JSON.stringify(body)});
  const btn = (action,label,primary=false) => `<button type="button" class="btn ${primary?'primary':''}" data-do="${action}">${escape(label)}</button>`;
  const options = (values,value) => Object.entries(values).map(([k,label])=>`<option value="${escape(k)}" ${String(value)===k?'selected':''}>${escape(label)}</option>`).join('');
  const details = (label,text) => `<details><summary>${escape(label)}</summary><pre>${escape(text)}</pre></details>`;
  const kinds = {task:'工作项',risk:'风险',communicate:'待沟通',decide:'待决策',report:'待汇报',requirement:'需求'};
  const actions = {create:'新建',append:'追加进展',update:'修改字段',fusion:'需求进展 · 单独保存',note:'待核实'};
  const titles = {material:'AI资料录入',progress:'提取进展建议',review:'AI 优化与审查',fusion:'核对需求变更'};
  const receipt = r => {
    const link=r.target.startsWith('requirement:') ? '/requirements?item='+encodeURIComponent(r.target.slice(12)) : '/?record='+encodeURIComponent(r.target)+'&progress='+encodeURIComponent(r.progress);
    return `<p>已保存 · v${r.revision} · <a target="_blank" rel="noopener" href="${link}">${escape(r.target)} ↗</a> ${escape(r.source)} ${escape(r.day)} ${escape(r.field)} ${escape(r.before)} ${r.field?'→':''} ${escape(r.after)}</p>`+
      details('查看依据',r.evidence.map(e=>e.segment+' · '+e.quote).join('\n'));
  };
  const verdicts={'已存在':'已存在','已有新进展':'已存在，有新进展','疑似重复':'疑似重复','相关但独立':'相关但独立','未发现重复':'未发现重复','存在冲突':'存在冲突','检查未完成':'检查未完成'};
  const indexText=index=>{
    if(!index)return '索引状态未知';
    const state={complete:'完整',missing:'尚未建立',partial:'有待更新',disabled:'已停用',unavailable:'不可用',building:'构建中',paused:'已暂停'}[index.state]||index.state;
    const extra=index.pending||index.failed?` · 待更新 ${index.pending||0} · 失败 ${index.failed||0}`:'';
    return `索引 ${state} · ${index.objects||0} 对象 / ${index.fragments||0} 片段${extra}`;
  };
  const contextText=info=>{
    const env=info.environment==='test'?'测试环境':info.environment==='production'?'生产环境':info.environment||'当前环境';
    const model=info.enabled?`模型 ${info.model}`:'模型未启用（可手工编辑）';
    return `${env} · 深度核查 · ${indexText(info.index)} · ${model}`;
  };
  function open(input={mode:'material'},apply,{directFusion=false}={}) {
    const {mode}=input;
    const dialog=document.createElement('dialog');
    dialog.className='ai-review';
    dialog.setAttribute('aria-label',titles[mode]);
    dialog.innerHTML=`<div class="ai-bar"><strong>${titles[mode]}</strong>${btn('close','关闭')}</div><div class="ai-main"></div><div class="ai-bar ai-foot"><div class="ai-error" role="status"></div><div class="ai-buttons ai-actions"></div></div>`;
    document.body.append(dialog);
    const wide=matchMedia('(min-width:761px)');
    const resizeSource=()=>{const source=q('.ai-source');if(source)source.open=wide.matches;};
    wide.addEventListener('change',resizeSource);
    dialog.addEventListener('close',()=>wide.removeEventListener('change',resizeSource),{once:true});
    const q=s=>dialog.querySelector(s),main=q('.ai-main'),buttons=q('.ai-buttons'),message=q('.ai-error');
    const handlers={};
    let batch,dirty=false,busy=false,rows={},lastSave,retained=false,contextInfo=null,lastLimits=null;
    let quickComp=null,quickStaleNote='',closed=false;
    const {quickCreate:quickAdapter={},...cleanInput}=input;
    input=cleanInput;
    let entryMode='auto',entryHint='',currentRoute='deep';
    const QUICK_LIMIT=4000;
    const KIND_HINTS={'':'自动识别',task:'工作项',risk:'风险项',agenda:'事项',progress:'进展',requirement:'需求'};
    const loadContext=async()=>{
      try{
        contextInfo=await api('context');
        const node=q('.ai-context');
        if(node&&(!q('[name=processMode]')||currentRoute!=='quick'))node.textContent=contextText(contextInfo);
      }catch(_e){}
    };
    const budgetDefaults=()=>(contextInfo&&contextInfo.budgetDefaults)||{budget:100,tokenBudget:200000,summaryReserve:2000,outputLimit:8192};
    const budgetFields=initial=>{
      const defaults=budgetDefaults();
      const current=batch?.budget||{};
      return `<div class="ai-actions ai-budget-row">
        <label class="ai-budget">累计调用上限<input name="budget" type="number" min="1" max="1000" value="${Math.min(initial?.budget??current.callsLimit??defaults.budget,1000)}"></label>
        <label class="ai-budget">整批 Token 预算<input name="tokenBudget" type="number" min="1" value="${initial?.tokenBudget??current.tokenBudget??defaults.tokenBudget}"></label>
        <label class="ai-budget">单次输出上限<input name="outputLimit" type="number" min="1" max="8192" value="${initial?.outputLimit??current.outputLimit??defaults.outputLimit}"></label>
        <label class="ai-budget">汇总预留<input name="summaryReserve" type="number" min="0" value="${initial?.summaryReserve??current.summaryReserve??defaults.summaryReserve}"></label></div>`;
    };
    const budgetFrom=()=>{
      const defaults=budgetDefaults(), current=batch?.budget||{};
      const fallback={
        budget:lastLimits?.budget??current.callsLimit??defaults.budget,
        tokenBudget:lastLimits?.tokenBudget??current.tokenBudget??defaults.tokenBudget,
        outputLimit:lastLimits?.outputLimit??current.outputLimit??defaults.outputLimit,
        summaryReserve:lastLimits?.summaryReserve??current.summaryReserve??defaults.summaryReserve
      };
      const read=name=>q('[name='+name+']')?+q('[name='+name+']').value:fallback[name];
      const limits={budget:read('budget'),tokenBudget:read('tokenBudget'),outputLimit:read('outputLimit'),summaryReserve:read('summaryReserve')};
      if(!Number.isFinite(limits.budget)||limits.budget<=(batch?.calls||0)||limits.budget>1000)throw Error('调用上限须大于已用次数且不超过 1000');
      if(!Number.isFinite(limits.tokenBudget)||limits.tokenBudget<1)throw Error('Token 预算须为正整数');
      if(!Number.isFinite(limits.summaryReserve)||limits.summaryReserve<0)throw Error('汇总预留须为非负整数');
      if(!Number.isFinite(limits.outputLimit)||limits.outputLimit<1||limits.outputLimit>8192)throw Error('单次输出上限须为 1–8192');
      lastLimits={...limits};
      return limits;
    };
    const send=(action,data={})=>api(action,{id:batch.id,version:batch.version,resultVersion:batch.resultVersion,...data});
    const warn=e=>{if(dirty){e.preventDefault();e.returnValue='';}};
    const ownHistory=mode==='material';
    let pushed=false;
    function close(back=false,keepHistory=false) {
      if(closed)return;
      if(dirty && !confirm('关闭会丢失未暂存的内容，仍要关闭吗？')) {
        if(back && ownHistory) history.pushState({analysis:true},'');
        return;
      }
      closed=true;
      quickComp?.destroy();
      quickComp=null;
      if(batch)send('close').catch(()=>{});
      dialog.close();
      dialog.remove();
      window.removeEventListener('beforeunload',warn);
      window.removeEventListener('popstate',pop);
      if(pushed && !back && !keepHistory) history.back();
      window.dispatchEvent(new Event('focus'));
    }
    function pop(){close(true);}
    handlers.close=()=>close();
    dialog.oncancel=e=>{e.preventDefault();close();};
    dialog.onclick=async e=>{
      const control=e.target.closest('[data-do]');
      if(!control)return;
      const action=control.dataset.do;
      if(busy && !['cancel','close'].includes(action))return;
      message.textContent='';
      const block=!['cancel','close'].includes(action);
      if(block)busy=true;
      try{await handlers[action]?.(control.closest('article')?.dataset.uid,control);}
      catch(error){message.textContent=error.message;}
      finally{if(block)busy=false;}
    };
    dialog.showModal();
    if(ownHistory){
      history.pushState({analysis:true},'');
      pushed=true;
      window.addEventListener('popstate',pop);
      window.addEventListener('beforeunload',warn);
    }
    function materialRoute(){
      const select=q('[name=processMode]'),textEl=q('[name=text]');
      if(!select||!textEl)return {route:'deep',notice:''};
      let mode=select.value;
      const over=textEl.value.length>QUICK_LIMIT;
      const quickOption=select.querySelector('option[value="quick"]');
      if(quickOption)quickOption.disabled=over;
      let notice='';
      if(over&&mode==='quick'){
        mode='deep';
        select.value='deep';
        notice='原文超过 4000 字，已切换为深度整理并禁用快速创建，原文完整保留。';
      }else if(over&&mode==='auto'){
        notice='原文超过 4000 字，自动选择深度整理。';
      }
      entryMode=mode;
      const route=mode==='deep'?'deep':mode==='quick'?'quick':(over?'deep':'quick');
      currentRoute=route;
      return {route,notice};
    }
    function syncEntryMode(){
      const {route,notice}=materialRoute();
      for(const el of main.querySelectorAll('[data-quick-only]'))el.hidden=route!=='quick';
      for(const el of main.querySelectorAll('[data-deep-only]'))el.hidden=route!=='deep';
      const ctx=q('.ai-context');
      if(ctx){
        if(route==='quick')ctx.textContent='快速创建 · 单次 AI 解析 · 最多 4000 字'+(contextInfo?.enabled?` · 模型 ${contextInfo.model}`:'');
        else ctx.textContent=contextInfo?contextText(contextInfo):'正在检查模型与知识索引状态…';
      }
      const disclosure=q('.ai-disclosure');
      if(disclosure)disclosure.textContent=route==='quick'
        ?'点击 AI 解析会将文字、材料日期发送至 DeepSeek，按量计费。'
        :'点击开始即同意将材料、日期、本机检索到的相关证据和建议分批发送至 DeepSeek，按实际输入和输出 Token 计费。请先移除敏感信息。';
      const primary=buttons.querySelector('[data-do=preview]');
      if(primary)primary.textContent=route==='quick'?'AI 解析':'开始分析';
      const note=q('.ai-route-note');
      if(note)note.textContent=notice||quickStaleNote;
      const area=q('[name=text]');
      if(area)area.placeholder=route==='quick'?'粘贴或输入 4000 字以内文字，解析后在标准表单中确认保存':'保留发言人、时间和更正内容，最多 20 万字';
      const limit=q('.ai-limit'),budget=q('[name=budget]'),token=q('[name=tokenBudget]');
      if(limit&&budget&&token)limit.textContent='上限 '+budget.value+' 次 / '+token.value+' Token';
    }
    function entry(){
      quickComp?.destroy();
      quickComp=null;
      quickStaleNote='';
      main.innerHTML=`<div class="ai-entry"><h3>粘贴材料，选择处理方式</h3>
        <p class="ai-context" role="status"></p>
        <div class="ai-actions">
          <label>处理方式<select name="processMode">${options({auto:'自动选择',quick:'快速创建',deep:'深度整理'},entryMode)}</select></label>
          <label data-quick-only>记录类型<select name="kind">${options(KIND_HINTS,entryHint)}</select></label>
          <label data-deep-only>材料来源<input name="source" placeholder="例如 评审会" maxlength="200" value="${escape(input.source||'')}"></label>
          <label>材料日期<input type="date" name="day" value="${escape(input.day||'')}"></label>
        </div>
        <label>原文<textarea rows="14" name="text" placeholder="保留发言人、时间和更正内容，最多 20 万字">${escape(input.text||'')}</textarea></label>
        <small class="ai-disclosure"></small>
        <p class="ai-route-note" role="status"></p>
        <details data-deep-only><summary>发送范围与计费说明 · <span class="ai-limit"></span></summary><p>从项目记录、归档、需求池和可用历史中检索。仅向模型发送相关候选、证据片段和聚类所需的事实摘要及建议。系统会尝试脱敏，无法保证识别所有敏感内容。校验失败可能在预算内重试。Token 按字符估算，实际费用以服务商账单为准。</p>${budgetFields()}</details>
        <div class="ai-actions">${btn('drafts','本机暂存')}${btn('history','保存记录')}</div><div class="ai-list"></div>
        <div class="qc-slot" data-quick-only></div></div>`;
      buttons.innerHTML=btn('preview','AI 解析',true);
      quickComp=BoardQuickCreate.mount(q('.qc-slot'),{
        resolveModule:quickAdapter.resolveModule,
        resolveStage:quickAdapter.resolveStage,
        openItem:async item=>{
          if(typeof quickAdapter.openItem!=='function')throw Error('当前页面不支持打开创建表单');
          const opened=await quickAdapter.openItem(item);
          if(opened!==false){
            dirty=false;
            close(false,true);
          }
          return opened;
        },
      });
      let customLimit=false;
      const onEdit=e=>{
        if(!e)return;
        dirty=true;
        if(e.target?.name==='tokenBudget')customLimit=true;
        if(!customLimit&&e.target?.name==='text'){
          const text=e.target.value, size=text.length+text.split(/\n/).length*8;
          q('[name=tokenBudget]').value=Math.min(10000000,Math.max(budgetDefaults().tokenBudget,Math.ceil(size/600)*50000));
        }
        if(['text','kind','day'].includes(e.target?.name)){
          if(quickComp&&(quickComp.hasResults()||quickComp.isBusy())){
            quickComp.clear();
            quickStaleNote='原文、类型或日期已变化，请重新解析。';
          }
        }
        syncEntryMode();
      };
      main.oninput=onEdit;
      main.onchange=onEdit;
      syncEntryMode();
      if(!contextInfo)loadContext();
      q('[name=text]').focus();
    }
    handlers.drafts=async()=>{
      const {ids}=await api('drafts');
      q('.ai-list').innerHTML=ids.map(id=>`<article data-uid="${escape(id)}">${escape(id)} ${btn('restore','继续核对')} ${btn('delete','删除暂存')}</article>`).join('')||'暂无暂存';
    };
    handlers.delete=async id=>{
      if(confirm('删除该批次暂存内容？已保存的业务记录和摘录会保留。')){await api('delete',{id});await handlers.drafts();}
    };
    handlers.history=async()=>{
      const {items}=await api('history');
      q('.ai-list').innerHTML=items.reverse().map(receipt).join('')||'还没有保存记录';
    };
    handlers.restore=async id=>{
      if(dirty && !confirm('放弃当前输入并恢复暂存？'))return;
      const restored=await api('restore',{id});
      if(restored.restartMaterial){
        Object.assign(input,restored.restartMaterial);
        batch=null;entry();
        for(const k of ['source','day','text'])q('[name='+k+']').value=input[k]||'';
        syncEntryMode();
        dirty=!!input.text;
        message.textContent=input.text?'已恢复旧版材料，请重新进行深度核查。':'旧版暂存未保留原文，请重新粘贴材料。';
        q('.ai-list').innerHTML=Object.values(restored.receipts).map(receipt).join('');
        return;
      }
      batch=restored;
      retained=true;dirty=false;
      if(!batch.items||batch.pauseReason?.reason==='stale_draft'){
        const stale=batch.pauseReason?.reason==='stale_draft';
        Object.assign(input,{text:batch.parts.map(x=>x.text).join('\n')});
        main.innerHTML=`<div class="ai-entry"><p>${escape(batch.error||'分析未完成')}</p>${budgetFields()}${Object.values(batch.receipts).map(receipt).join('')}</div>`;
        buttons.innerHTML=btn('back','返回材料')+(batch.automatic&&!stale?btn('retry','继续分析'):'');
        return;
      }
      results();
    };
    handlers.preview=async()=>{
      if(mode==='material'){
        const {route}=materialRoute();
        syncEntryMode();
        for(const k of ['source','day','text'])input[k]=q('[name='+k+']').value;
        entryHint=q('[name=kind]')?.value||'';
        if(route==='quick'){
          if(!input.text.trim()){message.textContent='请粘贴或输入待解析的文字';q('[name=text]').focus();return;}
          if(input.text.length>QUICK_LIMIT){message.textContent='原文超过 4000 字，请使用深度整理';return;}
          const primary=q('[data-do=preview]');
          if(primary){primary.disabled=true;primary.textContent='正在解析…';}
          try{
            await quickComp.parse(input.text,entryHint,input.day||'');
          }finally{
            if(dialog.open&&q('[data-do=preview]')===primary){primary.disabled=false;syncEntryMode();}
          }
          return;
        }
        input.reviewMode='deep';
        const limits=budgetFrom();
        loading('正在检查模型、知识索引和预算');
        try{
          batch=await api('preview',input);
          if(!dialog.open||cancelRequested){await send('close');throw Error('已取消');}
          if(!batch.candidate||batch.reviewMode!=='deep')throw Error('请重启服务后重试。');
          if(contextInfo&&contextInfo.model!==batch.model){
            await loadContext();
            throw Error('模型已变化，请核对后重新开始。');
          }
          return await automaticRun('start',limits);
        }catch(error){
          if(dialog.open){
            dialog.classList.remove('ai-running');
            if(batch)send('close').catch(()=>{});
            batch=null;
            entry();
            for(const k of ['source','day','text'])q('[name='+k+']').value=input[k]||'';
            for(const [k,v] of Object.entries(limits))q('[name='+k+']').value=v;
            syncEntryMode();
            dirty=true;
          }
          throw error;
        }
      }
      batch=await api('preview',input);
      if(!dialog.open){send('close').catch(()=>{});return;}
      const count=Object.keys(batch.records).length;
      const scope={fusion:'当前描述'+(input.progress?'和本条进展':''),progress:'本条进展及关联记录'}[mode];
      const rates={'deepseek-flash':[1,4],'deepseek-v4-pro':[4.5,13.5]}[batch.model];
      const size=JSON.stringify(batch.candidate?batch.material:[batch.material,batch.records,batch.meta.origins]).length;
      const averageInput=size/(2*batch.estimate)+(batch.estimate>1?800:250);
      const price=rates?(averageInput*rates[0]+600*rates[1])/1e6:0;
      const estimate=n=>price?'约 ¥'+(price*n).toFixed(4)+' – ¥'+(price*n*2).toFixed(4):'请查看模型价格';
      if(mode==='review'||(mode==='fusion'&&directFusion)){
        main.innerHTML=`<div class="ai-entry">
          <div role="status" class="ai-state"></div><div class="ai-retry"></div>
          <small>DeepSeek · 本次 1 次调用 · ${estimate(1)}</small>
          ${details('查看发送内容',JSON.stringify({材料:batch.material,记录:batch.records},null,2))}
          <input type="hidden" name="budget" value="1"></div>`;
        if(!batch.enabled){
          message.textContent='请在配置中心启用 DeepSeek 并配置密钥。原文未修改。';
          buttons.innerHTML=btn('close','返回编辑');
          return;
        }
        return handlers.start();
      }
      main.innerHTML=`<div class="ai-entry"><h3>确认发送范围</h3>
        <p>发送至 DeepSeek · ${escape(scope)}${count?' · '+count+' 条记录':''}</p>
        <p>请先检查姓名、凭据等敏感信息。${batch.estimate>1?'后续步骤还会发送提取的事实和匹配结果。':''}</p>
        ${details('查看发送内容',JSON.stringify({材料:batch.material,记录:batch.records,来源:batch.meta.origins},null,2))}
        <p>预计调用 ${batch.estimate} 次 · ${estimate(batch.estimate)}</p>
        ${details('费用说明与版本',batch.model+' · 项目 v'+batch.meta.revision+' · '+batch.meta.time+'\n按每 2 字符约 1 个输入 token、附加提示及中间结果、每次约 600 输出 tokens 估算，采用空闲和高峰两档未缓存价格。实际分批、输出及费用可能超出估计，达到调用上限将暂停。')}
        ${budgetFields({budget:batch.estimate})}
        <div role="status" class="ai-state"></div><div class="ai-retry"></div></div>`;
      main.oninput=()=>{
        if(batch.calls)q('.ai-retry').textContent='继续最多调用 '+Math.max(0,+q('[name=budget]').value-batch.calls)+' 次 · '+estimate(Math.max(0,+q('[name=budget]').value-batch.calls));
      };
      buttons.innerHTML=(mode==='material'?btn('back','修改材料'):'')+btn('start','同意外发并分析',true);
      if(!batch.enabled){message.textContent='请先在设置中启用 DeepSeek 并配置密钥。仍可手工编辑。';q('[data-do=start]').disabled=true;}
    };
    let cancelRequested=false;
    function loading(stage){
      cancelRequested=false;
      main.oninput=null;
      dialog.classList.add('ai-running');
      main.innerHTML=`<div class="ai-entry"><h3>正在分析材料</h3><div class="ai-state" role="status">${stage}</div>
        <p>取消可停止后续调用，已发出的请求可能计费。</p></div>`;
      buttons.innerHTML=btn('cancel','取消分析');
      q('[data-do=cancel]').focus();
    }
    async function automaticRun(action,limits=budgetFrom()){
      const edits=action==='start'?{}:Object.fromEntries(Object.entries(rows)
        .filter(([,r])=>r.edited?.length)
        .map(([id,r])=>[id,{source:batch.items[r.choice.index],row:r}]));
      if(action!=='start')loading('正在校验批次和预算');
      let r;
      try{
        const first=await send(action,{consent:true,automatic:true,...limits});
        if(cancelRequested)await send('cancel');
        r=await pollRun(first);
      }catch(error){
        if(action!=='start'&&batch.items)results(edits);
        else if(action!=='start')buttons.innerHTML=btn('back','返回材料')+btn('retry','继续分析');
        throw error;
      }finally{dialog.classList.remove('ai-running');}
      if(!dialog.open)return;
      if(r.state==='ready'||(r.state==='incomplete'&&r.items?.length)){results(edits);return;}
      main.innerHTML=`<div class="ai-entry"><h3>分析未完成</h3><p>${escape(r.error||'已取消')}</p>${budgetFields()}</div>`;
      buttons.innerHTML=btn('back','修改材料')+btn('retry','继续分析',true);
    }
    handlers.retry=()=>automaticRun('retry');
    handlers.recluster=()=>automaticRun('recluster');
    handlers.back=async()=>{
      if(batch)await send('close');
      batch=null;entry();
      for(const k of ['source','day','text'])if(q('[name='+k+']'))q('[name='+k+']').value=input[k]||'';
      q('[name=kind]').value=entryHint;
      q('[name=processMode]').value=entryMode;
      syncEntryMode();
      dirty=!!input.text;
    };
    handlers.cancel=()=>{cancelRequested=true;if(batch)return send('cancel');};
    handlers.useValid=async()=>{
      Object.assign(batch,await send('use-valid'));
      if(batch.state!=='ready')throw Error(batch.error);
      results();
    };
    const phaseText=r=>{
      if(r.phase==='clustering')return '正在跨批次聚类';
      if(r.phase==='validating')return '正在校验建议';
      if(r.automatic&&r.phase==='reviewing'&&r.total)return '核查项目记录，第 '+Math.min(r.done+1,r.total)+' 批，共 '+r.total+' 批';
      if(r.phase==='extracting')return '正在提取事实';
      if(r.phase==='retrieving')return '正在本机检索候选';
      if(r.phase==='reviewing'||r.phase==='expanding')return '正在复核候选与证据';
      return mode==='review'?'正在检查原文':mode==='fusion'?'正在核对条款与关联需求':!r.total?'正在提取事实':r.done<r.total?'正在对照项目记录':'正在整理建议';
    };
    async function pollRun(first,onUpdate){
      let r=first;
      while(dialog.open){
        Object.assign(batch,r);
        if(onUpdate)onUpdate(r);
        if(r.state==='candidates_preview')return r;
        const stateNode=q('.ai-state');
        if(stateNode)stateNode.innerHTML=r.state==='running'?`<p>${phaseText(r)}…</p>`+(r.total&&r.done<r.total?`<progress aria-label="对照进度" max="${r.total}" value="${r.done}"></progress> ${r.done}/${r.total}`:'<progress aria-label="正在分析"></progress>'):
          details('查看调用记录 · 已调用 '+r.calls+' 次',JSON.stringify(r.steps,null,2));
        if(r.state!=='running')break;
        await new Promise(resolve=>setTimeout(resolve,300));
        if(!dialog.open)return r;
        r=await send('status');
      }
      return r;
    }
    function finishRun(r,retryAction,retryEvent){
      if(!dialog.open)return;
      if(r.state==='ready'||(r.state==='incomplete'&&r.items?.length)){results();return;}
      message.textContent=(r.error||'已取消')+' 原文已保留，尚未保存。';
      if(r.pauseReason?.reason==='token_budget')message.textContent+=' 可在下方提高额度后续办。';
      const valid=Object.values(r.partial||{}).flat();
      if(valid.length)q('.ai-state')?.insertAdjacentHTML('beforeend',details('已核对的内容 · '+valid.length,valid.map(x=>x.title||x.quote||x.reason).join('\n')));
      if(batch.expansionPreview){
        const row=q('.ai-items');
        if(row)row.insertAdjacentHTML('afterbegin',expansionBox(batch.expansionPreview));
      }
      buttons.innerHTML=(mode==='material'?btn('back','修改材料'):'')+(batch.canUseValid?btn('useValid','仅查看有效建议'):'')+(retryAction&&batch.calls<1000?btn(retryAction,r.state==='cancelled'?'继续分析':'重试未完成步骤',true):'')+(retryEvent?btn(retryEvent,'继续深查',true):'');
    }
    function expansionBox(e){
      return `<div class="ai-expand" role="status"><strong>深查新增 ${e.added.length} 个候选</strong>
        <p>路径 ${e.paths.length} 条 · 停止原因 ${escape(e.stop_reason||'无')} · 预计 ${e.token_estimate||0} tokens</p>
        ${e.unresolved?`<p>${escape(e.unresolved)}</p>`:''}
        <p>${escape(e.message)}</p>
        ${e.payloads?details('查看深查实际发送字段',JSON.stringify(e.payloads,null,2)):''}
        ${btn('confirmExpand','同意深查外发',true)}</div>`;
    }
    function showCandidatePreview(r){
      const cp=r.candidatePreview||{};
      if(!cp||cp.status!=='ready'){
        message.textContent=cp?.reason||r.error||'本地检索未完成，请检查知识索引后重试。';
        buttons.innerHTML=btn('back','修改材料');
        return;
      }
      const facts=(cp.facts||[]).map(f=>`<article data-fact="${escape(f.fact_id)}"><h3>${escape(f.fact_id)} · ${escape(f.segment)} · ${escape(f.signal||'')}</h3>
        <p class="ai-quote">${escape(f.quote)}</p>
        <small>候选 ${f.candidateCount} · 拟复核 ${f.reviewCount}${f.missing_ids?.length?' · 缺号 '+f.missing_ids.join('、'):''}${f.conflicts?.length?' · 编号与类型冲突':''}</small>
        <ul class="ai-candidates">${(f.candidates||[]).map(c=>`<li>${escape(c.object_key)} · ${escape(c.title)} · ${escape(c.kind)} · ${escape(c.status)}${c.forced?' · 强制':''}${c.historical?' · 历史':''}</li>`).join('')||'<li>无候选</li>'}</ul></article>`).join('');
      main.innerHTML=`<div class="ai-entry"><h3>同意复核候选</h3>
        <p class="ai-context" role="status">${escape(contextText({environment:cp.environment,index:cp.index,model:batch.model,enabled:batch.enabled}))}</p>
        <p>本机已检索 ${cp.index?.objects||0} 对象 / ${cp.index?.fragments||0} 片段；拟发送 ${cp.sendScope?.facts||0} 条事实、${cp.sendScope?.candidates||0} 个候选对象及共享证据。不会发送全部项目记录。</p>
        ${cp.facts?.length===0?'<p role="status">未提取到事实，请核对原文与分段。</p>':''}
        <div class="ai-preview-facts">${facts||'<p>没有待复核事实。</p>'}</div>
        ${details('查看本次实际发送字段',JSON.stringify(cp.payloads,null,2))}
        <p>预计调用 ${cp.estimate?.calls||0} 次 · 证据估算 ${cp.estimate?.evidenceTokens||0} tokens</p>
        ${budgetFields({budget:(batch.calls||0)+Math.max(1,cp.estimate?.calls||1)})}
        <div role="status" class="ai-state"></div><div class="ai-retry"></div></div>`;
      buttons.innerHTML=btn('back','返回材料')+btn('startReview','同意复核候选',true);
      if(!batch.enabled){message.textContent='请先在设置中启用 DeepSeek 并配置密钥。';q('[data-do=startReview]').disabled=true;}
    }
    handlers.start=async()=>{
      const limits=budgetFrom();
      for(const node of dialog.querySelectorAll('.ai-budget-row input'))node.disabled=true;
      if(q('.ai-retry'))q('.ai-retry').textContent='';
      if(q('.ai-state'))q('.ai-state').textContent='正在连接 DeepSeek…';
      buttons.innerHTML=btn('cancel','取消分析');
      try {
        let r=await send('start',{consent:true,...limits});
        r=await pollRun(r);
        if(!dialog.open)return;
        if(r.state==='candidates_preview'){showCandidatePreview(r);return;}
        finishRun(r,'start',null);
      }finally{
        if(dialog.open&&batch.state!=='candidates_preview')for(const node of dialog.querySelectorAll('.ai-budget-row input'))node.disabled=false;
      }
    };
    handlers.startReview=async()=>{
      const limits=budgetFrom();
      const previewVersion=batch.candidatePreview?.version;
      for(const node of dialog.querySelectorAll('.ai-budget-row input'))node.disabled=true;
      if(q('.ai-retry'))q('.ai-retry').textContent='';
      if(q('.ai-state'))q('.ai-state').textContent='正在连接 DeepSeek…';
      buttons.innerHTML=btn('cancel','取消分析');
      try{
        let r=await send('start-review',{consent:true,previewVersion,...limits});
        r=await pollRun(r);
        if(!dialog.open)return;
        finishRun(r,'startReview',null);
      }finally{
        if(dialog.open)for(const node of dialog.querySelectorAll('.ai-budget-row input'))node.disabled=false;
      }
    };
    handlers.confirmExpand=async()=>{
      const ep=batch.expansionPreview;
      const limits=budgetFrom();
      buttons.innerHTML=btn('cancel','取消分析');
      try{
        let r=await send('expand-review',{consent:true,expansionVersion:ep.version,...limits});
        r=await pollRun(r);
        if(!dialog.open)return;
        if(r.state==='ready'){results();return;}
        finishRun(r,'startReview','confirmExpand');
      }catch(error){message.textContent=error.message;}
    };
    function results(edits={}){
      main.scrollTop=0;
      main.oninput=null;
      const rejected=Object.values(batch.rejected||{}).reduce((a,b)=>a+b,0);
      if(rejected&&!batch.automatic)main.insertAdjacentHTML('beforebegin','<div class="ai-partial" role="status">仅显示有效建议，另有 '+rejected+' 项未通过核对，不会写入。</div>');
      const partialNote=batch.automatic?
        (batch.error?`<div class="ai-partial" role="status">${escape(batch.error)}。仅可执行已核实的独立建议。</div>`:'')+
        (batch.clusterError?`<div class="ai-partial" role="status">聚类未完成，以下建议可能重复。${escape(batch.clusterError)}</div>`:'')+
        (batch.items.filter(x=>x.action==='create'&&x.kind!=='requirement'&&!x.blocked).length>10?'<p>新增超过 10 项。保留了需独立跟踪的交付物、风险或事项，请核对各项依据。</p>':'')+
        (batch.error||batch.clusterError?`<details><summary>重试预算 · 仍按 Token 计费</summary>${budgetFields()}</details>`:'')
        :batch.state==='incomplete'&&batch.verifiedSubset?'<div class="ai-partial" role="status">复核未完成，仅显示已核对且可保存的独立建议；未完成事实不能确认新建，请重试未完成步骤。</div>':'';
      message.textContent='';
      if(mode==='review'){reviewResults();return;}
      if(mode==='fusion'){editResults();return;}
      rows={};
      batch.items.forEach((x,index)=>{
        const {facts,kind,action,target,title,body,field,value,day,stage,moduleId,requester,owner,due,parent,description}=x;
        rows[x.uid||'C'+String(index+1).padStart(2,'0')]={choice:{index,facts,kind,action,target,title,body,field,value,day,stage,moduleId,requester,owner,due,parent,description},status:x.suggestedStatus==='skip'?'skip':'pending'};
      });
      Object.assign(rows,batch.reviews);
      for(const [id,{source,row}] of Object.entries(edits)){
        const current=rows[id],item=current&&batch.items[current.choice.index];
        if(!item||item.blocked||batch.receipts[id]||!source||
           ['action','kind','target','field','value','title','body'].some(k=>source[k]!==item[k]))continue;
        for(const key of row.edited)current.choice[key]=row.choice[key];
        Object.assign(current,{edited:row.edited,status:'pending',selected:false,token:null});
      }
      for(const id of Object.keys(batch.receipts))for(const other of rows[id]?.merged||[])delete rows[other];
      for(const r of Object.values(rows))if(r.description_confirmed)r.descriptionConfirmed=true;
      const topics=[...new Set(batch.items.map(x=>x.topic).filter(Boolean))];
      const verdictList=batch.candidate?[...new Set(batch.items.map(x=>x.verdict).filter(Boolean))]:[];
      const failedFacts=(batch.coverage?.failed||[]).map(x=>(x.fact_id||x)+' '+(x.status||'')).filter(Boolean).join('、');
      const cov=batch.candidate&&batch.coverage?`<p class="ai-coverage" role="status">深度核查 · ${escape(indexText(batch.coverage.index||batch.index))} · 本地候选范围 ${batch.coverage.local?.candidateObjects||0} 对象 / 拟复核 ${batch.coverage.local?.reviewObjects||0} · 已提交 ${batch.coverage.model?.sentFacts?.length||0} · 已回答 ${batch.coverage.model?.answeredFacts?.length||0} · 模型已读并核对 ${batch.coverage.model?.readFacts?.length||0}/${batch.coverage.facts?.total||0} 条事实 · 待补查 ${batch.coverage.facts?.pending||0} · 失败 ${batch.coverage.facts?.failed||0}${failedFacts?'（'+escape(failedFacts)+'）':''}${batch.coverage.local?.semantic?.used?' · 语义已启用':(batch.coverage.local?.semantic?.reason?' · 语义未完成：'+escape(batch.coverage.local.semantic.reason):'')}${batch.coverage.warning?' · '+escape(batch.coverage.warning):''}</p>`:'';
      const used=new Set(batch.items.flatMap(x=>x.facts));
      const allFacts=Object.entries(batch.facts);
      const source=batch.parts.map(s=>{
        const related=allFacts.filter(([,f])=>f.segment===s.id);
        const gap=s.text.replace(/\s/g,'').match(/\d+|承诺|更正|撤回|改为/g)?.filter(word=>!related.some(([,f])=>f.quote.includes(word)))||[];
        const label=!related.length?'未提取':related.some(([id])=>!used.has(id))?'有事实待核对':'已引用';
        return `<p data-segment="${s.id}"><small>${s.id} · ${label} ${gap.length?'· 请核对 '+escape(gap.join('、')):''}</small><br>${escape(s.text)}</p>`;
      }).join('');
      main.innerHTML=`${partialNote}<div class="ai-grid"><div class="ai-source-wrap">${cov}<details class="ai-source" ${wide.matches?'open':''}><summary>查看原文 · ${batch.parts.length} 段</summary>
        ${source||'仅保留摘录，无法查看全文。'}
        ${details('分析详情',JSON.stringify({调用:batch.calls,tokens:batch.tokens,对照:batch.covered,对象:batch.objects,阶段耗时秒:batch.stageSeconds,聚类前:batch.atomicCount,结果:batch.items.length,分批:batch.steps,事实:batch.facts,用量:batch.attempts},null,2))}</details></div>
        <div><div class="ai-actions ai-filters"><label ${topics.length<2?'hidden':''}>主题<select name="topic">${options({'':'全部主题',...Object.fromEntries(topics.map(t=>[t,t]))},'')}</select></label>
        ${verdictList.length?`<label>结论<select name="verdictFilter">${options({'':'全部结论',...Object.fromEntries(verdictList.map(v=>[v,verdicts[v]||v]))},'')}</select></label>`:''}</div>
        <div class="ai-items"></div></div></div>`;
      q('[name=topic]').onchange=paint;
      if(q('[name=verdictFilter]'))q('[name=verdictFilter]').onchange=paint;
      if(mode==='material'){
        const retry=batch.automatic?
          (batch.state==='incomplete'?btn('retry','补查未完成批次'):'')+(batch.clusterError?btn('recluster','重新聚类'):'')
          :batch.state==='incomplete'&&batch.candidate&&batch.calls<1000?btn('startReview','重试未完成步骤',true):'';
        buttons.innerHTML=`<span class="ai-count" role="status"></span><details><summary>暂存选项</summary><label class="ai-check"><input type="checkbox" name="full" ${batch.candidate?'checked':''}> 保留全文</label></details>${btn('retain','本机暂存')}${retry}${btn('save','保存确认项',true)}`;
      }else buttons.innerHTML='<span class="ai-count" role="status"></span>'+btn('close','返回工作项');
      paint();
    }
    function count(){
      if(mode==='progress'){
        const pending=Object.values(rows).filter(r=>!r.added).length;
        q('.ai-count').textContent=pending?'剩余 '+pending+' 条建议':'没有待处理的建议';
        return;
      }
      if(mode!=='material')return;
      const n=Object.entries(rows).filter(([id,r])=>!batch.receipts[id]&&r.status==='confirmed').length;
      q('.ai-count').textContent=`确认 ${n} · 跳过 ${Object.values(rows).filter(r=>r.status==='skip').length} · 已保存 ${Object.keys(batch.receipts).length}`;
      const save=q('[data-do=save]');
      if(batch.automatic){
        const selected=Object.entries(rows).filter(([id,r])=>!batch.receipts[id]&&r.selected);
        const added=selected.filter(([,r])=>r.choice.action==='create').length;
        const demands=selected.filter(([,r])=>r.choice.action==='create'&&r.choice.kind==='requirement').length;
        q('.ai-count').textContent='已保存 '+Object.keys(batch.receipts).length;
        save.disabled=!selected.length;
        const counts=[['新增看板项',added-demands],['新增需求',demands],['修改',selected.length-added]]
          .filter(([,n])=>n).map(([label,n])=>label+' '+n);
        save.textContent='执行所选项'+(counts.length?'（'+counts.join('，')+'）':'');
        return;
      }
      save.disabled=!n;
      save.textContent=n?'保存已确认的 '+n+' 项':'保存确认项';
    }
    function mountDraft(source){
      if(!source || source.rich)return;
      source.id='ai-draft-'+crypto.randomUUID();
      BoardText.mount(source);
    }
    function paint(){
      const previous=document.activeElement?.closest('article')?.dataset.uid;
      const action=document.activeElement?.dataset.do;
      const offset=main.scrollTop;
      const filter=q('[name=topic]').value;
      const vfilter=q('[name=verdictFilter]')?.value||'';
      const visible=Object.entries(rows).filter(([,r])=>{
        const item=batch.items[r.choice.index];
        return (!filter||item.topic===filter)&&(!vfilter||item.verdict===vfilter);
      });
      const section=([id,r])=>batch.receipts[id]?'已执行':r.choice.action==='note'&&batch.items[r.choice.index].increment==='none'?'无行动':batch.items[r.choice.index].blocked?'待核实':r.choice.action==='create'?(r.choice.kind==='requirement'?'新增需求':'新增'):'修改';
      const cards=list=>list.map(([id,r])=>card(id,r)).join('');
      q('.ai-items').innerHTML=(batch.automatic?['新增','新增需求','修改','待核实','已执行','无行动'].map(label=>{
        const items=visible.filter(entry=>section(entry)===label);
        if(label==='无行动'&&items.length)return `<details><summary>无行动 ${items.length} 项</summary>${cards(items)}</details>`;
        return items.length?`<h3>${label} ${items.length} 项</h3>`+cards(items):'';
      }).join(''):cards(visible))||(mode==='progress'?'<p>没有需要跟进的事项。</p>':'<p>没有建议，请核对原文与遗漏。</p>');
      count();
      for(const source of main.querySelectorAll('.ai-edit[open] textarea[name=body]'))mountDraft(source);
      if(previous&&action)q(`[data-uid="${previous}"] [data-do="${action}"]`)?.focus({preventScroll:true});
      main.scrollTop=offset;
    }
    function requirementSummary(c,x){
      const module=batch.records['module:'+c.moduleId]?.name||'待选模块';
      const day=c.day&&x.dateFromMaterial&&c.day===x.day?'按材料日期 '+c.day:c.day;
      return ['待评估',module,c.requester||'待补提出人',day||'待补提出日期'].join(' · ');
    }
    function card(id,r){
      const c=r.choice,x=batch.items[c.index];
      const target=batch.records[c.target];
      const name=target?.title||x.targetInfo?.title||c.title||x.topic||kinds[c.kind];
      const start=`<article data-uid="${escape(id)}"><h3>${escape(actions[c.action])} · ${escape(c.action==='create'?name.replace(/^新建(?=.{2})/,''):name)}</h3>`;
      if(batch.automatic&&r.status==='skip'&&Object.values(rows).some(other=>other.merged?.includes(id)))return '';
      if(batch.receipts[id])return start+receipt(batch.receipts[id])+'</article>';
      if(r.added)return start+'<span class="ai-tag">已加入草稿</span></article>';
      const candidates=batch.matches.filter(m=>c.facts.includes(m.fact));
      const evidence=c.facts.map(f=>batch.facts[f]).map(f=>f.quote).join('\n');
      const verdict=x.verdict?`<span class="ai-verdict" data-verdict="${escape(x.verdict)}">${escape(verdicts[x.verdict]||x.verdict)}</span>`:'';
      const info=x.targetInfo||target;
      const targetLine=(x.verdict||x.targetInfo)?`<p class="ai-target-info">${c.target||x.targetInfo?.object_key?`<strong>${escape(c.target||x.targetInfo.object_key)}</strong> `:''}${escape(info?.title||'')}${info?.module?' · '+escape(info.module):''}${info?.status?' · '+escape(info.status):''}</p>`:'';
      const difference=x.verdict?`<p class="ai-difference">${escape(x.differences||x.reason||'')}</p>`:'';
      const supportList=(x.supports||[]).slice(0,6).map(e=>`<li>${escape(e.fragment_key||e.ref||'')} ${escape(e.date||'')} ${escape((e.text||e.quote||'').slice(0,120))}</li>`).join('');
      const counterList=(x.counter||[]).slice(0,6).map(e=>`<li>${escape(e.fragment_key||e.ref||'')} ${escape(e.date||'')} ${escape((e.text||e.quote||'').slice(0,120))}</li>`).join('');
      const gaps=(x.gaps||[]).map(g=>`<li>${escape(g)}</li>`).join('');
      const candidateInfo=x.verdict?`<details class="ai-evidence"><summary>证据、反证与缺口</summary>${supportList?'<p>支持证据</p><ul>'+supportList+'</ul>':''}${counterList?'<p>反证</p><ul>'+counterList+'</ul>':''}${gaps?'<p>缺口</p><ul>'+gaps+'</ul>':''}${candidates.length?'<p>匹配记录</p><ul>'+candidates.map(m=>`<li>${escape(m.key)} ${escape(batch.records[m.key]?.title||'')} · ${escape(m.reason||'')}</li>`).join('')+'</ul>':''}</details>`:'';
      const switchButtons=!batch.automatic&&x.verdict&&x.candidateKeys?.length?`<details><summary>切换候选对象（${x.candidateKeys.length}）</summary><div class="ai-actions ai-candidate-switch">${x.candidateKeys.map(k=>`<button type="button" class="btn" data-do="chooseTarget" data-key="${escape(k)}" ${c.target===k?'disabled':''}>${escape(k)} ${escape(batch.records[k]?.title||'')}</button>`).join('')}</div></details>`:'';
      const deepen=!batch.automatic&&x.verdict&&x.facts?.length?btn('deepen','深查此事实'):'';
      const context=`<details><summary>查看依据</summary><blockquote>${escape(evidence)}</blockquote>${escape(x.reason)}
        ${batch.parts.length?btn('locate','定位原段'):''}
        ${candidates.length?details('匹配记录 · '+candidates.length,candidates.map(m=>(batch.records[m.key]?.title||m.key)+' · '+m.reason).join('\n')):''}</details>`;
      if(mode==='progress'){
        const action=c.action==='create'&&c.kind!=='requirement'?btn('derive','新建'+kinds[c.kind],true)
          :c.action==='append'&&c.target!==input.root&&target?btn('derive','追加进展 · '+input.day,true):btn('copy','复制建议');
        return start+`<p>${escape(c.body)}</p><div class="ai-actions">${action}${context}</div></article>`;
      }
      const select=(key,label,values)=>`<label>${label}<select name="${key}">${options(values,c[key])}</select></label>`;
      const field=(key,label,type='text')=>`<label>${label}<input name="${key}" type="${type}" value="${escape(c[key])}"></label>`;
      const table=['communicate','decide','report'].includes(c.kind)?'agenda':c.kind;
      const targets=Object.fromEntries(Object.entries(batch.records).filter(([k,v])=>k.startsWith(table+':')&&!k.includes('/')&&(table!=='agenda'||v.type===c.kind)).map(([k,v])=>[k,k+' · '+v.title]));
      const stages=Object.fromEntries(Object.entries(batch.records).filter(([k])=>k.startsWith('stage:')).map(([,v])=>[v.id,(batch.records['module:'+v.moduleId]?.name||'')+' / '+v.name]));
      const owners={'':'待补充',...Object.fromEntries(batch.people.map(n=>[n,n]))};
      const create=c.action==='create',update=c.action==='update';
      const newRequirement=create&&c.kind==='requirement';
      const modules=newRequirement?Object.fromEntries(Object.entries(batch.records)
        .filter(([key,m])=>key.startsWith('module:')&&!m.archived).map(([,m])=>[m.id,m.name])):{};
      const old=(c.field==='owner'?batch.owners[c.target]:batch.records[c.target]?.[c.field])??'未填写';
      const previous=r.current?.[c.field]??(x.target===c.target&&x.field===c.field?x.old??old:old);
      const summary=update?(c.field==='owner'?'经办人':'截止日期')+' · '+previous+' → '+c.value:c.body;
      const taskFields=batch.automatic&&create&&['task','risk'].includes(c.kind);
      const assignee=c.owner||(taskFields&&x.ownerSource?'待匹配经办人 '+x.ownerSource:taskFields&&c.kind==='task'?'待补经办人':'');
      const deadline=c.due||(taskFields&&c.kind==='task'?'待补截止日期':'');
      const extra=newRequirement?requirementSummary(c,x):create?[stages[c.stage],assignee,deadline,c.parent?'关联 '+c.parent:''].filter(Boolean).join(' · '):'';
      const sources=Object.entries(x.scopeEvidence||{}).map(([f,s])=>f+' 保留范围 '+s);
      if(taskFields&&x.dueSource)sources.push('原文期限 '+x.dueSource);
      const fusion=c.action==='fusion'&&c.target?btn('fusion','核对需求变更')+(c.description?(batch.automatic?`<label class="ai-check"><input type="checkbox" data-do="selectDescription" ${r.withDescription?'checked':''}> 执行进展时同时修改需求描述</label>`+styledDetails('原描述',batch.descriptions[c.target]):'')+styledDetails('查看拟改描述',c.description)+btn('progressOnly','改为仅存进展'):'<small>仅追加需求进展</small>'):'';
      if(batch.automatic&&x.blocked)return start+`<p>${escape(x.blocked)} · ${escape(x.reason)}</p><p>${escape(summary)}</p>${candidateInfo}${context}</article>`;
      const selection=batch.automatic?`<label class="ai-check"><input type="checkbox" data-do="selectItem" ${r.selected?'checked':''}> 选择执行</label>`:'';
      return start+selection+`<span class="ai-tag" ${batch.automatic?'hidden':''}>${{pending:'待核对',confirmed:'已确认',skip:'已跳过'}[r.status]}</span>${verdict}
        <small>${escape(kinds[c.kind])} ${escape(newRequirement?'':c.day||'')}</small>${targetLine}${difference}
        <p class="ai-summary">${update?escape(summary):styled(summary)}</p>${extra?'<small>'+escape(extra)+'</small>':''}${sources.length?'<small>'+escape(sources.join(' · '))+'</small>':''}${fusion}${candidateInfo}${switchButtons}
        <div class="ai-actions">${batch.automatic?'':c.action==='note'?'<small>'+escape(x.reason)+' · 请修改或跳过</small>':btn('confirm',r.status==='confirmed'?'撤销确认':'确认此项',true)}${batch.automatic?'':btn('skip',r.status==='skip'?'恢复':'跳过')}${deepen}${context}</div>
        <details class="ai-edit" ${r.editing||r.error?'open':''}><summary>修改</summary>
        ${batch.automatic?'':`<div class="ai-actions">${select('action','动作',actions)}${select('kind','分类',kinds)}</div>`}
        ${newRequirement?field('title','需求标题')+select('moduleId','所属模块',{'0':'请选择',...modules})+
          field('requester','提出人')+field('day','提出日期','date'):create?field('title','标题')+select('stage','所属阶段',{'0':'请选择',...stages})+select('parent','同组关联父项',{'':'独立保存',...Object.fromEntries(Object.keys(rows).filter(i=>i!==id&&!batch.receipts[i]&&rows[i].choice.kind!=='requirement').map(i=>[i,i]))}):batch.automatic?'':`<label>查找目标<input type="search" name="_targetFilter" placeholder="输入编号或标题筛选"></label>`+select('target','目标',{'':'请选择',...targets})}
        ${update?(batch.automatic?'':select('field','修改字段',{'':'请选择',owner:'经办人',[c.kind==='risk'?'due':'dueDate']:'截止日期'}))+'原值 · '+escape(r.current?.[c.field]??(x.target===c.target&&x.field===c.field?x.old??old:old))+(c.field==='owner'?select('value','新经办人',owners):field('value','新日期','date')):
          `<label>${newRequirement?'需求描述':create?'说明':'进展内容'}<textarea rows="3" name="body">${escape(c.body)}</textarea></label>`+
          (newRequirement?'':create?'<div class="ai-actions">'+select('owner','经办人',owners)+field('due','截止日期','date')+'</div>':field('day','实际日期','date'))}
        <details ${batch.automatic?'hidden':''}><summary>调整证据</summary>${Object.entries(batch.facts).map(([k,f])=>`<label class="ai-check"><input type="checkbox" name="facts" value="${k}" ${c.facts.includes(k)?'checked':''}> ${escape(f.segment+' '+f.quote)}</label>`).join('')}</details>
        <div class="ai-actions">${btn('split','拆分')}${btn('merge','合并到上一项')}</div></details>
        <div role="status">${escape(r.error)}${r.error&&update?btn('refresh','载入当前值再核对'):''}</div></article>`;
    }
    function invalidate(id){
      dirty=true;lastSave=null;
      if(batch.automatic){
        rows[id].selected=false;
        const checkbox=q(`[data-uid="${id}"] [data-do=selectItem]`);
        if(checkbox)checkbox.checked=false;
      }
      Object.assign(rows[id],{status:'pending',token:null,error:''});
      for(const [other,r] of Object.entries(rows))if(r.choice.parent===id&&r.status==='confirmed')invalidate(other);
      count();
    }
    dialog.addEventListener('toggle',e=>{
      if(!e.target.matches('.ai-edit')||!e.target.isConnected)return;
      const id=e.target.closest('article').dataset.uid;
      rows[id].editing=e.target.open;
      if(e.target.open)mountDraft(e.target.querySelector('textarea[name=body]'));
      else paint();
    },true);
    dialog.addEventListener('input',e=>{
      const el=e.target,article=el.closest('article');
      if(!article||mode!=='material'||!el.name)return;
      const id=article.dataset.uid,c=rows[id].choice;
      if(el.name==='_targetFilter'){
        const select=article.querySelector('select[name=target]');
        if(select){
          const table=['communicate','decide','report'].includes(c.kind)?'agenda':c.kind;
          const needle=el.value.trim().toLowerCase();
          const filtered=Object.fromEntries(Object.entries(batch.records).filter(([k,v])=>{
            if(!k.startsWith(table+':')||k.includes('/')||(table==='agenda'&&v.type!==c.kind))return false;
            return !needle||(k+' '+(v.title||'')).toLowerCase().includes(needle);
          }).map(([k,v])=>[k,k+' · '+v.title]));
          select.innerHTML=options({'':'请选择',...filtered},c.target);
        }
        return;
      }
      rows[id].editing=true;
      if(batch.automatic&&Object.hasOwn(c,el.name)&&el.name!=='facts')
        rows[id].edited=[...new Set([...(rows[id].edited||[]),el.name])];
      invalidate(id);
      if(el.name==='facts')c.facts=[...article.querySelectorAll('[name=facts]:checked')].map(x=>x.value);
      else c[el.name]=['stage','moduleId'].includes(el.name)?+el.value:el.value;
      if(['kind','action','target','body','facts'].includes(el.name)&&c.description){
        c.description='';
        delete rows[id].descriptionConfirmed;
        delete rows[id].description_confirmed;
        message.textContent='来源或目标已编辑，融合稿已失效，仅保存进展。';
      }
      if(['kind','action','field','target'].includes(el.name))delete rows[id].current;
      if(['kind','action'].includes(el.name)){c.target='';c.parent='';c.field='';c.value='';}
      if(el.name==='field')c.value='';
      if(el.matches('select')||el.name==='facts'){
        article.outerHTML=card(id,rows[id]);
        mountDraft(q(`[data-uid="${id}"] textarea[name=body]`));
        q(`[data-uid="${id}"] [name="${el.name}"]`)?.focus({preventScroll:true});
      }else{
        article.querySelector('.ai-tag').textContent='待核对';
        if(!c.description && article.querySelector('[data-do=progressOnly]')){
          const button=article.querySelector('[data-do=progressOnly]');
          button.previousElementSibling.remove();button.remove();
        }
        const confirm=article.querySelector('[data-do=confirm]');
        if(confirm)confirm.textContent='确认此项';
        if(c.kind==='requirement'&&c.action==='create'&&['title','requester','day'].includes(el.name)){
          article.querySelector('h3').textContent='新建 · '+(c.title||'需求');
          article.querySelector('.ai-summary + small').textContent=requirementSummary(c,batch.items[c.index]);
        }
        if(el.name==='body')article.querySelector('.ai-summary').innerHTML=styled(c.body);
        if(el.name==='day')article.querySelector('small').textContent=kinds[c.kind]+' '+c.day;
        if(el.name==='title')article.querySelector('h3').textContent=actions[c.action]+' · '+c.title;
        if(el.name==='value')article.querySelector('.ai-summary').textContent=article.querySelector('.ai-summary').textContent.split(' → ')[0]+' → '+c.value;
      }
    });
    handlers.chooseTarget=(id,control)=>{
      if(!control||!control.dataset.key)return;
      invalidate(id);
      const c=rows[id].choice;
      c.target=control.dataset.key;
      if(c.action==='create')c.action=c.kind==='requirement'?'fusion':'append';
      rows[id].current=undefined;
      paint();
      message.textContent='已切换候选目标，请核对后重新确认。';
    };
    handlers.deepen=async id=>{
      const fid=rows[id].choice.facts[0];
      const r=await send('expand',{fact:fid});
      Object.assign(batch,r);
      message.textContent='已生成本地深查预览；确认后才外发新增证据。其余事实不变。';
      const items=q('.ai-items');
      const old=q('.ai-expand');if(old)old.remove();
      if(batch.expansionPreview&&items)items.insertAdjacentHTML('afterbegin',expansionBox(batch.expansionPreview));
    };
    handlers.locate=id=>{
      q('.ai-source').open=true;
      const ids=rows[id].choice.facts.map(k=>batch.facts[k].segment);
      for(const p of main.querySelectorAll('[data-segment]')){
        const part=batch.parts.find(s=>s.id===p.dataset.segment);
        p.classList.toggle('hit',ids.includes(part.id));
        const quotes=rows[id].choice.facts.map(k=>batch.facts[k]).filter(f=>f.segment===part.id).sort((a,b)=>a.start-b.start);
        let at=0;
        const content=document.createElement('span');
        for(const fact of quotes){
          const pos=Array.from(part.text).slice(0,fact.start-part.start).join('').length;
          if(pos<at)continue;
          content.append(part.text.slice(at,pos));
          const mark=document.createElement('mark');mark.textContent=fact.quote;content.append(mark);
          at=pos+fact.quote.length;
        }
        content.append(part.text.slice(at));
        p.lastChild.replaceWith(content);
      }
      q('.hit')?.scrollIntoView({block:'nearest'});
    };
    handlers.refresh=async id=>{
      const {current}=await send('refresh',{uid:id});
      invalidate(id);
      rows[id].current=current;paint();
      message.textContent='已载入当前记录 · '+current.title+'。请重新核对原值与建议值。';
    };
    handlers.progressOnly=id=>{invalidate(id);rows[id].choice.description='';delete rows[id].descriptionConfirmed;delete rows[id].description_confirmed;paint();};
    handlers.fusion=id=>{
      const c=rows[id].choice;
      const original=batch.descriptions[c.target];
      if(!original || !c.body.trim())throw Error('请先选择需求并填写进展');
      open({mode:'fusion',root:c.target,text:original,progress:c.body},async description=>{
        const snapshot=await repository.load();
        if(snapshot.data.requirementPool.items.find(item=>'requirement:'+item.id===c.target)?.description!==original)
          throw Error('现行描述已变化，请重新核对。');
        invalidate(id);
        c.description=description;rows[id].withDescription=false;rows[id].descriptionConfirmed=true;paint();
      });
    };
    handlers.derive=async id=>{
      const offset=main.scrollTop;
      dialog.close();
      try{
        rows[id].added=await apply(rows[id].choice);
      }finally{
        if(dialog.isConnected){
          dialog.showModal();
          paint();
          main.scrollTop=offset;
          const next=q(`[data-uid="${id}"] [data-do=derive]`)||q('[data-do=derive]')||q('.ai-foot [data-do=close]');
          next?.focus({preventScroll:true});
        }
      }
    };
    handlers.copy=async id=>{
      await navigator.clipboard.writeText(rows[id].choice.body);
      message.textContent='已复制建议';
    };
    async function mark(id,status){
      const r=rows[id];
      if(!r.choice.facts.length)throw Error('请选择证据');
      const sent=JSON.stringify(r.choice);
      const choice={...r.choice};
      if(batch.automatic&&status==='confirmed'&&!r.withDescription)choice.description='';
      const reply=await send('review',{
        uid:id,status,choice,merged:r.merged||[],
        ...(r.descriptionConfirmed||r.description_confirmed?{descriptionConfirmed:true}:{})
      });
      if(sent!==JSON.stringify(r.choice))throw Error('编辑内容已变化，请重新确认');
      Object.assign(r,reply,{error:'',editing:false});
      dirty=true;lastSave=null;paint();
    }
    handlers.selectDescription=(id,el)=>{
      rows[id].withDescription=el.checked;
      lastSave=null;
    };
    handlers.selectItem=(id,el)=>{
      rows[id].selected=el.checked;
      if(el.checked&&rows[id].status==='skip'){
        rows[id].status='pending';
        paint();
      }
      lastSave=null;
      count();
    };
    handlers.confirm=id=>{
      const status=rows[id].status==='confirmed'?'pending':'confirmed';
      invalidate(id);return mark(id,status);
    };
    handlers.skip=id=>{
      const status=rows[id].status==='skip'?'pending':'skip';
      invalidate(id);return mark(id,status);
    };
    handlers.split=id=>{
      const other=batch.automatic?batch.items[rows[id].choice.index].uid+'-split-'+crypto.randomUUID().slice(0,10):'C'+String(Object.keys(rows).length+1).padStart(2,'0');
      invalidate(id);
      rows[other]=structuredClone(rows[id]);
      rows[other].editing=true;
      paint();
      q(`[data-uid="${other}"] textarea`)?.focus();
    };
    handlers.merge=async id=>{
      const keys=[...main.querySelectorAll('[data-uid]')].map(el=>el.dataset.uid),prev=keys[keys.indexOf(id)-1];
      if(!prev||batch.items[rows[prev].choice.index].blocked||batch.receipts[prev]||rows[prev].status==='skip')throw Error('上一项不可合并');
      const a=rows[prev].choice,b=rows[id].choice;
      if(a.kind==='requirement'&&a.action==='create'&&(a.moduleId!==b.moduleId||a.requester!==b.requester))throw Error('不同模块或提出人的需求请分别执行');
      if(batch.automatic&&a.day!==b.day)throw Error('不同日期的建议请分别执行');
      if(a.target!==b.target||a.kind!==b.kind||a.action!==b.action||a.action==='update')throw Error('请核对分类、动作和目标，字段修改须独立确认');
      invalidate(prev);
      invalidate(id);
      if(batch.automatic){
        rows[prev].merged=[...new Set([...(rows[prev].merged||[]),batch.items[b.index].uid,...(rows[id].merged||[])])].filter(uid=>uid!==batch.items[a.index].uid);
      }
      a.facts=[...new Set([...a.facts,...b.facts])];
      a.description='';delete rows[prev].descriptionConfirmed;delete rows[prev].description_confirmed;a.body+='\n'+b.body;
      await mark(id,'skip');
    };
    handlers.retain=async()=>{
      for(const [uid,r] of Object.entries(rows))if(!r.token&&!batch.receipts[uid])await mark(uid,r.status);
      await send('retain',{full:q('[name=full]').checked});
      retained=true;dirty=false;
      message.textContent='已暂存在本机 · '+batch.id.slice(0,8);
    };
    handlers.save=async()=>{
      if(batch.automatic&&!lastSave){
        const selected=Object.entries(rows).filter(([id,r])=>r.selected&&!batch.receipts[id]);
        const pending=new Map(selected);
        const tokens={};
        while(pending.size){
          const next=[...pending].find(([,r])=>!pending.has(r.choice.parent));
          if(!next)throw Error('父子关联不能成环');
          const [id,r]=next,c=r.choice;
          if(c.parent&&!tokens[c.parent]&&!batch.receipts[c.parent])throw Error('请一并选择父项或解除关联');
          if(c.action==='create'&&c.kind==='requirement'){
            const missing=[['title','需求标题'],['moduleId','所属模块'],['requester','提出人'],['day','提出日期'],['body','需求描述']]
              .find(([key])=>!String(c[key]||'').trim());
            if(missing){
              r.error='请补充'+missing[1];
              paint();
              q(`[data-uid="${id}"] [name="${missing[0]}"]`)?.focus();
              throw Error(r.error);
            }
          }else if(c.action==='create'&&!c.stage){
            r.error='请补充所属阶段';
            paint();
            q(`[data-uid="${id}"] [name=stage]`)?.focus();
            throw Error(r.error);
          }
          await mark(id,'confirmed');
          pending.delete(id);
          tokens[id]=r.token;
        }
        lastSave={key:crypto.randomUUID(),selected:tokens};
      }
      const selected=Object.fromEntries(Object.entries(rows).filter(([id,r])=>r.status==='confirmed'&&r.token&&!batch.receipts[id]).map(([id,r])=>[id,r.token]));
      lastSave ||= {key:crypto.randomUUID(),selected};
      let result;
      main.inert=true;
      try{result=await send('save',lastSave);}finally{main.inert=false;}
      lastSave=null;
      batch.receipts=result.receipts;
      for(const id of Object.keys(batch.receipts))for(const other of rows[id]?.merged||[])delete rows[other];
      for(const [id,error] of Object.entries(result.errors)){
        invalidate(id);rows[id].error=error;
      }
      paint();
      dirty=Object.entries(rows).some(([id,r])=>!batch.receipts[id]&&r.status!=='skip');
      message.textContent=Object.keys(result.errors).length?'部分未保存，请核对各项提示。':'确认项已保存，可打开对应记录核对。';
      if(retained)message.textContent+=' 旧暂存仍保留，请按需清理。';
    };
    function reviewResults(){
      const source=input.text;
      const title=input.field==='title';
      const max=title?40:4000;
      const changes=[],questions=[];
      for(const item of batch.items){
        const {quote,replacement}=item;
        const start=source.indexOf(quote),end=start+quote.length;
        if(item.issue!=='措辞'||!replacement.trim()||quote===replacement||start<0||
            (!quote&&source)||source.lastIndexOf(quote)!==start){
          questions.push(item);
          continue;
        }
        if(changes.some(x=>!source||(start<x.end&&end>x.start))){
          questions.push({...item,reason:'与另一处改写重叠，请手动核对。'+item.reason});
          continue;
        }
        changes.push({...item,start,end,selected:true});
      }
      changes.sort((a,b)=>a.start-b.start);
      const entries=changes.map((item,i)=>`<article>
        <label class="ai-choice"><input type="checkbox" data-change="${i}" checked>
          <span>${i+1}. ${styled(item.reason)}
            <span class="ai-fragment">${item.quote?'<del>'+styled(item.quote)+'</del> → ':''}<ins>${styled(item.replacement)}</ins></span>
            ${item.effect?'<span class="ai-effect">'+styled(item.effect)+'</span>':''}
          </span></label></article>`).join('');
      // Keep independent questions visible even when a wording change can be applied.
      const notes=new Map();
      function note(quote,html){
        if(!notes.has(quote))notes.set(quote,new Set());
        notes.get(quote).add(html);
      }
      for(const item of questions){
        const label=item.issue==='措辞'?'措辞建议':item.issue;
        note(item.quote,`<p><b>${escape(label)}</b> · ${styled(item.reason)}</p>`);
      }
      for(const item of [...questions,...changes]){
        if(item.question)note(item.quote,`<p>${styled(item.question)}</p>`);
      }
      const pending=[...notes].map(([quote,lines])=>`<article class="ai-review-note">
        ${quote&&quote!==source?'<blockquote>'+styled(quote)+'</blockquote>':''}
        ${[...lines].join('')}</article>`).join('');
      const reviewNotes=pending?`<h3 class="ai-pending">审查意见 · 需你判断</h3>${pending}`:'';
      if(!changes.length){
        const summary=pending?'本次仅有审查意见，没有可直接采纳的改写。':source?'未发现需要修改的内容。':'本次未生成标题。';
        main.innerHTML=`<h3 data-review-summary>${summary}</h3>
          ${pending?'<p>原文未修改。你可以返回编辑，或保留原文。</p>':''}
          ${source?'<pre data-before>'+styled(source)+'</pre>':''}${reviewNotes}`;
        buttons.innerHTML=btn('close','返回编辑',true);
        return;
      }
      main.innerHTML=`<div class="ai-comparison">
        <section><h3>优化前</h3><pre data-before></pre></section>
        <section><h3>优化后 <small data-length></small></h3><pre data-after></pre></section>
        </div>
        <div class="ai-review-heading"><h3>可采纳的改写</h3>${changes.length>1?btn('toggleAll','取消全选'):''}</div>
        ${entries}${reviewNotes}`;
      buttons.innerHTML='<span class="ai-count" role="status"></span>'+btn('close','不采纳')+btn('apply','全部采纳',true);
      let candidate;
      function render(){
        let offset=0,original='',after='',count=0;
        candidate='';
        for(const x of changes){
          if(!x.selected)continue;
          count++;
          const gap=source.slice(offset,x.start);
          original+=styled(gap)+'<del>'+styled(x.quote)+'</del>';
          after+=styled(gap)+'<ins>'+styled(x.replacement)+'</ins>';
          candidate+=gap+x.replacement;
          offset=x.end;
        }
        const tail=source.slice(offset);
        candidate+=tail;
        q('[data-before]').innerHTML=original+styled(tail)||'（空标题）';
        q('[data-after]').innerHTML=count?after+styled(tail):'尚未选择改写，原文保持不变。';
        q('[data-length]').textContent=count?Array.from(candidate).length+' 字':'';
        const all=count===changes.length;
        const invalid=!candidate.trim()||Array.from(candidate).length>max||(title&&/[\r\n]/.test(candidate));
        q('.ai-count').textContent=count&&invalid?'请将'+(title?'标题':'正文')+'控制在 '+max+' 字内':'已选 '+count+' / '+changes.length+' 处';
        const accept=q('[data-do=apply]');
        accept.disabled=!count||invalid||candidate===source;
        accept.textContent=all?'全部采纳':'采纳所选';
        if(changes.length>1)q('[data-do=toggleAll]').textContent=all?'取消全选':'全选';
      }
      main.onchange=e=>{
        if(!e.target.matches('[data-change]'))return;
        changes[+e.target.dataset.change].selected=e.target.checked;
        render();
      };
      handlers.toggleAll=()=>{
        const select=changes.some(x=>!x.selected);
        for(const box of main.querySelectorAll('[data-change]')){
          changes[+box.dataset.change].selected=box.checked=select;
        }
        render();
      };
      handlers.apply=async()=>{
        if(q('[data-do=apply]').disabled)return;
        await apply(candidate);
        close();
      };
      render();
    }
    function editResults(){
      const source=input.text;
      const items=batch.items;
      const impacts=Object.entries(batch.records).filter(([key])=>key!==input.root).map(([key,row])=>{
        const found=batch.impacts.find(i=>i.key===key);
        return styledDetails((row.title||key)+(found?'':' · 未检查'),[found?.reason||'需人工核实',found?.scenario,row.description].filter(Boolean).join('\n'));
      }).join('');
      const unchanged=items.filter(x=>x.issue==='未变');
      const changes=[];
      items.forEach((x,i)=>{
        if(!['增','改','删','措辞'].includes(x.issue)||x.quote===x.replacement||
           (x.issue!=='措辞'&&!x.evidence))return;
        const add=x.issue==='增';
        if(add?(x.quote||source.includes(x.replacement)):!x.quote)return;
        if(x.issue==='删'?x.replacement:!x.replacement.trim())return;
        const start=add?source.length:source.indexOf(x.quote);
        if(start<0||(!add&&source.lastIndexOf(x.quote)!==start))return;
        const end=start+x.quote.length;
        const replacement=add?'\n'+x.replacement:x.replacement;
        const conflicts=other=>add?other.start===other.end&&other.replacement===replacement:
          start<other.end&&end>other.start;
        // 重叠的候选保留供用户选择，不替用户决定哪一条生效。
        const overlaps=changes.filter(conflicts);
        for(const other of overlaps)other.selected=false;
        changes.push({i,start,end,replacement,selected:!overlaps.length,conflicts});
      });
      changes.sort((a,b)=>a.start-b.start);
      function suggestion(i){
        const x=items[i];
        const keys=s=>s.match(/@[\w\u4e00-\u9fff]+|\d+|不|未|仅|允许|禁止|管理员|已完成|必须|及时|立即/g)||[];
        const before=keys(x.quote),after=keys(x.replacement);
        const keyChanges=[...new Set([...before,...after])].map(key=>{
          const old=before.filter(k=>k===key).length,now=after.filter(k=>k===key).length;
          if(old===now)return '';
          return !old?'新增“'+key+'”':!now?'移除“'+key+'”':'“'+key+'”出现 '+old+' → '+now+' 次';
        }).filter(Boolean);
        const critical=keyChanges.length?'<strong>请核对 · '+escape(keyChanges.join('，'))+'</strong>':'';
        const evidence=critical+(x.evidence?details('查看进展依据',x.evidence):'');
        const change=changes.find(c=>c.i===i);
        const quote=x.quote?'<blockquote>'+styled(x.quote)+'</blockquote>':'';
        if(!change)return `<article><b>待核对 · ${escape(x.issue)}</b>${quote}
          <p>${styled(x.question||x.reason)}</p>${x.question?styledDetails('原因',x.reason):''}${evidence}</article>`;
        return `<article data-kind="${x.issue==='措辞'?'wording':'business'}"><label class="ai-choice"><input type="checkbox" data-change="${i}" ${change.selected?'checked':''}>
          <span><b class="ai-change-kind">${x.issue==='措辞'?'纯文字优化':'业务变化 · '+({增:'新增',改:'修改',删:'删除'})[x.issue]}</b> ${styled(x.reason)}
          <span class="ai-fragment">${x.quote?'<del>'+styled(x.quote)+'</del> ':''}${x.replacement?'<ins>'+styled(x.replacement)+'</ins>':''}</span>
          ${x.question?'<span class="ai-effect">'+styled(x.question)+'</span>':''}</span></label>${evidence}</article>`;
      }
      const blocks=items.map((x,i)=>x.issue==='未变'?'':suggestion(i)).join('');
      main.innerHTML=`<div class="ai-comparison">
        <section><h3>融合前</h3><pre data-before></pre></section>
        <section><h3>融合后</h3><pre data-after></pre></section></div>
        ${details('本次进展',input.progress)}
        ${blocks||'<p>没有需要修改的内容。</p>'}
        ${unchanged.length?details('未变 · '+unchanged.length,unchanged.map(x=>x.quote).join('\n')):''}
        ${impacts?'<h3>关联影响</h3>'+impacts:''}
        <details><summary>手动编辑融合稿</summary><textarea aria-label="融合稿" rows="5"></textarea></details>`;
      const output=q('textarea');
      mountDraft(output);
      buttons.innerHTML='<span class="ai-count" role="status"></span>'+btn('reset','撤销手动编辑')+
        btn('return','不融合')+btn('apply','确认融合',true);
      handlers.return=()=>close();
      // 每次从原文的位置生成候选稿，避免替换文本与另一条原句相同时误改。
      function render(manual=false){
        let before='',after='',candidate='',at=0;
        function fragment(oldText,newText){
          // Compare the body separately so a new summary does not hide a changed deadline.
          const label=text=>text.match(/^\*\*[^*\r\n]+\*\*[：:]/)?.[0]||'';
          const oldLabel=label(oldText),newLabel=label(newText);
          const a=Array.from(oldText.slice(oldLabel.length)),b=Array.from(newText.slice(newLabel.length));
          let left=0,right=0;
          const n=Math.min(a.length,b.length);
          while(left<n&&a[left]===b[left])left++;
          while(right<n-left&&a[a.length-1-right]===b[b.length-1-right])right++;
          const mark=(prefix,chars,tag)=>{
            const heading=styled(prefix,tag,0,oldLabel===newLabel?0:prefix.length);
            const body=chars.join('');
            return heading+styled(body,tag,chars.slice(0,left).join('').length,
              body.length-chars.slice(chars.length-right).join('').length);
          };
          before+=mark(oldLabel,a,'del');
          after+=mark(newLabel,b,'ins');
        }
        const selected=changes.filter(c=>c.selected);
        if(manual)fragment(source,output.value);
        else{
          for(const c of selected){
            const gap=source.slice(at,c.start);
            before+=styled(gap);
            after+=styled(gap);
            fragment(source.slice(c.start,c.end),c.replacement);
            candidate+=gap+c.replacement;
            at=c.end;
          }
          const tail=source.slice(at);
          before+=styled(tail);
          after+=styled(tail);
          output.value=candidate+tail;
        }
        q('[data-before]').innerHTML=before;
        q('[data-after]').innerHTML=after||'（空）';
        for(const box of main.querySelectorAll('[data-change]'))box.disabled=manual;
        q('[data-do=reset]').hidden=!manual;
        const invalid=!output.value.trim()||Array.from(output.value).length>16000;
        q('.ai-count').textContent=invalid?'融合稿须为 1–16000 字':manual?'已手动编辑':'已选 '+selected.length+' / '+changes.length+' 处';
        q('[data-do=apply]').disabled=invalid||output.value===source;
      }
      main.onchange=e=>{
        const box=e.target;
        if(!box.matches('[data-change]'))return;
        const change=changes.find(c=>c.i===+box.dataset.change);
        if(box.checked&&changes.some(c=>c.selected&&change.conflicts(c))){
          box.checked=false;
          message.textContent='条款重叠，请先取消另一处修改。';
          return;
        }
        message.textContent='';
        change.selected=box.checked;
        render();
      };
      output.oninput=()=>render(true);
      handlers.reset=()=>render();
      handlers.apply=async()=>{
        if(q('[data-do=apply]').disabled)return;
        await apply(output.value);
        close();
      };
      render();
    }
    if(mode==='material')entry();
    else {
      main.textContent=mode==='review'?'正在准备优化与审查…':mode==='fusion'?'正在准备融合对比…':'正在准备预览…';
      handlers.preview().catch(e=>{
        if(!dialog.open)return;
        if(!batch)main.textContent='无法开始分析，原文未修改。';
        message.textContent=e.message;
      });
    }
  }
  function bindRestore(button,field,state,onRestore){
    const key=button.dataset.aiRestore;
    button.setAttribute('aria-label','恢复原文');
    button.innerHTML='<svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 4 4 9l5 5M4 9h10a6 6 0 0 1 0 12h-3"/></svg>';
    const tip=document.createElement('div');
    tip.popover='manual';
    tip.className='ai-original';
    tip.id=field.id+'-original';
    tip.setAttribute('role','tooltip');
    tip.innerHTML='<strong>恢复原文</strong><div></div>';
    button.after(tip);
    button.setAttribute('aria-describedby',tip.id);
    let timer;
    function hide(){
      clearTimeout(timer);
      if(tip.matches(':popover-open'))tip.hidePopover();
    }
    function show(){
      clearTimeout(timer);
      const saved=state.get(key);
      if(!saved||field.value!==saved.output)return;
      tip.lastElementChild.textContent=saved.original||'（空标题）';
      const rect=button.getBoundingClientRect();
      const right=Math.max(8,document.documentElement.clientWidth-rect.right);
      tip.style.right=right+'px';
      tip.style.maxWidth=Math.min(420,document.documentElement.clientWidth-right-8)+'px';
      tip.style.bottom=(innerHeight-rect.top)+'px';
      tip.style.maxHeight=Math.min(320,rect.top-8)+'px';
      tip.showPopover();
      tip.scrollTop=0;
    }
    function update(){
      hide();
      button.hidden=field.value!==state.get(key)?.output;
    }
    button.onmouseenter=button.onfocus=show;
    tip.onmouseenter=()=>clearTimeout(timer);
    button.onmouseleave=tip.onmouseleave=()=>{timer=setTimeout(hide,120);};
    button.onblur=hide;
    button.onkeydown=e=>{
      if(e.key==='Escape'&&tip.matches(':popover-open')){
        e.stopPropagation();
        e.preventDefault();
        hide();
      }
    };
    button.onclick=()=>{
      const saved=state.get(key);
      if(!saved||field.value!==saved.output)return;
      state.delete(key);
      field.value=saved.original;
      field.dispatchEvent(new Event('input',{bubbles:true}));
      onRestore?.();
    };
    field.addEventListener('input',update);
    field.closest('.dr-scroll,.scroll,#entry')?.addEventListener('scroll',()=>{
      if(!tip.matches(':popover-open'))return;
      if(document.activeElement===button&&button.getBoundingClientRect().top>72)show();
      else hide();
    });
    update();
    return update;
  }
  return {open,bindRestore};
})();
