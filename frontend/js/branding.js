/* Workspace identity & white-labelling. Branding is stored locally by the server. */
const wsBrandDefaults={display_name:'Muhammad Riasat Ali',greeting_name:'Dev Riasat',role:'Developer / Administrator',workspace_name:'NSOL BPO',app_name:'LeadGen AI',attribution:'by Dev Riasat',accent:'#F4BD28',logo_data:''};
let wsBranding={...wsBrandDefaults},wsDraftLogo='';
const wsBrandFields=['display_name','greeting_name','role','workspace_name','app_name','attribution','accent'];
function wsApplyBranding(b){
 wsBranding={...wsBrandDefaults,...b};
 const obj=wsBranding;
 const get=id=>document.getElementById(id);
 for(const [id,val] of Object.entries({'brand-app-name':obj.app_name,'brand-attribution':obj.attribution,'brand-display-name':obj.display_name,'brand-role':obj.role,'brand-workspace':obj.workspace_name+' Workspace','brand-eyebrow':obj.workspace_name+' / LEAD RESEARCH'})){
  if(get(id))get(id).textContent=val;
 }
 if(get('brand-attribution'))get('brand-attribution').hidden=!obj.attribution;
 if(get('brand-avatar'))get('brand-avatar').textContent=obj.display_name.trim().split(/\s+/).filter(Boolean).slice(0,3).map(x=>x[0]).join('').slice(0,3).toUpperCase();
 const src=obj.logo_data||'/sidebar-mark.svg?v=1';
 if(get('brand-logo'))get('brand-logo').src=src;
 const hr=new Date().getHours();if(get('ws-greeting'))get('ws-greeting').textContent='Good '+(hr<12?'morning':hr<18?'afternoon':'evening')+', '+obj.greeting_name+'.';
 document.title=obj.app_name+' | Business Research';
 const icon=document.querySelector('link[rel="icon"]');if(icon){icon.href=obj.logo_data||'/favicon.svg?v=1';icon.type=obj.logo_data?obj.logo_data.slice(5,obj.logo_data.indexOf(';')):'image/svg+xml';}
 const other=document.querySelector('link[rel="alternate icon"]');if(other)other.href=obj.logo_data||'/favicon.ico?v=1';
 if(/^#[0-9a-f]{6}$/i.test(obj.accent)){const c=obj.accent;const rgb=[1,3,5].map(i=>parseInt(c.slice(i,i+2),16));const light=(rgb[0]*299+rgb[1]*587+rgb[2]*114)/1000;document.documentElement.style.setProperty('--brand-accent',c);document.documentElement.style.setProperty('--brand-on-accent',light>155?'#151b23':'#fff');}
}
function wsPopulateBrandForm(){
 for(const k of wsBrandFields){const input=document.getElementById('brand-form-'+k);if(input)input.value=wsBranding[k]??'';}
 wsDraftLogo=wsBranding.logo_data||'';
 const preview=document.getElementById('brand-logo-preview');if(preview)preview.src=wsDraftLogo||'/sidebar-mark.svg?v=1';
}
async function wsLoadBranding(){
 try{const r=await API.get('/api/research/v6/branding');if(r.branding){wsApplyBranding(r.branding);if(document.getElementById('view-settings')?.classList.contains('active'))wsPopulateBrandForm();}}
 catch(e){wsApplyBranding(wsBrandDefaults);}
}
async function wsBrandLogoChange(input){
 const f=input.files?.[0];if(!f)return;
 if(!['image/png','image/jpeg','image/webp'].includes(f.type)||f.size>1048576){toast('Choose a PNG, JPEG or WebP logo under 1 MB','warning');input.value='';return;}
 const reader=new FileReader();
 reader.onload=()=>{const test=new Image();test.onload=()=>{wsDraftLogo=String(reader.result);document.getElementById('brand-logo-preview').src=wsDraftLogo;};test.onerror=()=>{toast('Invalid image file','error');input.value='';};test.src=String(reader.result);};
 reader.readAsDataURL(f);
}
function wsResetBrandLogo(){wsDraftLogo='';const f=document.getElementById('brand-form-file');if(f)f.value='';const img=document.getElementById('brand-logo-preview');if(img)img.src='/sidebar-mark.svg?v=1';}
async function wsSaveBranding(e){
 e.preventDefault();const status=document.getElementById('brand-save-status');status.textContent='Saving...';
 const data={logo_data:wsDraftLogo};
 for(const k of wsBrandFields)data[k]=document.getElementById('brand-form-'+k).value.trim();
 try{const r=await API.post('/api/research/v6/branding',data);wsApplyBranding(r.branding);wsPopulateBrandForm();status.textContent='Profile & branding saved. Applies throughout the workspace.';toast('Profile and branding saved','success');}
 catch(err){status.textContent=err.message;toast(err.message,'error');}
}
function openWorkspaceProfile(){showView('settings');wsPopulateBrandForm();setTimeout(()=>document.getElementById('profile-branding').scrollIntoView({block:'start',behavior:'smooth'}),100);}
document.addEventListener('DOMContentLoaded',()=>{wsLoadBranding();});
