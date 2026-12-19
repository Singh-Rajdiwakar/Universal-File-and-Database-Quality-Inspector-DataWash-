// The file stays in the browser. Only a single chunk is in flight until the server acknowledges it.
export default function mount({parentElement:root, data:d, setTriggerValue}) {
  const registry=window.__datawashTransfers ??= new Map();
  const el=(tag,cls,text)=>{
    const node=document.createElement(tag);
    if(cls)node.className=cls;
    if(text!==undefined)node.textContent=text;
    return node;
  };
  root.querySelector('.picker')?.remove();
  const panel=el('section','picker'+(d.compact?' compact':''));
  root.append(panel);
  const input=el('input');input.type='file';input.accept=d.extensions.map(x=>'.'+x).join(',');
  input.setAttribute('aria-label', d.compact?'Reference file':'Upload data file');
  input.hidden=true; panel.append(input);
  const area=el('div','drop');panel.append(area);
  const msg=el('div','msg');msg.setAttribute('role','status');panel.append(msg);
  const btn=(label,click,cls='browse')=>{
    const b=el('button',cls,label);b.type='button';b.onclick=click;return b;
  };
  const forget=()=>{
    const active=registry.get(d.slot);
    if(active)clearTimeout(active.expiry);
    registry.delete(d.slot);
  };
  function remove(){forget();setTriggerValue('packet',{clear:true});}
  const showSize=n=>n<1024?n+' B':n<1048576?(n/1024).toFixed(1)+' KB':(n/1048576).toFixed(1)+' MB';
  function status(name,n,size) {
    area.replaceChildren();
    const info=el('div','info');
    info.append(el('strong','',name),el('small','',showSize(n)+(n<size?' of '+showSize(size):'')));
    area.append(info);
    if(n<size) {
      const bar=el('progress');bar.max=size;bar.value=n;
      info.append(bar);
    } else {
      area.append(btn('Replace',()=>input.click(),'link'));
    }
    area.append(btn(n<size?'Cancel':'Remove',remove,'link'));
    area.classList.add('busy');
  }
  function send(active,offset){
    if(registry.get(d.slot)!==active || active.sent===offset)return;
    active.sent=offset;
    clearTimeout(active.expiry);
    active.expiry=setTimeout(()=>{if(registry.get(d.slot)===active)forget();},300000);
    const f=active.file;
    const reader=new FileReader();
    reader.onload=()=>{
      if(registry.get(d.slot)!==active)return;
      setTriggerValue('packet',{id:active.id,name:f.name,size:f.size,offset,
        body:reader.result.slice(reader.result.indexOf(',')+1)});
    };
    reader.onerror=()=>{forget();msg.textContent='Could not read this file. Remove it and try again.';};
    reader.readAsDataURL(f.slice(offset,offset+d.chunk));
  }
  function open(f) {
    if(!f)return;
    if(!f.size||!d.extensions.includes(f.name.split('.').pop().toLowerCase())) {
      msg.textContent=f.size?'Choose one of the supported files.':'This file is empty.';return;
    }
    forget();msg.textContent='';
    const active={file:f,id:crypto.randomUUID(),sent:-1};
    registry.set(d.slot,active);
    status(f.name,0,f.size);send(active,0);
  }
  input.onchange=()=>{open(input.files[0]);input.value='';};
  area.ondragover=e=>{e.preventDefault();area.classList.add('over');};
  area.ondragleave=()=>area.classList.remove('over');
  area.ondrop=e=>{
    e.preventDefault();area.classList.remove('over');
    if(e.dataTransfer.files.length===1)open(e.dataTransfer.files[0]);
    else msg.textContent='Choose one file at a time.';
  };
  if(d.error){forget();msg.append(document.createTextNode(d.error+' '),btn('Dismiss',remove,'link'));}
  if(d.id) {
    status(d.name,d.offset,d.size);
    const active=registry.get(d.slot);
    if(d.offset===d.size) {
      if(active?.id===d.id)forget();
    } else if(active?.id===d.id) {
      send(active,d.offset);
    } else if(!active) {
      msg.textContent='Transfer interrupted. Cancel, then choose the file again.';
    }
  } else if(d.compact) {
    area.append(btn('Browse files',()=>input.click()),el('span','','or drop a file here'));
  } else {
    const icon=el('img');icon.src=d.art;icon.alt='';
    area.append(icon,el('strong','','Drop a file here'),el('span','','Files and archives transfer in chunks on this computer.'));
    area.append(btn('Browse files',()=>input.click()));
  }
}
