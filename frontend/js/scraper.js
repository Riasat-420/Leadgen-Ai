/* scraper.js — Scraper controls, job monitoring, quick targets for all platforms */

let _activeJobId   = null;
let _pollInterval  = null;

// ── Platform icons (Lucide icon names) ────────────────────
const PLATFORM_ICONS = {
  google_maps: 'map-pin',
  upwork:      'briefcase',
  freelancer:  'code-2',
  linkedin:    'linkedin',
  fiverr:      'layers',
};

const PLATFORM_COLORS = {
  google_maps: 'var(--primary)',
  upwork:      'var(--green)',
  freelancer:  '#FF9119',
  linkedin:    'var(--cyan)',
  fiverr:      '#1DBF73',
};

// ── Load scraper view ─────────────────────────────────────
async function loadScraper() {
  setupDiscoverView();
  updateDiscoverSummary();
  const badge=document.getElementById("badge-leads");
  if(badge && (!badge.textContent || badge.textContent==="0")) badge.textContent="...";
  API.getLeads({scope:"master",page:1,page_size:1,research_status:"any"}).then(data=>{if(badge&&Number.isFinite(Number(data.total)))badge.textContent=Number(data.total).toLocaleString()}).catch(()=>{if(badge&&badge.textContent==="...")badge.textContent="-"})
  loadQuickTargets();
  loadJobs();
  loadNicheProfiles();
}

async function loadQuickTargets() {
  const el = document.getElementById('quick-targets');

  try {
    const targets = (await API.getTargets()).filter(t => !t.platform || t.platform === 'google_maps');

    // Group by platform
    const groups = {};
    for (const t of targets) {
      const p = t.platform || 'google_maps';
      if (!groups[p]) groups[p] = [];
      groups[p].push(t);
    }

    const platformLabels = {
      google_maps: 'Google Maps',
      upwork:      'Upwork',
      freelancer:  'Freelancer',
      linkedin:    'LinkedIn',
      fiverr:      'Fiverr',
    };

    let html = '';
    for (const [platform, items] of Object.entries(groups)) {
      const color = PLATFORM_COLORS[platform] || 'var(--text-2)';
      const icon  = PLATFORM_ICONS[platform] || 'search';
      html += `
        <div class="platform-group">
          <div class="platform-group-label" style="color:${color}">
            <i data-lucide="${icon}"></i>
            ${platformLabels[platform] || platform}
          </div>
          <div class="platform-targets">
            ${items.map(t => {
              const isGoogleMaps = platform === 'google_maps';
              const label = t.label || (isGoogleMaps ? `${t.category} — ${t.city}` : t.keyword);
              const onclickAttr = isGoogleMaps
                ? `onclick="fillScrapeForm('${esc(t.category)}','${esc(t.city)}','${esc(t.country || '')}')"`
                : `onclick="fillPlatformForm('${esc(platform)}','${esc(t.keyword || '')}')"`;
              return `
                <button class="quick-target-btn" ${onclickAttr}>
                  <i data-lucide="${icon}" style="color:${color};width:14px;height:14px;flex-shrink:0"></i>
                  <span style="font-size:12px;font-weight:500">${esc(label)}</span>
                </button>`;
            }).join('')}
          </div>
        </div>`;
    }

    el.innerHTML = html;
    if (window.lucide) lucide.createIcons();

  } catch {
    el.innerHTML = '<div class="empty-state" style="padding:8px">Could not load targets</div>';
  }
}

