'use strict';
const el=id=>document.getElementById(id);
let config, records=[], activeRecord=null, previewText='';
function message(text){el('message').textContent=text;}
async function request(path,body,method){
  const r=await fetch('/api/verification'+path,{method:method||(body?'POST':'GET'),headers:body?{'Content-Type':'application/json'}:{},body:body?JSON.stringify(body):undefined});
  const data=await r.json();
  if(!r.ok)throw new Error(typeof data.detail==='string'?data.detail:JSON.stringify(data.detail||data));
  return data;
}
function input(){return {name:el('batch-name').value,text:el('raw').value,town:el('town').value,country:el('country').value,mapping:Object.fromEntries([...document.querySelectorAll('[data-map]')].filter(s=>s.value).map(s=>[s.dataset.map,s.value]))};}
async function guarded(fn){try{await fn();}catch(e){message(e.message);}}
el('file').onchange=()=>guarded(async()=>{const f=el('file').files[0];if(!f)return;if(f.size>10000000)throw new Error('Maximum file size is 10 MB.');const form=new FormData();form.append('file',f);const r=await fetch('/api/verification/parse-upload',{method:'POST',body:form});const data=await r.json();if(!r.ok)throw new Error(data.detail||'Could not read file');el('raw').value=data.text;el('mapping').replaceChildren();el('import').disabled=true;message(`Loaded ${f.name}. Preview and map its columns before importing.`);});
el('raw').oninput=()=>{el('import').disabled=true;};
el('preview').onclick=()=>guarded(async()=>{
  if(previewText!==el('raw').value){el('mapping').replaceChildren();previewText=el('raw').value;}
  const data=await request('/preview',input());
  if(!el('mapping').children.length){for(const field of Object.keys(config.aliases)){
    const label=document.createElement('label');label.textContent=field;
    const select=document.createElement('select');select.dataset.map=field;
    select.add(new Option('Automatic mapping',''));
    data.columns.forEach(c=>select.add(new Option(c,c)));
    select.onchange=()=>{el('import').disabled=true;message('Mapping changed. Preview again before importing.');};
    label.append(select);el('mapping').append(label);
  }}
  el('preview-result').hidden=false;el('preview-result').textContent=JSON.stringify(data,null,2);el('import').disabled=false;
  message(`Previewed ${data.count} rows. Check company name, website and town before importing.`);
});
el('import').onclick=()=>guarded(async()=>{
  el('import').disabled=true;
  try{const d=await request('/import',input());await batches(d.batch_id);message(`Imported ${d.rows} rows. Verification continues while this page is closed, provided the server stays running.`);}
  finally{el('import').disabled=false;}
});
async function configuration(){config=await request('/configuration');el('connection').textContent=config.companies_house_configured?'API key configured. Registry lookup status is recorded on each lead.':'Not configured. Website checks still work; registry checks will be marked not configured.';}
el('save-key').onclick=()=>guarded(async()=>{await request('/configuration',{key:el('ch-key').value},'PUT');el('ch-key').value='';await configuration();message('Companies House configuration saved.');});
async function batches(selected){const list=await request('/batches');const old=selected||el('batches').value;el('batches').replaceChildren();list.forEach(b=>el('batches').add(new Option(`#${b.id} ${b.name}`,b.id)));if([...el('batches').options].some(o=>o.value===String(old)))el('batches').value=old;if(!list.length){records=[];el('export').disabled=true;el('counts').textContent='No imported batches yet.';el('records').innerHTML='<tr><td colspan="5" class="empty-state">Import a batch above to start website enrichment.</td></tr>';return;}await load();}
async function load(){
  if(!el('batches').value){el('export').disabled=true;return;}
  const data=await request('/batches/'+el('batches').value);records=data.records;
  el('counts').textContent=Object.entries(data.counts).map(([k,v])=>`${k}: ${v}`).join(' · ');
  el('export').disabled=!!(data.counts.pending||data.counts.running);
  const body=el('records');body.replaceChildren();
  for(const r of records){const tr=document.createElement('tr');const f=r.result.fields||{};
    for(const value of [r.id,`${r.identity.company_name||'(no name)'} / ${r.identity.town||'(no town)'}`,r.state+(r.duplicate_of?` → #${r.duplicate_of}`:''),['general_email','company_phone','named_work_email','direct_work_phone'].filter(k=>f[k]).map(k=>`${k}: ${f[k].value}`).join('\n')]){const td=document.createElement('td');td.textContent=value;td.style.whiteSpace='pre-wrap';tr.append(td);}
    const td=document.createElement('td'),button=document.createElement('button');button.textContent='Evidence / review';button.disabled=['pending','running'].includes(r.state);button.onclick=()=>review(r);td.append(button);tr.append(td);body.append(tr);
  }
}
function review(r){activeRecord=r.id;el('review-title').textContent=`#${r.id} ${r.identity.company_name}`;el('review-evidence').textContent=JSON.stringify(r.result,null,2);el('review-identity').value=JSON.stringify(r.identity,null,2);el('review-fields').value=JSON.stringify(r.result.fields||{},null,2);el('review-note').value='';el('duplicate-id').value=r.duplicate_of||'';el('review-error').textContent='';el('review-dialog').showModal();}
document.querySelectorAll('[data-action]').forEach(button=>button.onclick=async()=>{
  const note=el('review-note').value.trim();
  if(note.length<3){el('review-error').textContent='Add a short review note (at least 3 characters) before saving this action.';el('review-note').focus();return;}
  button.disabled=true;
  try{await request(`/records/${activeRecord}/review`,{action:button.dataset.action,note,fields:JSON.parse(el('review-fields').value),identity:JSON.parse(el('review-identity').value),duplicate_of:el('duplicate-id').value?Number(el('duplicate-id').value):null});el('review-dialog').close();await load();message('Review saved.');}
  catch(e){el('review-error').textContent=e.message;}finally{button.disabled=false;}
});
el('close').onclick=()=>el('review-dialog').close();el('refresh').onclick=()=>guarded(()=>batches());el('batches').onchange=()=>guarded(load);
el('export').onclick=()=>guarded(async()=>{const d=await request(`/batches/${el('batches').value}/export`,{});const link=document.createElement('a');link.href=d.download_url;link.textContent='Download XLSX';el('export-result').replaceChildren(link,document.createElement('br'),document.createTextNode('Complete destination: '+d.full_path));message('Workbook created. Research only. Records without verified phone evidence stay in review. Use Exports for screened caller lists.');});
guarded(async()=>{await configuration();await batches();});
setInterval(()=>{if(!document.hidden&&!el('review-dialog').open&&records.some(r=>['pending','running'].includes(r.state)))guarded(load);},4000);
