/* Research workspace: live dashboard, source library, niche management and exports. */
const wsNum = value => value === null || value === undefined || !Number.isFinite(Number(value)) ? '—' : Number(value).toLocaleString();
const wsDate = value => { if(!value)return 'Not measured';const d=new Date(/[zZ]|[+-]\d\d:\d\d$/.test(value)?value:value+'Z');return isNaN(d.getTime())?'Not measured':d.toLocaleString(); };
const wsText = (id, value) => { const e=document.getElementById(id); if(e)e.textContent=value; };
const wsHtml = (id, value) => { const e=document.getElementById(id); if(e)e.innerHTML=value; };
const wsSafeStatus = s=>String(s||'unknown').toLowerCase().replace(/[^a-z0-9_ -]/g,'').replaceAll(' ','_');
const wsStatus = (s,label)=>'<span class="ws-status '+wsSafeStatus(s)+'">'+esc(label||String(s||'Unknown').replaceAll('_',' '))+'</span>';
const wsLabel = s=>String(s||'Unknown').replaceAll('_',' ').replace(/\b\w/g,x=>x.toUpperCase());
const wsId = x => Number.isInteger(Number(x)) ? Number(x) : 0;
const wsAdapterLabels = {exp:'eXp UK',kw:'Keller Williams UK',hortons:'Hortons',avenue:'The Avenue',tle:'The Letting Experts'};
const wsExportUrl=id=>API.jobExportUrl(id)+'&tier='+encodeURIComponent(document.getElementById('ws-export-tier')?.value||'job');
function updateExportTierLinks(){document.querySelectorAll('#ws-export-jobs a[data-job-id]').forEach(a=>a.href=wsExportUrl(wsId(a.dataset.jobId)));}
const wsMode = j => j.mode==='caller'?'Phone-backed research':j.mode==='qualified'?'Fully enriched':j.mode==='contact_qualified'?'Contact-qualified':j.mode==='research'?'Research only':'Not recorded';
let wsNiches=[], wsSourceRecords=[], wsEditingName=null, wsCanManage=false, wsDashboardBusy=false;
let wsHealthGeneration=0;
function wsProviderHealth(health){
 const generation=++wsHealthGeneration;
 const lead=health?.leadgen, fire=health?.firecrawl;
 const online = x=>x===true||x==='ok'||x==='online'||x==='healthy'||x?.status==='ok'||x?.status==='online'||x?.status==='healthy';
 const lOk=online(lead), fOk=online(fire);
 wsHtml('connection-status','<span class="status-dot '+(lOk?'online':'offline')+'"></span><span>'+esc(lOk?(fOk?'Local services online':fire?'LeadGen online · crawler check needed':'LeadGen online'):'LeadGen unavailable')+'</span>');
 const suffix=fOk?' \u00b7 Firecrawl online':' \u00b7 '+(fire?'Firecrawl unavailable':'Firecrawl status not verified');
 const display=runtime=>{const exact=String(runtime||'').match(/\bv\d+(?:\.\d+)?(?:\.\d+)?\b/i);if(generation===wsHealthGeneration)wsText('ws-version',(exact?'LeadGen '+exact[0]:'LeadGen (version not verified)')+suffix);};
 if(!lOk){wsText('ws-version','Check local services');return;}
 const recorded=health?.runtime_version||lead?.runtime_version;
 if(recorded)display(recorded);else{display('');API.get('/api/health').then(value=>display(value?.runtime_version)).catch(()=>{});}

}
async function wsFallbackOverview(days){
 const results=await Promise.allSettled([API.get('/api/research/niches/metrics'),API.getLeads({page:1,page_size:1,dashboard_tier:'needs_review',research_status:'any'}),API.getJobs(),API.get('/api/research/niches'),API.get('/api/health')]);
 const val=i=>results[i].status==='fulfilled'?results[i].value:null, metrics=val(0), review=val(1),jobs=val(2),niches=val(3),health=val(4);
 if(!metrics&&!jobs&&!health)throw new Error('Local LeadGen API unavailable');
 let totals=null;
 if(metrics){const rows=Object.values(metrics.counts||{}); totals={discovered:rows.reduce((n,r)=>n+(r.saved||0),0),qualified:rows.reduce((n,r)=>n+(r.dashboard_qualified||0),0),agency_qualified:rows.reduce((n,r)=>n+(r.dashboard_agency_qualified||0),0),contact_qualified:rows.reduce((n,r)=>n+(r.contact_qualified_v6||0),0),fully_enriched:rows.reduce((n,r)=>n+(r.dashboard_fully_enriched||0),0),needs_review:review?.total??null};}
 const sources=[];
 if(niches)for(const id of new Set(niches.profiles.flatMap(p=>p.contact_adapters||[])))sources.push({adapter:id,label:wsAdapterLabels[id]||id,enabled:true,status:'not_measured',yield_pct:null});
 return {totals,daily:null,sources,jobs:jobs||[],health:{leadgen:health},tracker_snapshot:niches?.tracker_snapshot,fallback:true};
}
function wsDrawChart(daily,days){
 if(!Array.isArray(daily)||!daily.length){wsHtml('ws-chart','<div class="ws-empty">Daily history is not available from this service yet.<br>Live totals and recent jobs are shown when available.</div>');return;}
 const rows=daily.slice(-Math.max(1,days)), width=620,h=185,x0=42,y0=13,base=150,inner=width-x0-15,step=inner/rows.length,maxValue=Math.max(1,...rows.flatMap(x=>[Number(x.discovered)||0,Number(x.contact_ready)||0])),max=Math.ceil(maxValue/4)*4,labels=[];
 let svg='<svg viewBox="0 0 '+width+' '+h+'" role="img" aria-label="Daily discovered and contact-ready lead counts"><title>Daily discovered and contact-ready lead counts</title>';
 for(let i=0;i<=4;i++){const y=base-(base-y0)*i/4;svg+='<line x1="'+x0+'" y1="'+y+'" x2="'+(width-15)+'" y2="'+y+'" stroke="#e7ebf0"/><text font-size="10" fill="#8a96a4" text-anchor="end" x="'+(x0-7)+'" y="'+(y+3)+'">'+wsNum(Math.round(max*i/4))+'</text>';}
 rows.forEach((r,i)=>{const x=x0+step*i+step/2,bw=Math.min(23,step*.28),a=(Number(r.discovered)||0)/max*(base-y0),b=(Number(r.contact_ready)||0)/max*(base-y0);
 svg+='<rect x="'+(x-bw-2)+'" y="'+(base-a)+'" width="'+bw+'" height="'+a+'" rx="2" fill="#536276"><title>'+esc(r.date)+': '+wsNum(r.discovered)+' discovered</title></rect><rect x="'+(x+2)+'" y="'+(base-b)+'" width="'+bw+'" height="'+b+'" rx="2" fill="#e8b126"><title>'+esc(r.date)+': '+wsNum(r.contact_qualified)+' contact-qualified</title></rect>';
 if(rows.length<=10||i===0||i===rows.length-1||i%5===0){let label=String(r.date||'').slice(5);svg+='<text font-size="10" fill="#8a96a4" text-anchor="middle" x="'+x+'" y="'+(base+18)+'">'+esc(label)+'</text>';}
 });
 wsHtml('ws-chart',svg+'</svg>');
}
function wsDrawFunnel(t){
 if(!t){wsHtml('ws-funnel','<div class="ws-empty">Qualification totals unavailable.</div>');return;}
 const items=[['Discovered',t.discovered,'#536276'],['Qualified (includes agency)',t.qualified,'#e8b126'],['Agency-qualified subset',t.agency_qualified,'#8c75b7'],['Fully enriched',t.fully_enriched,'#209c70'],['Needs review',t.needs_review,'#a3aebd'],...(t.rejected?[['Rejected',t.rejected,'#a04444']]:[])];
 wsHtml('ws-funnel',items.map(([label,value,color])=>'<div class="ws-stage"><div class="ws-stage-label"><span>'+label+'</span><strong>'+wsNum(value)+'</strong></div><div class="ws-pipeline-track"><b style="width:'+Math.max(0,Math.min(100,t.discovered?100*(Number(value)||0)/t.discovered:0))+'%;background:'+color+'"></b></div></div>').join(''));
}
function wsSourceStatus(r){return r.status||((r.enabled===false)?'disabled':(r.last_checked?'checked':'not_measured'));}
function wsTopSources(rows){
 const sorted=[...(rows||[])].sort((a,b)=>(b.yield_pct??-1)-(a.yield_pct??-1)).slice(0,5);
 wsHtml('ws-sources',sorted.length?sorted.map(r=>'<tr><td class="ws-primary-cell"><span class="ws-source-icon">'+esc(String(r.label||r.adapter||'?').charAt(0))+'</span>'+esc(r.label||wsLabel(r.adapter))+'</td><td>'+wsNum(r.eligible)+'</td><td>'+(r.yield_pct==null?'—':wsNum(r.yield_pct)+'%')+'</td><td>'+wsStatus(wsSourceStatus(r),wsLabel(wsSourceStatus(r)))+'</td></tr>').join(''):'<tr><td colspan="4" class="ws-empty">No source metrics have been measured yet.</td></tr>');
}
function wsRecentJobs(jobs){
 wsHtml('ws-recent-jobs',(jobs||[]).length?jobs.slice(0,5).map(j=>'<tr><td class="ws-primary-cell"><a href="#research-jobs" onclick="showView(\'research-jobs\');return false;">'+esc(j.category||j.query||('Batch #'+j.id))+'</a><small>#'+wsId(j.id)+' · '+esc(j.query||'Research batch')+'</small></td><td>'+wsNum(j.leads_found)+'<small>'+esc(wsMode(j))+'</small></td><td>'+wsStatus(j.status,wsLabel(j.status))+'</td></tr>').join(''):'<tr><td colspan="3" class="ws-empty">No jobs yet. Start a research batch.</td></tr>');
}
async function loadDashboard(){
 if(wsDashboardBusy)return;wsDashboardBusy=true;
 const hr=new Date().getHours();wsText('ws-greeting','Good '+(hr<12?'morning':hr<18?'afternoon':'evening')+', '+(typeof wsBranding!=='undefined'?wsBranding.greeting_name:'Dev Riasat')+'.');
 const days=Number(document.getElementById('ws-days')?.value||7);wsText('ws-chart-range','Last '+days+' days');
 try{
 let data;try{data=await API.get('/api/research/v6/overview?days='+days);}catch{data=await wsFallbackOverview(days);}
 const t=data.totals;
 wsText('ws-discovered',wsNum(t?.discovered));wsText('ws-contact',wsNum(t?.qualified));wsText('ws-agency',wsNum(t?.agency_qualified));wsText('ws-full',wsNum(t?.fully_enriched));wsText('ws-review',wsNum(t?.needs_review));wsText('badge-leads',wsNum(t?.discovered));
 const rec=data.tracker_reconciliation||{};wsHtml('ws-tracker-reconciliation','<i data-lucide="database"></i><div><strong>Master tracker sync</strong><p>Synced UK lead rows: '+wsNum(t?.discovered)+'.'+(rec.tracker_rows?' Tracker at last reconciliation: '+wsNum(rec.tracker_rows)+' (checked '+esc(wsDate(rec.checked_at))+').':' No recent tracker reconciliation.')+' New research staging: '+wsNum(t?.staging)+' ('+wsNum(t?.staging_evidence_verified)+' with contact evidence, awaiting tracker acceptance). Old and test rows are archived outside the active list. New candidates enter the master only after tracker reconciliation. Master records with contact evidence: '+wsNum(t?.verified_contact)+'; '+wsNum(t?.verified_full)+' fully verified.</p></div>');
 wsDrawChart(data.daily,days);wsDrawFunnel(t);wsTopSources(data.sources);wsRecentJobs(data.jobs);wsProviderHealth(data.health);
 wsText('ws-data-status',(data.fallback?'Live fallback totals · ':'Live data · ')+new Date().toLocaleTimeString([], {hour:'2-digit',minute:'2-digit'}));
 }catch(e){wsText('ws-data-status','Unable to read local service');wsText('ws-discovered','—');wsText('ws-contact','—');wsText('ws-full','—');wsText('ws-review','—');wsDrawChart(null,days);wsDrawFunnel(null);wsTopSources([]);wsRecentJobs([]);wsProviderHealth({});console.warn(e);}
 finally{wsDashboardBusy=false;if(window.lucide)lucide.createIcons();}
}
function populateCallerJobs(jobs){
 const select=document.getElementById('caller-job'),old=select.value;
 select.replaceChildren(new Option('Choose a completed website batch',''));
 for(const job of jobs.filter(j=>j.mode==='caller'&&j.status==='completed')){
   const option=new Option('#'+job.id+' · '+job.category+' · '+job.leads_found+' at completion · '+job.released+' released',job.id);
   const metrics=job.actor_metrics||{};
   option.dataset.summary=[job.leads_scraped||0,'checked ·',metrics.fetch_failures||0,'retrieval failures ·',job.duplicate_skipped||0,'duplicates skipped ·',String(job.stop_reason||'completed').replaceAll('_',' ')].join(' ');
   select.add(option);
 }
 select.value=old;
 previewCallers();
}
async function previewCallers(){
 const id=document.getElementById('caller-job').value;
 document.getElementById('caller-release').hidden=true;
 document.getElementById('caller-results').value='';
 document.getElementById('caller-confirm').checked=false;
 wsText('caller-diagnostics','');
 if(!id){wsText('caller-preview',document.getElementById('caller-job').options.length>1?'Choose a completed batch to review its results.':'Start an Approved websites batch in Discover Leads to prepare a caller list.');return;}
 wsText('caller-preview','Rechecking evidence and duplicate keys…');
 try{
   const p=await API.get('/api/callers/'+id+'/preview');
   if(id!==document.getElementById('caller-job').value)return;
   const tiers=Object.entries(p.tiers).map(([k,v])=>k.replaceAll('_',' ')+' '+v).join(' · ');
   wsText('caller-preview',p.ready_for_screening+' of '+p.target+' pass research checks · '+p.delivered+' released. '+tiers+(p.tracker_current?' · Tracker snapshot current.':' · Refresh the tracker before release.'));
   const excluded=Object.entries(p.excluded||{}).map(([k,v])=>v+' '+k.replaceAll('_',' ')).join(' · ');
   const summary=document.getElementById('caller-job').selectedOptions[0].dataset.summary;
   wsText('caller-diagnostics',summary+'.'+(excluded?' Reasons for holding saved records include '+excluded+'.':''));
   document.getElementById('caller-release').hidden=!p.ready_for_screening;
   document.getElementById('caller-review').href='/api/callers/'+id+'/review.xlsx';
   document.getElementById('caller-screening').href='/api/callers/'+id+'/screening.csv';
 }catch(e){if(id===document.getElementById('caller-job').value)wsText('caller-preview',e.message);}
}
async function releaseCallers(){
 const id=document.getElementById('caller-job').value,file=document.getElementById('caller-results').files[0];
 if(!id||!file||!document.getElementById('caller-confirm').checked){toast('Select completed screening results and confirm the checks.','warning');return;}
 const form=new FormData();form.append('file',file);form.append('confirmed','true');
 const button=document.getElementById('caller-download');button.disabled=true;
 try{
   const response=await fetch('/api/callers/'+id+'/release',{method:'POST',body:form});
   if(!response.ok){const e=await response.json();throw new Error(e.detail||'Release blocked');}
   const link=document.createElement('a');
   link.href=URL.createObjectURL(await response.blob());link.download='caller_batch_'+id+'.xlsx';link.click();
   setTimeout(()=>URL.revokeObjectURL(link.href),30000);
   toast(response.headers.get('X-Released')+' screened records in this workbook.','success');
   await loadWorkspaceExports();
 }catch(e){toast(e.message,'error');}finally{button.disabled=false;}
}
let ukReport=null,ukPoll=null;
function showUKCoverage(){
 const key=document.getElementById('uk-niche').value;
 const seedLink=document.getElementById('uk-seed-download');if(seedLink){seedLink.hidden=!key;if(key)seedLink.href='/api/uk-research/seeds?niche='+encodeURIComponent(key);}
 const n=key?ukReport.groups[key]:ukReport.total;
 wsText('uk-coverage',n.companies+' companies · '+n.sites+' matched websites · '+n.named+' with named candidates · '+n.both+' with both. '+n.name_only+' have name-only website evidence.');
}
async function loadUKResearch(){
 clearTimeout(ukPoll);
 const button=document.getElementById('uk-refresh'),panel=document.getElementById('uk-results');
 button.disabled=true;
 try{
   const state=await API.get('/api/uk-research/status');
   button.disabled=state.running||!state.available;
   ukReport=state.report;
   panel.hidden=!ukReport.total;
   if(state.running){wsText('uk-summary','Checking Companies House and public website identities. You may leave this page.');ukPoll=setTimeout(loadUKResearch,15000);return;}
   if(panel.hidden){wsText('uk-summary',state.error||'No completed UK matches yet.');return;}
   wsText('uk-summary',(state.error?state.error+' ':'')+'Control snapshot '+ukReport.snapshot+' · Report generated '+new Date(ukReport.at).toLocaleString());
   const select=document.getElementById('uk-niche'),previous=select.value;
   select.replaceChildren(new Option('All UK niches',''),...Object.keys(ukReport.groups).map(k=>new Option(k,k)));
   if(ukReport.groups[previous])select.value=previous;
   showUKCoverage();
 }catch(e){panel.hidden=true;wsText('uk-summary','Open the local workspace on localhost to see UK shortlist results.');}
}
async function refreshUKShortlist(){
 if(!confirm('Refresh the existing local UK shortlist using public website identity checks and the Companies House control snapshot? A new snapshot can require about 3 GB of downloads. No outreach or paid providers.'))return;
 document.getElementById('uk-refresh').disabled=true;
 try{
  const response=await fetch('/api/uk-research/refresh',{method:'POST',headers:{'X-LeadGen':'shortlist'}});
  if(!response.ok)throw new Error('Could not start UK research.');
 }catch(e){toast(e.message,'error');}
 await loadUKResearch();
}
async function loadWorkspaceExports(){
 loadUKResearch();
 try{const jobs=await API.getJobs();populateCallerJobs(jobs);wsHtml('ws-export-jobs',jobs.length?jobs.map(j=>'<tr><td class="ws-primary-cell">#'+wsId(j.id)+' '+esc(j.query||j.category)+'<small>'+esc(j.city||'')+'</small></td><td>'+esc(wsMode(j))+'</td><td>'+wsNum(j.leads_found)+'</td><td>'+wsStatus(j.status,wsLabel(j.status))+'</td><td><div class="ws-actions"><a class="btn btn-sm" download data-job-id="'+wsId(j.id)+'" href="'+wsExportUrl(wsId(j.id))+'">XLSX</a><button class="btn btn-sm" onclick="openJobSpreadsheet('+wsId(j.id)+')">Spreadsheet</button></div></td></tr>').join(''):'<tr><td colspan="5" class="ws-empty">No exportable research batches.</td></tr>');}
 catch(e){wsHtml('ws-export-jobs','<tr><td colspan="5" class="ws-empty">'+esc(e.message)+'</td></tr>');}
}
function renderWorkspaceJobsSummary(jobs){
 const groups=[['Total jobs',jobs.length],['Running / queued',jobs.filter(j=>['running','pending','paused'].includes(j.status)).length],['Completed',jobs.filter(j=>j.status==='completed').length],['Needs attention',jobs.filter(j=>['failed','cancelled'].includes(j.status)).length]];
 wsHtml('ws-jobs-summary',groups.map(([l,n])=>'<div class="ws-summary-tile">'+l+'<strong>'+wsNum(n)+'</strong></div>').join(''));
}
async function loadSourceLibrary(){
 let data,canManage=true;
 try{data=await API.get('/api/research/v6/sources');}catch{
 canManage=false;try{const cfg=await API.get('/api/research/niches');data={sources:[...new Set(cfg.profiles.flatMap(p=>p.contact_adapters||[]))].map(id=>({adapter:id,label:wsAdapterLabels[id]||id,enabled:true,status:'not_measured'})),directory_sources:cfg.profiles.flatMap(p=>(p.sources||[]).map(x=>({...x,niche:p.name})))};}catch(e){wsHtml('ws-library-sources','<tr><td colspan="7" class="ws-empty">'+esc(e.message)+'</td></tr>');data={sources:[],directory_sources:[]};}
 }
 wsSourceRecords=data.sources||[];
 const all=[...wsSourceRecords.map((r,i)=>({...r,_index:i,_manageable:canManage&&!!r.adapter&&r.approved!==false})),...(data.directory_sources||[]).map(r=>({...r,label:r.label||r.name||r.domain||r.url||r.adapter, status:r.status||(r.enabled?'enabled':'disabled')}))];
 wsHtml('ws-library-sources',all.length?all.map(r=>'<tr><td class="ws-primary-cell">'+esc(r.label||wsLabel(r.adapter))+'<small>'+esc(r.niche||r.scope||r.domain||r.url||'Approved public contact adapter')+'</small></td><td>'+wsNum(r.discovered)+'</td><td>'+wsNum(r.eligible)+'</td><td>'+wsNum(r.contact_qualified)+'</td><td>'+(r.yield_pct==null?'—':wsNum(r.yield_pct)+'%')+'</td><td>'+esc(wsDate(r.last_checked))+'</td><td>'+wsStatus(wsSourceStatus(r),wsLabel(wsSourceStatus(r)))+(r._manageable?'<button class="btn btn-sm" style="margin-left:5px" onclick="toggleWorkspaceSource('+r._index+')">'+(r.enabled===false?'Enable':'Disable')+'</button>':'')+'</td></tr>').join(''):'<tr><td colspan="7" class="ws-empty">No source adapters are configured.</td></tr>');
 if(!canManage)wsHtml('ws-source-management-note','Source management is waiting for the updated local management service. The displayed configuration is read-only.');
 else wsHtml('ws-source-management-note',retained?('<strong>'+wsNum(retained.unique_lead_identities)+' leads with retained proof</strong> &middot; '+wsNum(retained.unique_fields)+' source-backed fields &middot; '+wsNum(retained.sources.length)+' source domains. Top retained sources: '+esc(retained.sources.filter(x=>!['linkedin.com','uk.linkedin.com','facebook.com','instagram.com'].includes(x.host)).slice(0,5).map(x=>x.host+' ('+x.records+')').join(', '))+'. Previously researched evidence is separate from live discovery. Only approved adapters can be toggled.'):'Only approved adapters can be toggled. Suggested URLs are disabled until reviewed.');
 const suggestion=document.getElementById('ws-source-suggestion');if(suggestion)suggestion.hidden=!canManage;
 try{const info=await API.get('/api/research/providers');wsHtml('ws-provider-health',(info.providers||[]).map(p=>'<div class="ws-provider"><strong>'+esc(wsLabel(p.id))+'</strong>'+wsStatus(p.enabled?'enabled':'disabled',p.enabled?'Configured':'Not configured')+'<p>'+esc(wsLabel(p.kind))+'</p><p>'+esc((p.capabilities||[]).map(wsLabel).join(', '))+'</p></div>').join('')||'<div class="ws-empty">No provider status available.</div>');}catch(e){wsHtml('ws-provider-health','<div class="ws-empty">Provider status unavailable.</div>');}
 try{const cfg=await API.get('/api/research/niches');const list=document.getElementById('niche-profile-list');if(list)list.replaceChildren(...cfg.profiles.filter(p=>p.enabled!==false).map(p=>{const o=document.createElement('option');o.value=p.name;return o;}));}catch{}
 if(window.lucide)lucide.createIcons();
}
async function toggleWorkspaceSource(i){
 const r=wsSourceRecords[i];if(!r?.adapter)return;const enabled=r.enabled===false;
 if(!confirm((enabled?'Enable':'Disable')+' approved source '+(r.label||r.adapter)+' for future jobs?'))return;
 try{await API.post('/api/research/v6/source-toggle',{adapter:r.adapter,enabled});toast('Source setting updated','success');loadSourceLibrary();}catch(e){toast(e.message,'error');}
}
async function suggestWorkspaceSource(e){
 e.preventDefault();try{await API.post('/api/research/v6/source-suggestion',{niche:document.getElementById('ws-suggest-niche').value.trim(),label:document.getElementById('ws-suggest-label').value.trim(),url:document.getElementById('ws-suggest-url').value.trim()});toast('Source saved as disabled, pending review','success');e.target.reset();loadSourceLibrary();}catch(err){toast(err.message,'error');}
}
async function loadWorkspaceNiches(){
 try{
 const [cfg,result]=await Promise.all([API.get('/api/research/niches'),API.get('/api/research/niches/metrics').catch(()=>({counts:{}}))]);
 wsNiches=cfg.profiles||[];const counts=result.counts||{};
 wsCanManage=await API.get('/api/research/v6/sources').then(()=>true).catch(()=>false);
 wsHtml('ws-niche-grid',wsNiches.map((p,i)=>{const c=counts[p.name]||{},n=p.contact_adapters||[],sources=(p.sources||[]).filter(s=>s.enabled&&s.detail_path).length;return '<article class="ws-card ws-niche-card"><div class="ws-card-head"><div><h3>'+esc(p.name)+'</h3><p>'+esc((p.aliases||[]).slice(0,3).join(', ')||'Configured niche')+'</p></div>'+wsStatus(p.enabled===false?'disabled':'enabled',p.enabled===false?'Disabled':'Enabled')+'</div><p class="ws-small">'+esc(p.phone_policy==='one_attributed'?'One explicitly attributed work phone':'Separate business + decision-maker phones')+'</p><p class="ws-small">'+esc(n.map(a=>wsAdapterLabels[a]||a).join(', ')||sources+' configured directory sources')+'</p><div class="ws-niche-metrics"><div><strong>'+wsNum(c.saved??(result.counts?0:null))+'</strong><small>Saved</small></div><div><strong>'+wsNum(c.dashboard_qualified??(result.counts?0:null))+'</strong><small>Qualified</small></div><div><strong>'+wsNum(c.dashboard_fully_enriched??(result.counts?0:null))+'</strong><small>Full</small></div></div><div class="ws-actions"><button class="btn btn-sm" onclick="editWorkspaceNiche('+i+')">'+(wsCanManage?'Edit profile':'View policy')+'</button>'+(p.enabled===false?'':'<button class="btn btn-sm" onclick="launchWorkspaceNiche('+i+')">Discover</button>')+'</div></article>';}).join('')||'<div class="ws-empty">No niche profiles configured.</div>');
 const t=cfg.tracker_snapshot||{};wsHtml('ws-tracker-info',t.imported_at?'<strong>'+wsNum(t.records_read)+' tracker rows indexed</strong> · '+wsNum(t.exclusion_keys)+' exclusion keys · '+esc(wsDate(t.imported_at)):'No tracker snapshot imported.');
 // Keep the original discover/filter autocomplete in sync, without duplicating the datalist.
 const datalist=document.getElementById('niche-profile-list');if(datalist){datalist.replaceChildren(...wsNiches.filter(p=>p.enabled!==false).map(p=>{const o=document.createElement('option');o.value=p.name;return o;}));}
 }catch(e){wsHtml('ws-niche-grid','<div class="ws-empty">'+esc(e.message)+'</div>');}
 if(window.lucide)lucide.createIcons();
}
function launchWorkspaceNiche(i){const p=wsNiches[i];if(!p||p.enabled===false)return;showView('scraper');fillScrapeForm(p.name,'United Kingdom','United Kingdom');}
function editWorkspaceNiche(i){
 const p=wsNiches[i]||null;wsEditingName=p?.name||null;
 const panel=document.getElementById('ws-niche-editor');panel.hidden=false;
 wsText('ws-niche-edit-title',p?'Edit '+p.name:'New niche');
 const fields={'ws-niche-name':p?.name||'','ws-niche-aliases':(p?.aliases||[]).join(', '),'ws-niche-phone':p?.phone_policy||'dual','ws-niche-adapters':(p?.contact_adapters||[]).join(', ')};
 for(const [id,v] of Object.entries(fields)){const el=document.getElementById(id);el.value=v;el.disabled=!wsCanManage||(id==='ws-niche-name'&&!!p);}
 document.getElementById('ws-niche-enabled').checked=p?.enabled!==false;document.getElementById('ws-niche-enabled').disabled=!wsCanManage;panel.querySelector('button[type=submit]').disabled=!wsCanManage;
 wsText('ws-niche-editor-status',wsCanManage?'Approved adapters only; leave blank for standard research.':'The updated local profile management service is not available yet.');panel.scrollIntoView({behavior:'smooth',block:'start'});
}
async function saveWorkspaceNiche(e){
 e.preventDefault();if(!wsCanManage)return;
 const v=id=>document.getElementById(id).value.trim(),items=id=>v(id).split(',').map(x=>x.trim()).filter(Boolean);
 const payload={name:wsEditingName||v('ws-niche-name'),aliases:items('ws-niche-aliases'),phone_policy:v('ws-niche-phone'),contact_adapters:items('ws-niche-adapters'),enabled:document.getElementById('ws-niche-enabled').checked};
 try{await API.post('/api/research/v6/niche',payload);toast('Niche profile saved','success');document.getElementById('ws-niche-editor').hidden=true;loadWorkspaceNiches();}catch(err){wsText('ws-niche-editor-status',err.message);toast(err.message,'error');}
}
function updatePaidCapVisibility(){const field=document.getElementById('ws-paid-cap-field');if(field)field.hidden=document.getElementById('maps-provider')?.value!=='apify';}
function syncWorkspaceLeadTab(tab){
 const view=tab==='qualification'?'qualification':'leads';
 if(!document.getElementById('view-leads')?.classList.contains('active'))return;
 document.querySelectorAll('.nav-item').forEach(n=>n.classList.toggle('active',n.dataset.view===view));
 currentView=view;localStorage.setItem('leadgen_active_view',view);history.replaceState(null,null,'#'+view);
 wsText('page-title',view==='qualification'?'Qualification':'All Leads');wsText('page-sub',view==='qualification'?'Verify, review and qualify saved records':'Browse and edit lead records');
}

