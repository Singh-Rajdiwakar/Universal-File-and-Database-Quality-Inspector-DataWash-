// All inputs are data, never markup. The physical scroll rail spans the entire result set.
export default function mount({parentElement: root, data}) {
  const {names, ids, flags, rows} = data;
  const el = (tag, cls, content) => {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (content !== undefined) e.textContent = content;
    return e;
  };
  const button = (label, action, cls, title) => {
    const e = el('button', cls, label);
    e.type = 'button';
    e.onclick = action;
    if (title) { e.title = title; e.setAttribute('aria-label', title); }
    return e;
  };
  const fmt = n => n.toLocaleString('en-US');
  let mode = 0, sortCol = -1, direction = 1, selected = -1, timer;
  let visible = [], start = -1, tick = 0;
  const step = 49, count = rows.length;
  const totalBad = flags.filter(Boolean).length;
  const box = el('section', 'records');
  root.querySelector('.records')?.remove();
  root.append(box);
  const bar = el('div', 'toolbar');
  const h = el('h2', '', 'Records');
  h.append(el('span', 'counter', fmt(count)));
  const filters = el('div','filters');
  const groups = ['All', 'Clean', 'Flagged'].map((label, i) => {
    const b = button(label, () => {mode=i; filter();});
    b.append(el('span', '', fmt([count, count-totalBad,totalBad][i])));
    filters.append(b);
    return b;
  });
  const search = el('input','search');
  search.type='search'; search.placeholder='Search all fields';
  search.setAttribute('aria-label','Search all fields');
  search.oninput=()=>{clearTimeout(timer); timer=setTimeout(filter,160);};
  bar.append(h, filters, search);
  const rail = el('div','rail');
  rail.tabIndex=0; rail.setAttribute('role','table'); rail.setAttribute('aria-label','Dataset');
  const header = el('div','line head');
  header.setAttribute('role','row');
  const widths = names.map((name,i)=>{
    let n=name.length+2;
    for(let j=0;j<Math.min(25,count);j++)n=Math.max(n,rows[j][i].length);
    return 'minmax('+Math.min(285,Math.max(116,8*n+38))+'px,1fr)';
  });
  const layout='85px '+widths.join(' ')+' 128px';
  const minWidth = 213 + widths.reduce((a,b)=>a+parseInt(b.slice(7)),0);
  box.style.setProperty('--cols', layout);
  box.style.setProperty('--width',minWidth+'px');
  const headers=['Row', ...names, 'Status'].map((name,i)=>{
    const t=button(name,()=>{
      if(sortCol===i && direction===-1) {sortCol=-1; direction=1;}
      else {direction=sortCol===i?-1:1; sortCol=i;}
      filter();
    },'label');
    t.title='Sort by '+name; header.append(t);
    return t;
  });
  const body = el('div','body');
  rail.append(header,body);
  const foot=el('div','foot');
  const range=el('span','pos');
  const controls=el('form','nav');
  const field=el('input','jump');
  field.type='number'; field.min=1; field.step=1; field.required=true;
  field.setAttribute('aria-label','Go to position'); field.placeholder='Row';
  const go = n=>{
    selected=visible[Math.max(0,Math.min(n,visible.length-1))];
    rail.scrollTop=Math.max(0,n)*step;
    start=-1; render();
  };
  const first=button('First',()=>go(0),'go','First row');
  const last=button('Last',()=>go(visible.length-1),'go','Last row');
  const submit=button('Go',null,'go','Go to row'); submit.type='submit';
  controls.append(first,field,submit,last);
  controls.onsubmit=e=>{e.preventDefault(); go(Number(field.value)-1);};
  foot.append(range,controls);
  const detail=el('div','detail'); detail.hidden=true;
  box.append(bar,rail,foot,detail);

  function expand(i){
    detail.replaceChildren();
    const top=el('div','detailtop','Source row '+fmt(ids[i]));
    top.append(button('Close',()=>{detail.hidden=true;detail.replaceChildren();},'go'));
    const values=el('dl');
    names.forEach((name,k)=>values.append(el('dt','',name),el('dd','',rows[i][k]||'—')));
    detail.append(top,values); detail.hidden=false;
    detail.scrollIntoView({block:'nearest'});
  }
  const tags = {'Duplicate rows':['Duplicate','lilac'],'Missing values':['Missing','yellow'],
    'Invalid dates':['Invalid date','red'],'Key conflicts':['Key conflict','red'],
    'Type errors':['Type error','red'],'Outliers':['Outlier','yellow']};
  function render(){
    const n = visible.length;
    const from = Math.floor(rail.scrollTop/step);
    const last = Math.min(n, Math.ceil((rail.scrollTop+rail.clientHeight-header.offsetHeight)/step));
    range.textContent=n ? fmt(from+1)+' – '+fmt(last)+' of '+fmt(n)+' rows' : 'No matching records';
    if(from===start) return;
    start=from;
    const frag=document.createDocumentFragment();
    if(!n) frag.append(el('div','zero','No records match this filter.'));
    for(let j=Math.max(0,from-4); j<Math.min(n,last+6); j++){
      const i=visible[j], row=el('div','line item'+(i===selected?' active':''));
      row.style.top=(j*step)+'px';
      row.onclick=()=>expand(i);
      row.setAttribute('role','row');row.setAttribute('aria-rowindex',j+2);
      row.append(button(fmt(ids[i]), null,'id','View source row '+ids[i]));
      for(let c=0;c<names.length;c++){
        const value=rows[i][c];
        const cell=el('span',value?'val':'val empty',value||'—');
        cell.setAttribute('role','cell');row.append(cell);
      }
      const [label,tone]=tags[flags[i]] || ['Clean','green'];
      const end=el('div','state');end.append(el('span',tone,label)); row.append(end);
      frag.append(row);
    }
    body.replaceChildren(frag);
  }
  const collator=new Intl.Collator(undefined,{numeric:true,sensitivity:'base'});
  function filter(){
    const q=search.value.trim().toLocaleLowerCase();
    groups.forEach((v,i)=>v.setAttribute('aria-pressed',String(mode===i)));
    headers.forEach((v,i)=>v.dataset.dir=(i===sortCol?(direction===1?' ↑':' ↓'):''));
    selected=-1;detail.hidden=true;detail.replaceChildren();
    visible=[];
    for(let i=0;i<count;i++){
      if(mode===1 && flags[i] || mode===2 && !flags[i])continue;
      if(q && !rows[i].some(v=>v.toLocaleLowerCase().includes(q)))continue;
      visible.push(i);
    }
    if(sortCol>=0) {
      const value=i=>sortCol>names.length ? flags[i] : rows[i][sortCol-1];
      visible.sort((a,b)=>direction*(sortCol===0 ? ids[a]-ids[b] : collator.compare(value(a),value(b))));
    }
    const n=visible.length;
    field.max=n;field.value='';
    first.disabled=last.disabled=field.disabled=submit.disabled=!n;
    body.style.height=Math.max(n*step,75)+'px';
    rail.setAttribute('aria-rowcount',n+1);
    rail.scrollTop=0; start=-1; render();
  }
  filter();
  rail.onscroll=()=>{cancelAnimationFrame(tick);tick=requestAnimationFrame(render);};
  const observer=new ResizeObserver(()=>{start=-1;render();});
  observer.observe(rail);
  return ()=>{observer.disconnect();cancelAnimationFrame(tick);clearTimeout(timer);box.remove();};
}