async function loadNicheProfiles() {
  try {
    const data = await API.get('/api/research/niches');
    const list = document.getElementById('niche-profile-list');
    if (list) list.replaceChildren(...data.profiles.filter(x=>x.enabled!==false).map(x=>{const opt=document.createElement('option'); opt.value=x.name; return opt;}));
    const input = document.getElementById('scrape-category');
    const status = document.getElementById('niche-profile-status');
    const showPolicy=()=>{
      if(!status||!input)return;
      const label=input.value.trim().toLowerCase();
      const policy=data.profiles.find(x=>x.name.toLowerCase()===label||(x.aliases||[]).some(a=>a.toLowerCase()===label));
      discoverProfileChanged(policy,data.tracker_snapshot);
      const sources=(policy?.sources||[]).filter(x=>x.enabled&&x.detail_path).length+(policy?.contact_adapters||[]).length;
      status.textContent=(policy?.phone_policy==='one_attributed'?'One separately attributed work phone allowed':'Strict separate business + decision-maker phones')+' • '+sources+' enabled directory adapters • Free-first';
    };
    if(input)input.oninput=showPolicy;
    showPolicy();
    const snapshot=document.getElementById('niche-tracker-snapshot');
    if(snapshot)snapshot.textContent=data.tracker_snapshot?.imported_at?'Local tracker snapshot: '+new Date(data.tracker_snapshot.imported_at).toLocaleString()+' • '+data.tracker_snapshot.records_read+' rows':'No dated tracker snapshot imported; upload the latest workbook for master dedupe.';
    const metrics=document.getElementById('v5-niche-metrics');
    if(metrics&&!metrics.hidden){
      const data=await API.get('/api/research/niches/metrics');
      const groups=Object.entries(data.counts||{}).sort((a,b)=>a[0].localeCompare(b[0]));
      metrics.textContent=['V6 qualification coverage (saved / contact-qualified / fully enriched / checked):',...groups.map(([name,v])=>name+': '+v.saved+' / '+(v.contact_qualified_v6||0)+' / '+(v.qualified_v5||0)+' / '+(v.checked_v6||0)),'Cache hits: '+(data.cache?.hits||0)+' • Paid research: off by default'].join('\n');
    }
  } catch(error) { console.warn('Niche profile metadata unavailable',error); }
}

// ── Fill form helpers ─────────────────────────────────────
function fillScrapeForm(category, city, country) {
  document.getElementById('scrape-category').value = category;
  document.getElementById('scrape-city').value     = city;
  document.getElementById('scrape-country').value  = country;
  // Switch to Google Maps tab
  showScrapeTab('google_maps');
  document.getElementById('scrape-category')?.dispatchEvent(new Event('input',{bubbles:true}));
  updateDiscoverSummary();
}

function showScrapeTab() { document.getElementById('gm-form')?.style.removeProperty('display'); }

async function startScrape() {
  const category   = document.getElementById('scrape-category').value.trim();
  const keywords   = document.getElementById('scrape-keywords').value.trim();
  const city       = document.getElementById('scrape-city').value.trim();
  const country    = document.getElementById('scrape-country').value.trim() || 'Unknown';
  const maxResults = parseInt(document.getElementById('scrape-max').value) || 150;

  if (!category || !city) {
    toast('Enter both category and city', 'warning');
    return;
  }

  const btn = document.getElementById('scrape-btn');
  btn.disabled = true;
  btn.innerHTML = '<i data-lucide="loader" style="width:14px;height:14px;display:inline-block;vertical-align:middle;animation:spin 1s infinite linear;"></i> Starting...';
  if (window.lucide) lucide.createIcons();

  try {
    const provider = document.getElementById('maps-provider').value;
    const mode = document.getElementById('maps-mode')?.value || 'qualified';
    if(mode==='contact_qualified' && !['auto','contact_first','hybrid'].includes(provider))throw new Error('Choose V6 contact-first or Auto for contact-qualified mode');
    if (maxResults < 1 || maxResults > 200) throw new Error('Choose 1 to 200 results');
    if(provider==='hybrid'&&maxResults>100)throw new Error('Hybrid pilot supports up to 100 leads.');
    if (provider === 'apify' && maxResults > 100) throw new Error('Apify supports up to 100 results per run');
    const max_charge_usd=provider==='apify'?Number(document.getElementById('ws-paid-cap')?.value):undefined;
    if(provider==='apify'&&(!Number.isFinite(max_charge_usd)||max_charge_usd<=0))throw new Error('Enter a positive maximum USD spend for Apify.');
    const allow_paid=provider==='apify'&&confirm('Approve this paid Apify research run with a maximum spend of $'+max_charge_usd.toFixed(2)+' USD?');
    if(provider==='apify'&&!allow_paid)return;
    let res;
    if(provider==='approved_websites'){
      const file=document.getElementById('caller-seeds').files[0];
      if(!file||!document.getElementById('caller-approved').checked)throw new Error('Choose an authorised website CSV and confirm permission.');
      if(!/^(uk|united kingdom|gb)$/i.test(country)||!/^(uk|united kingdom|gb|nationwide)$/i.test(city)||keywords)throw new Error('Website batches use the UK-wide input list. Select UK and clear optional keywords.');
      const form=new FormData();
      form.append('category',category);form.append('file',file);form.append('limit',maxResults);form.append('approved','true');
      const response=await fetch('/api/callers/start',{method:'POST',body:form});
      res=await response.json();
      if(!response.ok)throw new Error(typeof res.detail==='string'?res.detail:'Unable to start the website batch.');
      document.getElementById('caller-approved').checked=false;
    }else res = await API.startScrape({ category, keywords, city, country, max_results: maxResults, provider, mode, allow_paid, ...(provider==='apify'?{max_charge_usd}:{}) });
    _activeJobId = res.job_id;
    const qStr = keywords ? `${category} ${keywords} in ${city}` : `${category} in ${city}`;
    toast(`${res.mode === 'qualified' ? 'Qualified batch' : 'Research batch'} started for "${qStr}"`, 'success');
    showActiveJob(res.job_id, qStr, 'google_maps');
    startPolling(res.job_id);
  } catch (e) {
    toast(e.message, 'error');
  } finally {
    btn.disabled = false;
    btn.innerHTML = '<i data-lucide="play" style="width:14px;height:14px;vertical-align:middle;margin-right:4px;"></i> Start research';
    if (window.lucide) lucide.createIcons();
  }
}

