const labels = [
  ['purpose','项目定位与汇报目的',240,'解决什么业务问题、让 CHRO 判断什么。'],
  ['scope','已确认的交付范围',400,'模块或分期范围。不要在这里重复每周进展或甘特日期。'],
  ['focus','长期关注重点',280,'例如近期交付、关键依赖、达到何种情况才需要管理层支持。'],
];
export async function mount(panel, apiContext) {
  const {api,toast,setDirty}=apiContext;
  const endpoint='/reports/context';
  const form=document.createElement('form');
  form.className='card stack';
  form.id='report-context-form';
  form.autocomplete='off';
  const intro=document.createElement('div');
  intro.className='rc-intro';
  const title=document.createElement('h3');
  title.textContent='背景与汇报重点';
  const help=document.createElement('p');
  help.className='small muted';
  help.textContent='内容只用于理解项目。下一次生成时可先核对外发范围。请勿填写人员名单、联系方式或敏感内容。';
  intro.append(title,help);
  const grid=document.createElement('div');
  grid.className='rc-fields';
  form.append(intro,grid);
  const fields={},counters={};
  for(const [key,name,limit,placeholder] of labels) {
    const row=document.createElement('div');
    row.className='rc-field';
    const head=document.createElement('div');
    head.className='rc-field-head';
    const label=document.createElement('label');
    label.htmlFor='rc-'+key;
    label.textContent=name;
    const count=document.createElement('span');
    count.className='rc-count small muted';
    count.setAttribute('aria-hidden','true');
    const input=document.createElement('textarea');
    input.id='rc-'+key;
    input.name=key;input.rows=3;input.maxLength=limit;input.placeholder=placeholder;
    head.append(label,count);
    row.append(head,input);
    grid.append(row);fields[key]=input;counters[key]=count;
  }
  const status=document.createElement('p');
  status.className='rc-status small';
  status.setAttribute('aria-live','polite');
  const actions=document.createElement('div');
  actions.className='form-actions';
  const start=document.createElement('div');
  start.className='actions-start';
  const end=document.createElement('div');
  end.className='actions-end';
  const refresh=document.createElement('button');
  refresh.type='button';refresh.className='btn ghost';refresh.textContent='重新读取';
  const save=document.createElement('button');
  save.type='submit';save.className='btn primary';save.textContent='保存背景';
  start.append(refresh);end.append(save);actions.append(start,end);
  form.append(status,actions);panel.append(form);
  let saved, dirty=false, busy=false;
  const values=()=>Object.fromEntries(labels.map(([key])=>[key,fields[key].value.trim()]));
  function update() {
    for(const [key,,limit] of labels) counters[key].textContent=`${fields[key].value.length} / ${limit}`;
    dirty=labels.some(([key])=>fields[key].value.trim()!==saved[key]);
    setDirty(dirty);save.disabled=busy||!dirty;refresh.disabled=busy;
  }
  function feedback(text='',tone='') {
    status.textContent=text;
    status.dataset.tone=tone;
  }
  async function load() {
    const next=await api(endpoint);
    saved=next;
    for(const [key] of labels) fields[key].value=saved[key];
    update();
  }
  await load();
  form.oninput=()=>{feedback();update();};
  refresh.onclick=async()=>{
    if(dirty&&!await BoardOverlay.confirm({
      title:'重新读取周报背景？', message:'重新读取会放弃本页未保存的背景，继续吗？',
      confirmText:'放弃并重新读取', danger:true, className:'mp-confirm', parent:panel
    })) return;
    busy=true;update();
    try {await load();feedback('已重新读取最新周报背景。','ok');}
    catch(e) {feedback(e.message,'error');toast(e.message,true);}
    finally {busy=false;update();}
  };
  form.onsubmit=async e=>{
    e.preventDefault();if(!dirty||busy)return;
    busy=true;form.setAttribute('aria-busy','true');feedback('正在保存…');
    for(const input of Object.values(fields)) input.disabled=true;
    update();
    try {
      saved=await api(endpoint,{body:{revision:saved.revision,...values()}});
      for(const [key] of labels) fields[key].value=saved[key];
      const message='周报背景已保存，尚未向 DeepSeek 发送。';
      feedback(message,'ok');
      toast(message);
      if(typeof BroadcastChannel==='function') {
        const channel=new BroadcastChannel('tm-board-deepseek');
        channel.postMessage('report-context');channel.close();
      }
    } catch(err) {feedback(err.message,'error');toast(err.message,true);}
    finally {
      busy=false;form.removeAttribute('aria-busy');
      for(const input of Object.values(fields)) input.disabled=false;
      update();
    }
  };
  return async()=>{if(!dirty && !busy) await load();};
}