function mountJobInspector(view){
 const card=document.getElementById('active-job-card');if(!card)return;
 let home=document.getElementById('ws-discover-inspector');
 if(!home){home=document.createElement('div');home.id='ws-discover-inspector';card.parentElement.insertBefore(home,card);home.appendChild(card);}
 const dest=view==='research-jobs'?document.getElementById('ws-job-inspector'):view==='scraper'?home:null;
 if(dest&&card.parentElement!==dest)dest.appendChild(card);
}
function renderWorkspaceJobMetrics(job){
 const metric=job.source_metrics||{},sources=metric.source_counts||{},errors=metric.errors||{};
 const actor=job.actor_metrics||{};const actorItems=Object.entries(actor).filter(([k,v])=>k.startsWith('checked:')||k.startsWith('outcome:')||k==='duplicate_queue'||k==='scout_suggestions'||k.startsWith('profile_')||k.startsWith('known_profile_skip:')||k.startsWith('recent_profile_skip:')||k.startsWith('duplicate_contact:')||k.startsWith('source_error:')||k.startsWith('provisional_')||k.startsWith('directory_')||k==='shared_route_conflicts').map(([k,v])=>'<span class="ws-pill">'+esc(k.replace(':',' / ').replaceAll('_',' '))+': '+wsNum(v)+'</span>').join('');
 const items=Object.keys(sources).length?Object.entries(sources).map(([id,n])=>'<span class="ws-pill">'+esc(wsAdapterLabels[id]||wsLabel(id))+': '+wsNum(n)+' discovered'+(errors[id]?' · '+wsNum(errors[id])+' errors':'')+'</span>').join(''):'<span class="ws-small">No per-source metrics reported yet.</span>';
 wsHtml('ws-job-evidence','<div class="ws-job-evidence-title">Batch evidence and outcomes</div><div class="ws-job-metric-grid"><div>Eligible candidates <strong>'+wsNum(job.eligible_candidates)+'</strong></div><div>Duplicates excluded <strong>'+wsNum(job.duplicate_skipped)+'</strong></div><div>Contact-qualified <strong>'+wsNum(job.contact_qualified_count)+'</strong></div><div>Direct phone only <strong>'+wsNum(job.direct_phone_count||0)+'</strong></div><div>Released <strong>'+wsNum(job.released||0)+'</strong></div><div>Agency-qualified <strong>'+wsNum(job.agency_qualified_count)+'</strong></div><div>Fully enriched <strong>'+wsNum(job.qualified_count)+'</strong></div></div><div class="ws-actions">'+items+'</div>'+(actorItems?'<div class="ws-job-evidence-title">Microbatch actor outcomes</div><div class="ws-actions">'+actorItems+'</div>':'')+(job.error_message?'<p class="ws-small">'+esc(job.error_message)+'</p>':''));
}