// ── Start Platform scrape ─────────────────────────────────
function showActiveJob(jobId, query, platform) {
  document.getElementById('job-idle-view').style.display = 'none';
  document.getElementById('job-active-view').style.display = 'flex';

  document.getElementById('job-details').textContent = `Job #${jobId} — "${query}"`;
  document.getElementById('job-status-badge').textContent = 'Running';
  document.getElementById('job-status-badge').className = 'job-status-badge running';
  document.getElementById('progress-bar').style.width = '0%';
  document.getElementById('progress-pct').textContent = '0%';
  const platformLabels = {
    google_maps: 'Reading public sources...',
    upwork:      'Scanning Upwork jobs...',
    freelancer:  'Scanning Freelancer projects...',
    linkedin:    'Scanning LinkedIn companies...',
    fiverr:      'Scanning Fiverr gigs...',
  };
  document.getElementById('progress-text').textContent = platformLabels[platform] || 'Scraping...';
  document.getElementById('job-found').textContent = '0';
  document.getElementById('job-scanned').textContent = '0';
}

function updateJobUI(job) {
  document.getElementById('job-idle-view').style.display = 'none';
  document.getElementById('job-active-view').style.display = 'flex';

  if(typeof renderWorkspaceJobMetrics==='function')renderWorkspaceJobMetrics(job);
  const pct = Math.round(job.progress || 0);
  document.getElementById('progress-bar').style.width = pct + '%';
  document.getElementById('progress-pct').textContent = pct + '%';
  document.getElementById('job-found').textContent = job.leads_found || 0;
  document.getElementById('job-scanned').textContent = job.leads_scraped || 0;

  const badge = document.getElementById('job-status-badge');
  badge.textContent = job.status.charAt(0).toUpperCase() + job.status.slice(1);
  badge.className = `job-status-badge ${job.status}`;

  const controls = document.getElementById('job-controls');
  if (controls) {
    controls.innerHTML = `
      ${job.controls?.can_pause ? `<button class="btn btn-sm" onclick="controlJob(${job.id}, 'pause')"><i data-lucide="pause"></i> Pause</button>` : ''}
      ${job.status === 'paused' ? `<button class="btn btn-sm" onclick="controlJob(${job.id}, 'resume')"><i data-lucide="play"></i> Resume</button>` : ''}
      ${['running','paused','pending'].includes(job.status) ? `<button class="btn btn-sm" onclick="controlJob(${job.id}, 'cancel')" style="color:var(--amber)"><i data-lucide="square"></i> Cancel</button>` : ''}
      <a class="btn btn-sm" href="${API.jobExportUrl(job.id)}" download><i data-lucide="download"></i> Research XLSX</a>`;
    if (window.lucide) lucide.createIcons();
  }

  if(job.status==='running'||job.status==='paused'||job.status==='pending')document.getElementById('progress-text').textContent='Research progress: '+(job.eligible_candidates??job.leads_scraped??0)+' candidates; '+(job.contact_qualified_count??0)+' contact-qualified; '+(job.agency_qualified_count??0)+' agency-qualified; '+(job.qualified_count??0)+' fully enriched';
  if(job.provider==='hybrid'&&['running','paused','pending'].includes(job.status)&&job.profiles_seen!=null){
    const a=job.actor_metrics||{};document.getElementById('progress-text').textContent='Discovery: '+(job.profiles_examined||0)+'/'+job.profiles_seen+' profiles checked or skipped; '+(job.duplicate_skipped||0)+' known duplicates; '+(a.provisional_prepared||0)+' provisionally researched; '+(job.contact_qualified_count||0)+' verified and saved';
  }
  if(job.mode==='caller')document.getElementById('progress-text').textContent=job.leads_scraped+' checked · '+job.leads_found+' / '+job.limit+' ready for screening · '+job.released+' released';
  if(job.status==='cancelled'){document.getElementById('progress-text').textContent='Job cancelled; saved results retained.';stopPolling();return;}
  if (job.status === 'completed') {
    document.getElementById('progress-text').textContent = job.mode==='caller' ? (job.error_message||job.leads_found+' ready for screening. Open Exports to review.') : job.qualified_count == null
      ? `Complete — ${job.leads_found} leads found`
      : `Complete - ${job.leads_found} target leads; ${job.contact_qualified_count ?? job.qualified_count} contact-qualified, ${job.agency_qualified_count ?? 0} agency-qualified, ${job.qualified_count} fully enriched`;
    document.getElementById('progress-bar').style.width = '100%';
    document.getElementById('progress-pct').textContent = '100%';
    toast(job.mode==='caller'?job.leads_found+' ready for screening':`Research complete — ${job.leads_found} found`, 'success');
    stopPolling();
    loadJobs();
  } else if (job.status === 'failed') {
    document.getElementById('progress-text').textContent = `Failed: ${job.error_message || 'Unknown error'}`;
    toast('Scrape job failed', 'error');
    stopPolling();
    loadJobs();
  }
}

