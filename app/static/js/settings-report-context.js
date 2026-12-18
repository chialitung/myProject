const labels = [
  ['purpose','项目定位与汇报目的',240,'解决什么业务问题、让 CHRO 判断什么。'],
  ['scope','已确认的交付范围',400,'模块或分期范围。不要在这里重复每周进展或甘特日期。'],
  ['focus','长期关注重点',280,'例如近期交付、关键依赖、达到何种情况才需要管理层支持。'],
];
export async function mount(panel, apiContext) {
  const {api,toast,setDirty}=apiContext;
  const endpoint='/reports/context';
  const form=document.createElement('form');
  form.className='card';
  const help=document.createElement('p');
  help.textContent='内容只用于理解项目。下一次生成时可先核对外发范围。请勿填写人员名单、联系方式或敏感内容。';
  form.append(help);
  const fields={};
  for(const [key,name,limit,placeholder] of labels) {
    const box=document.createElement('p'), label=document.createElement('label'), input=document.createElement('textarea');
    input.name=key;input.rows=3;input.maxLength=limit;input.placeholder=placeholder;
    input.style.display='block';input.style.width='100%';
    label.append(name,input);box.append(label);form.append(box);fields[key]=input;
  }
  const save=document.createElement('button');
  save.type='submit';save.className='btn primary';save.textContent='保存背景';
  const refresh=document.createElement('button');
  refresh.type='button';refresh.className='btn';refresh.textContent='重新读取';
  form.append(save,' ',refresh); panel.append(form);
  let saved, dirty=false, busy=false;
  const values=()=>Object.fromEntries(labels.map(([key])=>[key,fields[key].value.trim()]));
  function update() {
    dirty=labels.some(([key])=>fields[key].value.trim()!==saved[key]);
    setDirty(dirty);save.disabled=busy||!dirty;refresh.disabled=busy;
  }
  async function load() {
    const next=await api(endpoint);
    saved=next;
    for(const [key] of labels) fields[key].value=saved[key];
    update();
  }
  await load();
  form.oninput=update;
  refresh.onclick=async()=>{
    if(dirty&&!confirm('重新读取会放弃本页未保存的背景，继续吗？')) return;
    try {await load();} catch(e) {toast(e.message,true);}
  };
  form.onsubmit=async e=>{
    e.preventDefault();if(!dirty||busy)return;
    busy=true; form.setAttribute('aria-busy','true');
    for(const input of Object.values(fields)) input.disabled=true;
    update();
    try {
      saved=await api(endpoint,{body:{revision:saved.revision,...values()}});
      for(const [key] of labels) fields[key].value=saved[key];
      toast('周报背景已保存，尚未向 DeepSeek 发送。');
      if(typeof BroadcastChannel==='function') {
        const channel=new BroadcastChannel('tm-board-deepseek');
        channel.postMessage('report-context');channel.close();
      }
    } catch(err) {toast(err.message,true);}
    finally {
      busy=false;form.removeAttribute('aria-busy');
      for(const input of Object.values(fields)) input.disabled=false;
      update();
    }
  };
  return async()=>{if(!dirty && !busy) await load();};
}