// ── Polling ───────────────────────────────────────────────
function startPolling(jobId) {
  stopPolling();
  _pollInterval = setInterval(async () => {
    try {
      const job = await API.scrapeStatus(jobId);
      updateJobUI(job);
    } catch (e) {
      console.error('Poll error:', e);
    }
  }, 3000);
}

// ── Job history table ─────────────────────────────────────
async function loadJobs() {
  const tbody = document.getElementById('jobs-tbody');
  try {
    const jobs = await API.getJobs();
    if(typeof renderWorkspaceJobsSummary==='function')renderWorkspaceJobsSummary(jobs||[]);
    if(['scraper','research-jobs'].includes(currentView)&&!_activeJobId){const active=(jobs||[]).find(j=>['running','paused','pending'].includes(j.status));if(active){_activeJobId=active.id;showActiveJob(active.id,active.query,'google_maps');updateJobUI(active);if(active.status!=='paused')startPolling(active.id);}}

    if (!jobs || jobs.length === 0) {
      tbody.innerHTML = '<tr><td colspan="7" class="empty-state">No scrape jobs yet</td></tr>';
      return;
    }

    tbody.innerHTML = jobs.map(job => {
      const pct = Math.round(job.progress || 0);
      return `
        <tr style="cursor:pointer" onclick="resumeJobView(${job.id})">
          <td style="color:var(--text-3)">#${job.id}</td>
          <td>
            <div style="font-size:13px;font-weight:600;color:var(--text)">${esc(job.query)}</div>
            <div style="font-size:11px;color:var(--text-3)">${esc(job.city || 'Remote')}, ${esc(job.country || 'Global')}</div>
          </td>
          <td>${jobStatusBadge(job.status)}</td>
          <td><strong style="color:var(--text)">${job.leads_found || 0}</strong> <span style="color:var(--text-3)">new</span></td>
          <td>
            <div style="display:flex;align-items:center;gap:8px">
              <div style="flex:1;height:4px;background:var(--surface-2);border-radius:2px;overflow:hidden">
                <div style="height:100%;width:${pct}%;background:linear-gradient(90deg,var(--primary),var(--cyan));border-radius:2px"></div>
              </div>
              <span style="font-size:11px;color:var(--text-3)">${pct}%</span>
            </div>
          </td>
          <td style="font-size:12px;color:var(--text-3)">${timeAgo(job.started_at || job.created_at)}</td>
          <td>
            <div class="action-group" onclick="event.stopPropagation()">
              ${job.controls?.can_pause ? `<button class="btn btn-sm" onclick="controlJob(${job.id}, 'pause')">Pause</button>` : ''}
              ${job.status === 'paused' ? `<button class="btn btn-sm" onclick="controlJob(${job.id}, 'resume')">Resume</button>` : ''}
              ${['running','paused','pending'].includes(job.status) ? `<button class="btn btn-sm" onclick="controlJob(${job.id}, 'cancel')" style="color:var(--amber)">Cancel</button>` : ''}
              <a class="btn btn-sm" href="${API.jobExportUrl(job.id)}" download>Research XLSX</a>
              <button class="btn btn-sm" onclick="openJobSpreadsheet(${job.id})">Spreadsheet</button>
              <button class="btn btn-sm" onclick="researchBatchDeeply(${job.id})">Deep research</button>
              ${job.status !== 'running' && job.status !== 'paused' && job.status !== 'pending' ? `<button class="btn btn-sm" onclick="controlJob(${job.id}, 'delete')" style="color:var(--red)">Delete</button>` : ''}
            </div>
          </td>
        </tr>`;
    }).join('');
    if (window.lucide) lucide.createIcons();
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="7" class="empty-state">Error: ${esc(e.message)}</td></tr>`;
  }
}

async function researchBatchDeeply(jobId) {
  if (!confirm(`Re-run public research for every lead in batch #${jobId}? This uses free public sources only.`)) return;
  try {
    await API.researchBatch(jobId);
    toast(`Deep research started for batch #${jobId}`, 'success');
    loadJobs();
  } catch (error) {
    toast(error.message || 'Could not start batch research', 'error');
  }
}

function jobStatusBadge(status) {
  return `<span class="job-status-badge ${status}">${status}</span>`;
}

async function controlJob(jobId, action) {
  if (action === 'delete' && !confirm(`Delete job #${jobId} and leads assigned to it?`)) return;
  if (action === 'cancel' && !confirm(`Cancel job #${jobId}?`)) return;
  try {
    if (action === 'pause') await API.pauseJob(jobId);
    if (action === 'resume') await API.resumeJob(jobId);
    if (action === 'cancel') await API.cancelJob(jobId);
    if (action === 'delete') await API.deleteJob(jobId);
    const labels = { pause: 'paused', resume: 'resumed', cancel: 'cancelled', delete: 'deleted' };
    toast(`Job #${jobId} ${labels[action] || action}`, 'success');
    loadJobs();
    if(_activeJobId===jobId){const job=await API.scrapeStatus(jobId);updateJobUI(job);if(action==='resume')startPolling(jobId);}
  } catch (e) { toast(e.message, 'error'); }
}

async function resumeJobView(jobId) {
  if(!['scraper','research-jobs'].includes(currentView))showView('research-jobs');
  _activeJobId=jobId;
  const job = await API.scrapeStatus(jobId);
  if (job.status === 'running') {
    showActiveJob(jobId, job.query, 'google_maps');
    startPolling(jobId);
    updateJobUI(job);
  } else {
    document.getElementById('job-idle-view').style.display = 'none';
    document.getElementById('job-active-view').style.display = 'flex';
    document.getElementById('job-details').textContent = `Job #${jobId} — "${job.query}"`;
    updateJobUI(job);
  }
}

function stopPolling() {
  if (_pollInterval) { clearInterval(_pollInterval); _pollInterval = null; }
}

async function uploadTrackerExclusions(input) {
  const file=input.files?.[0]; if (!file) return;
  const status=document.getElementById('tracker-exclusions-status');
  input.disabled=true; status.textContent='Reading tracker...';
  try {
    const body=new FormData(); body.append('file',file);
    const response=await fetch(API.BASE+'/api/research/tracker-exclusions',{method:'POST',body});
    const result=await response.json();
    if (!response.ok) throw new Error(result.detail || 'Tracker import failed');
    status.textContent=result.records_read+' tracker rows indexed for duplicate prevention.';
    toast('Tracker duplicate exclusions updated', 'success');
    loadNicheProfiles();
  } catch(e) { status.textContent=e.message; toast(e.message,'error'); }
  finally { input.disabled=false; input.value=''; }
}

// Discover Leads view: real controls and live summary, without altering the research engine.
let discoverProfile=null,discoverTracker=null;
const discoverSourceNames={approved_websites:'Approved company websites',hybrid:'Hybrid pilot / free',auto:'Auto / free-first',contact_first:'Professional directories',local:'Local maps + company sites',nhs_ods:'NHS directory (UK dental / GP)',apify:'Apify / paid'};
function discoverValue(id){return document.getElementById(id)?.value?.trim()||''}
function discoverText(id,value){const e=document.getElementById(id);if(e)e.textContent=value}
function setupDiscoverView(){
 const view=document.getElementById('view-scraper');if(!view||view.dataset.discoverBound)return;
 view.dataset.discoverBound='1';
 view.addEventListener('input',e=>{if(['scrape-category','scrape-keywords','scrape-city','scrape-country','scrape-max'].includes(e.target.id))updateDiscoverSummary()});
 view.addEventListener('change',e=>{
  if(e.target.name==='discover-mode'){const select=document.getElementById('maps-mode');if(select)select.value=e.target.value;updateDiscoverSummary()}
  if(e.target.id==='maps-provider'){updatePaidCapVisibility();updateDiscoverSummary()}
 });
 view.addEventListener('click',e=>{
  const button=e.target.closest?.('[data-source]');if(!button||!view.contains(button))return;
  const select=document.getElementById('maps-provider');if(!select)return;
  select.value=button.dataset.source;select.dispatchEvent(new Event('change',{bubbles:true}));
 });
 updateDiscoverSummary();
}
function discoverProfileChanged(policy,snapshot){
 if(policy!==undefined)discoverProfile=policy||null;
 if(snapshot!==undefined)discoverTracker=snapshot||null;
 updateDiscoverSummary()
}
function updateDiscoverSummary(){
 const provider=discoverValue('maps-provider')||'auto',modeEl=document.getElementById('maps-mode');if(!modeEl)return;
 const category=discoverValue('scrape-category'),keywords=discoverValue('scrape-keywords'),city=discoverValue('scrape-city'),country=discoverValue('scrape-country');
 const matches=discoverProfile&&(discoverProfile.name.toLowerCase()===category.toLowerCase()||(discoverProfile.aliases||[]).some(a=>a.toLowerCase()===category.toLowerCase()));
 const supported=!!(matches&&discoverProfile.enabled!==false&&(discoverProfile.contact_adapters||[]).some(a=>['exp','tle','hortons','avenue','kw','nested'].includes(a)));
 const approved=provider==='approved_websites';
 document.getElementById('caller-inputs').hidden=!approved;
 document.querySelectorAll('input[name="discover-mode"]').forEach(r=>r.disabled=approved);
 if(approved)modeEl.value='caller';else if(modeEl.value==='caller')modeEl.value='qualified';
 const sourceAllows=['auto','contact_first','hybrid'].includes(provider),fallbackAllowed=supported&&sourceAllows;
 const fallback=document.querySelector('input[name="discover-mode"][value="contact_qualified"]');
 if(fallback)fallback.disabled=approved||!fallbackAllowed;
 if(modeEl.value==='contact_qualified'&&!fallbackAllowed)modeEl.value='qualified';
 document.querySelectorAll('input[name="discover-mode"]').forEach(r=>r.checked=r.value===modeEl.value);
 document.querySelectorAll('#view-scraper [data-source]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.source===provider)));
 const max=discoverValue('scrape-max');discoverText('discover-summary-target',max?max+' leads':'Enter a batch size');
 discoverText('discover-summary-market',category?(keywords?category+' / '+keywords:category):'Choose a niche');
 discoverText('discover-summary-region',[city,country].filter(Boolean).filter((v,i,a)=>a.indexOf(v)===i).join(' · ')||'Choose a region');
 discoverText('discover-summary-source',discoverSourceNames[provider]||provider);
 const imported=discoverTracker?.imported_at&&Number.isFinite(Number(discoverTracker.records_read));
 const trackerText=imported?Number(discoverTracker.records_read).toLocaleString()+' records indexed':'No dated snapshot';
 discoverText('discover-summary-tracker',trackerText);discoverText('discover-tracker-short',trackerText);
 const modeInfo={caller:['Phone-backed research','Named UK decision-maker and suitable published work phone'],qualified:['Fully enriched','Separate business and decision-maker work contacts'],contact_qualified:['Independent-owner fallback','Named work phone and email; strict contacts prioritized'],research:['Research only','Candidates retained for review, not counted as fully enriched']};
 const info=modeInfo[modeEl.value]||modeInfo.qualified;
 discoverText('discover-summary-mode',info[0]);discoverText('discover-summary-mode-note',info[1]);
 discoverText('discover-mode-note',approved?'Approved website batches use a published work phone and a current named role. Screening is separate.':supported?(sourceAllows?'Contact-first supports named work-contact qualification for this niche.':'Switch to Auto or Professional directories to enable fallback.'):'Independent-owner fallback is available only for tested contact-first niche adapters; strict qualification and research-only are available.');
 updatePaidCapVisibility()
}
