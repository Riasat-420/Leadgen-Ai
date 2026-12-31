/* leads.js — Leads table, filtering, pagination, bulk actions, and real-time polling engine */

let _leadsPage     = 1;
let _leadsTotal    = 0;
let _leadsPageSize = 20;
let _leadJobsLoaded = false;
let _qualificationPage = 1;
let _spreadsheetPage = 1;
let _spreadsheetRows = [];
let _qualificationCountLoaded = false;
let _qualificationRows = [];
let _selectedQualificationLead = null;
const _sheetColumns = [
  ['business_name','Company Name'],['website','Company Website'],['email','Business Email'],['phone','Business Phone'],
  ['decision_maker_name','Decision-maker Name'],['decision_maker_title','Decision-maker Job Title'],
  ['decision_maker_email','Decision-maker Email'],['decision_maker_phone','Decision-maker Phone'],
  ['caller_name','Caller Name'],['remarks','Remarks'],['linkedin_profile','LinkedIn Profile'],['notes','Note'],
  ['hiring_status','Hiring Status (Hiring / Not Hiring / Unknown)']
];

function switchLeadsTab(tab, button) {
  document.querySelectorAll('.leads-tab').forEach(el => { el.classList.toggle('active', el === button); el.setAttribute('aria-selected', el === button ? 'true' : 'false'); });
  document.getElementById('leads-all-panel').hidden = tab !== 'all';
  document.getElementById('leads-qualification-panel').hidden = tab !== 'qualification';
  document.getElementById('leads-spreadsheet-panel').hidden = tab !== 'spreadsheet';
  if (typeof syncWorkspaceLeadTab === 'function') syncWorkspaceLeadTab(tab);
  if (tab === 'qualification') loadQualificationQueue(1);
  if (tab === 'spreadsheet') loadLeadSpreadsheet(1);
  if (window.lucide) lucide.createIcons();
}

function panLeadTable(wrapperId, direction) {
  const wrapper = document.getElementById(wrapperId);
  if (!wrapper) return;
  const maxScroll = Math.max(0, wrapper.scrollWidth - wrapper.clientWidth);
  wrapper.scrollLeft = Math.max(0, Math.min(maxScroll, wrapper.scrollLeft + direction * Math.max(280, Math.round(wrapper.clientWidth * 0.75))));
}

async function openJobSpreadsheet(jobId = '') {
  showView('leads');
  await loadLeadJobFilter();
  fillBatchSelect('spreadsheet-job-filter');
  const select = document.getElementById('spreadsheet-job-filter');
  if (select) select.value = jobId ? String(jobId) : '';
  switchLeadsTab('spreadsheet', document.getElementById('leads-spreadsheet-tab'));
}

function fillBatchSelect(selectId) {
  const select = document.getElementById(selectId);
  const source = document.getElementById('filter-job');
  if (select && source) {
    const previous=select.value;
    select.innerHTML = '<option value="">All batches</option>' + [...source.options].slice(1).map(o => `<option value="${esc(o.value)}">${esc(o.textContent)}</option>`).join('');
    if ([...select.options].some(o=>o.value===previous)) select.value=previous;
    select.dataset.ready = 'true';
  }
}

async function loadQualificationQueue(page = 1) {
  _qualificationPage = page;
  await loadLeadJobFilter();
  fillBatchSelect('qualification-job-filter');
  const body = document.getElementById('qualification-tbody');
  body.innerHTML = '<div class="empty-state">Loading qualification queue…</div>';
  try {
    const tier=document.getElementById('qualification-tier-filter')?.value||'needs_review';
    const label=document.getElementById('qualification-tier-filter')?.selectedOptions[0]?.textContent||'Needs review';
    document.getElementById('qualification-queue-title').textContent=label;
    const data = await API.getLeads({ page, page_size: 20, job_id: document.getElementById('qualification-job-filter')?.value || '', dashboard_tier: tier, research_status: 'any', sort_by: 'created_at', sort_dir: 'desc' });
    if(tier==='needs_review')document.getElementById('qualification-tab-count').textContent = data.total;
    _qualificationRows = data.leads || [];
    document.getElementById('qualification-queue-count').textContent = `${data.total.toLocaleString()} leads`;
    if (!_qualificationRows.length) body.innerHTML = '<div class="empty-state">No leads match this qualification tier.</div>';
    else body.innerHTML = _qualificationRows.map((lead, index) => {
      const dm = [lead.decision_maker_name, lead.decision_maker_title].filter(Boolean).join(' · ');
      const active = (_selectedQualificationLead?.id || _qualificationRows[0]?.id) === lead.id;
      const issue = lead.dashboard_quality?.reason || lead.qualification_reason || (!lead.decision_maker_name ? 'Decision maker needs verification' : 'Review public source evidence');
      return `<button type="button" class="qualification-lead-card ${active ? 'active' : ''}" onclick="selectQualificationLead(${lead.id})"><span class="qualification-card-top"><strong>${esc(lead.business_name || 'Unnamed business')}</strong><span class="qualification-score">${Number.isFinite(Number(lead.lead_score)) ? `Score ${Math.round(Number(lead.lead_score))}` : 'Review'}</span></span><span class="qualification-card-meta">${esc([lead.city, lead.scrape_job_id ? `Batch #${lead.scrape_job_id}` : 'Imported'].filter(Boolean).join(' · '))}</span><span class="qualification-card-dm">${esc(dm || 'Decision maker not verified')}</span><span class="qualification-card-issue">${esc(issue)}</span><span class="qualification-card-bottom"><span><i class="qualification-dot ${lead.research_status === 'completed' ? 'done' : ''}"></i>${esc((lead.research_status || 'pending research').replaceAll('_',' '))}</span><i data-lucide="chevron-right"></i></span></button>`;
    }).join('');
    if (!_qualificationRows.some(row => row.id === _selectedQualificationLead?.id)) _selectedQualificationLead = _qualificationRows[0] || null;
    renderQualificationDetail(_selectedQualificationLead);
    renderSmallPagination('qualification-pagination', data.pages, page, loadQualificationQueue);
    if (window.lucide) lucide.createIcons();
  } catch (error) { body.innerHTML = `<div class="empty-state">${esc(error.message)}</div>`; }
}

function selectQualificationLead(id) {
  _selectedQualificationLead = _qualificationRows.find(lead => lead.id === id) || null;
  document.querySelectorAll('.qualification-lead-card').forEach(card => card.classList.toggle('active', card.getAttribute('onclick') === `selectQualificationLead(${id})`));
  renderQualificationDetail(_selectedQualificationLead);
}
function renderQualificationDetail(lead) {
  const panel = document.getElementById('qualification-detail');
  if (!panel) return;
  if (!lead) { panel.innerHTML = '<div class="qualification-detail-empty"><span class="detail-empty-icon"><i data-lucide="scan-search"></i></span><h3>Select a lead to review</h3><p>Choose a lead from the queue to see its business details, decision maker, and public evidence.</p></div>'; if (window.lucide) lucide.createIcons(); return; }
  const sources = (lead.source_urls || '').split(/[\n, ]+/).filter(url => /^https?:\/\//i.test(url));
  const source = sources[0];
  const ready = lead.qualification_status === 'qualified' && lead.research_status === 'completed';
  const contactReady = (ready || lead.qualification_status==='contact_qualified') && lead.research_status==='completed';
  const evidence=lead.research_checks?.contact_evidence||{};
  const evidencePresent = k => !!evidence[k];
  const field = (label, value, icon = 'circle-help', isHtml = false) => `<div class="qualification-info"><span class="qualification-info-icon"><i data-lucide="${icon}"></i></span><div><small>${label}</small><strong>${value ? (isHtml ? value : esc(value)) : '<span class="qualification-unverified">Not verified yet</span>'}</strong></div></div>`;
  const missing = [!evidencePresent('business_email') && 'business email', !evidencePresent('business_phone') && 'business phone', !evidencePresent('decision_maker_title') && 'decision-maker title', !evidencePresent('decision_maker_name') && 'decision-maker name', !evidencePresent('decision_maker_email') && 'decision-maker email', !evidencePresent('decision_maker_phone') && 'direct phone', !source && 'public source'].filter(Boolean);
  const evidenceCards = sources.length ? sources.map((url, index) => `<a class="qualification-evidence-card" href="${esc(url)}" target="_blank" rel="noopener"><strong>${index === 0 ? 'Public source' : `Source ${index + 1}`}</strong><span>${esc(url)}</span></a>`).join('') : '<div class="qualification-evidence-card empty"><strong>No public sources yet</strong><span>Run research to find and attach citations.</span></div>';
  panel.innerHTML = `<header class="qualification-detail-head"><div><h2>${esc(lead.business_name || 'Unnamed business')}</h2><p>${esc([lead.city, lead.website, lead.scrape_job_id ? `Batch: ${lead.scrape_job_id}` : ''].filter(Boolean).join(' · ') || 'Business details')}</p></div><div class="qualification-header-actions"><span class="review-status"><i data-lucide="triangle-alert"></i> ${esc(wsLabel(lead.dashboard_quality?.subtype||lead.dashboard_quality?.tier||lead.qualification_status)) + (contactReady ? ' (evidence verified)' : lead.dashboard_quality?.agency_qualified ? ' (agency evidence verified; direct contact pending)' : ' (source check pending)')}</span><button class="btn btn-primary" onclick="researchQueueLead(${lead.id}, this)"><i data-lucide="search-check"></i> Research</button><button class="btn btn-dark" ${ready ? '' : 'disabled title="Requires all six contact fields and verified company/niche/location evidence"'} onclick="qualifyQueueLead(${lead.id})"><i data-lucide="check"></i> Fully qualify</button><button class="btn btn-sm" onclick="qualifyQueueContact(${lead.id})" ${contactReady?'disabled':''}>Contact tier</button><button class="btn btn-sm" onclick="openLeadModal(${lead.id})">Details</button><button class="btn btn-danger-soft" onclick="rejectQueueLead(${lead.id})"><i data-lucide="x"></i> Reject</button></div></header>
    <div class="qualification-detail-body">${missing.length ? `<div class="qualification-alert"><i data-lucide="triangle-alert"></i><div><strong>Missing or unverified contact evidence</strong><p>${esc(missing.join(', '))} ${missing.length === 1 ? 'has' : 'have'} no verified public citation. Confirm from a public source before strict export. Dashboard tier is based on saved contact completeness.</p></div></div>` : ''}
    <div class="qualification-contact-grid"><section class="qualification-contact-card"><header><h3>Business Contact</h3><span class="evidence-state ${lead.website || lead.email || lead.phone ? 'verified' : ''}">${lead.website || lead.email || lead.phone ? 'Available' : 'Unverified'}</span></header><div>${field('Website',lead.website,'globe-2')}${field('Business Email',lead.email,'mail')}${field('Business Phone',lead.phone,'phone')}</div></section><section class="qualification-contact-card"><header><h3>Decision Maker</h3><span class="evidence-state ${contactReady ? 'verified' : ''}">${contactReady ? 'Verified' : 'Unverified'}</span></header><div>${field('Name & Role',[lead.decision_maker_name,lead.decision_maker_title].filter(Boolean).join(' — '),'user-round')}${field('Decision-maker Email',lead.decision_maker_email,'mail')}${field('Decision-maker Phone',lead.decision_maker_phone,'phone')}${field('LinkedIn',lead.linkedin_profile ? `<a href="${esc(lead.linkedin_profile)}" target="_blank" rel="noopener">Open profile ↗</a>` : '', 'linkedin', true)}</div></section></div>
    <section class="qualification-section qualification-sources"><h3>Public Source Links</h3><div class="qualification-evidence-grid">${evidenceCards}${lead.hiring_status ? `<div class="qualification-evidence-card"><strong>Hiring signal</strong><span>${esc(lead.hiring_status)}</span></div>` : ''}</div></section>
    <section class="qualification-section qualification-notes"><label for="qualification-note-${lead.id}">Qualification Reason &amp; Research Notes</label><textarea class="qualification-note" id="qualification-note-${lead.id}" data-lead-id="${lead.id}" placeholder="Add useful business model details or context that helps a caller pitch better">${esc(lead.notes || lead.qualification_reason || '')}</textarea></section></div>`;
  if (window.lucide) lucide.createIcons();
}
document.addEventListener('focusin', event => { if (event.target.matches('.qualification-note')) event.target.dataset.savedValue = event.target.value; });
document.addEventListener('focusout', async event => {
  const input = event.target.closest('.qualification-note');
  if (!input || input.value === (input.dataset.savedValue ?? input.defaultValue)) return;
  input.disabled = true;
  try { await API.updateLeadSheetRow(input.dataset.leadId, {notes:input.value}); input.dataset.savedValue = input.value; toast('Research notes saved', 'success'); }
  catch (error) { toast(error.message || 'Could not save research notes', 'error'); }
  finally { input.disabled = false; }
});

function renderSmallPagination(id, pages, current, callback) {
  const el = document.getElementById(id);
  if (pages <= 1) { el.innerHTML = ''; el.classList.remove('compact-pagination'); return; }
  const name = callback.name;
  el.classList.add('compact-pagination');
  el.innerHTML = `<span class="compact-page-status">Page <strong>${current.toLocaleString()}</strong> of <strong>${pages.toLocaleString()}</strong></span>
    <div class="compact-page-controls">
      <button class="page-btn" aria-label="First page" title="First page" ${current <= 1 ? 'disabled' : ''} onclick="${name}(1)"><i data-lucide="chevrons-left"></i></button>
      <button class="page-btn" aria-label="Previous page" title="Previous page" ${current <= 1 ? 'disabled' : ''} onclick="${name}(${Math.max(1,current - 1)})"><i data-lucide="chevron-left"></i></button>
      <button class="page-btn" aria-label="Next page" title="Next page" ${current >= pages ? 'disabled' : ''} onclick="${name}(${Math.min(pages,current + 1)})"><i data-lucide="chevron-right"></i></button>
      <button class="page-btn" aria-label="Last page" title="Last page" ${current >= pages ? 'disabled' : ''} onclick="${name}(${pages})"><i data-lucide="chevrons-right"></i></button>
    </div>`;
  if (window.lucide) lucide.createIcons();
}

async function researchQueueLead(id, button) {
  button.disabled = true; button.textContent = 'Researching…';
  try { await API.researchDecisionMaker(id); toast('Free qualification finished. Check the updated status and source evidence.', 'success'); }
  catch (error) { toast(error.message || 'Research failed', 'error'); }
  finally { loadQualificationQueue(_qualificationPage); }
}
async function qualifyQueueLead(id) {
  try { await API.qualifyLead(id, {status:'qualified', reason:'Reviewed with decision-maker and public source evidence'}); toast('Lead qualified', 'success'); loadQualificationQueue(_qualificationPage); }
  catch (error) { toast(error.message || 'Lead needs more evidence before qualification', 'error'); }
}
async function qualifyQueueContact(id){
 try{await API.qualifyLead(id,{status:'contact_qualified',reason:'Reviewed named work contact and public evidence'});toast('Contact qualification saved','success');loadQualificationQueue(_qualificationPage);}catch(error){toast(error.message||'Contact evidence is incomplete','error');}
}
async function rejectQueueLead(id) {
  const reason = prompt('Why should this lead be rejected?');
  if (!reason?.trim()) return;
  try { await API.qualifyLead(id, {status:'rejected', reason:reason.trim()}); toast('Lead rejected', 'success'); loadQualificationQueue(_qualificationPage); }
  catch (error) { toast(error.message || 'Could not update lead', 'error'); }
}

async function loadLeadSpreadsheet(page = 1) {
  _spreadsheetPage = page;
  await loadLeadJobFilter();
  fillBatchSelect('spreadsheet-job-filter');
  const body = document.getElementById('spreadsheet-body');
  document.getElementById('spreadsheet-head').innerHTML = `<tr><th>ID</th>${_sheetColumns.map(([,label]) => `<th>${esc(label)}</th>`).join('')}</tr>`;
  body.innerHTML = '<tr><td colspan="14" class="empty-state">Loading…</td></tr>';
  try {
    const tier=document.getElementById('spreadsheet-quality-filter')?.value||'qualified';
    const strict=tier!=='research';
    const data = await API.getLeads({page, page_size:100, job_id:document.getElementById('spreadsheet-job-filter')?.value || '', research_status:strict?'completed':'any', qualification_status:strict?tier:'', sort_by:'created_at', sort_dir:'desc'});
    _spreadsheetRows = data.leads || [];
    body.innerHTML = _spreadsheetRows.length ? _spreadsheetRows.map(lead => `<tr><td class="sheet-id">${lead.id}</td>${_sheetColumns.map(([key,label]) => `<td><input class="sheet-cell" aria-label="${esc(label)} for ${esc(lead.business_name)}" data-lead-id="${lead.id}" data-field="${key}" value="${esc(lead[key] || '')}" ${key === 'hiring_status' ? 'list="hiring-status-options"' : ''} /></td>`).join('')}</tr>`).join('') : '<tr><td colspan="14" class="empty-state">No leads found.</td></tr>';
    if (!document.getElementById('hiring-status-options')) document.body.insertAdjacentHTML('beforeend','<datalist id="hiring-status-options"><option>Hiring</option><option>Not Hiring</option><option>Unknown</option></datalist>');
    renderSmallPagination('spreadsheet-pagination', data.pages, page, loadLeadSpreadsheet);
  } catch (error) { body.innerHTML = `<tr><td colspan="14" class="empty-state">${esc(error.message)}</td></tr>`; }
}

document.addEventListener('focusout', async event => {
  const input = event.target.closest('.sheet-cell');
  if (!input || input.value === (input.dataset.savedValue ?? input.defaultValue)) return;
  await saveSpreadsheetCell(input);
});
document.addEventListener('focusin', event => { if (event.target.matches('.sheet-cell')) event.target.dataset.savedValue = event.target.value; });
document.addEventListener('keydown', event => { if (event.target.matches('.sheet-cell') && event.key === 'Enter') { event.preventDefault(); event.target.blur(); } });
async function saveSpreadsheetCell(input) {
  input.classList.add('saving');
  try {
    const value = input.value;
    await API.updateLeadSheetRow(input.dataset.leadId, {[input.dataset.field]:value});
    input.dataset.savedValue = value; input.classList.remove('saving','save-error'); input.classList.add('saved');
    setTimeout(() => input.classList.remove('saved'), 1000);
  } catch (error) { input.classList.remove('saving'); input.classList.add('save-error'); toast(error.message || 'Could not save cell', 'error'); }
}
function spreadsheetTsv() {
  const rows = [['ID', ..._sheetColumns.map(([,label]) => label)], ..._spreadsheetRows.map(lead => [lead.id, ..._sheetColumns.map(([key]) => lead[key] || '')])];
  return rows.map(row => row.map(value => String(value).replace(/[\t\r\n]+/g, ' ')).join('\t')).join('\n');
}
async function copyLeadSpreadsheet() {
  try { await navigator.clipboard.writeText(spreadsheetTsv()); toast('Spreadsheet page copied as tab-separated cells', 'success'); }
  catch { toast('Clipboard permission was blocked. Select the table cells and press Ctrl+C.', 'error'); }
}
function downloadLeadSpreadsheetCsv() {
  const rows = [['ID', ..._sheetColumns.map(([,label]) => label)], ..._spreadsheetRows.map(lead => [lead.id, ..._sheetColumns.map(([key]) => lead[key] || '')])];
  const csv = rows.map(row => row.map(value => `"${String(value).replace(/^([=+@\-\t\r])/,"'$1").replace(/"/g,'""')}"`).join(',')).join('\r\n');
  const link = document.createElement('a'); link.href = URL.createObjectURL(new Blob([csv],{type:'text/csv;charset=utf-8'})); link.download = 'research-only-unscreened-page.csv'; link.click(); URL.revokeObjectURL(link.href);
}

async function loadLeadJobFilter(force = false) {
  const select = document.getElementById('filter-job');
  if (!select || (_leadJobsLoaded && !force)) return;
  try {
    const jobs = await API.getJobs();
    select.innerHTML = '<option value="">All Scrape Batches</option>' + jobs.map(job =>
      `<option value="${job.id}">#${job.id} — ${esc(job.query || 'Scrape job')}</option>`
    ).join('');
    _leadJobsLoaded = true;
  } catch (e) { console.warn('Could not load scrape batches', e); }
}

async function importLeadsCsv(input) {
  const file = input.files?.[0];
  if (!file) return;
  try {
    const result = await API.importLeadsCsv(file);
    toast(`CSV imported: ${result.created} added, ${result.updated} updated, ${result.skipped} skipped`, 'success');
    if (result.row_errors?.length) console.warn('CSV rows needing review:', result.row_errors);
    input.value = '';
    loadLeads(1);
    toast('Imported rows are available in Qualification. Choose the niche and run free checks.','info');
  } catch (error) {
    toast(error.message || 'CSV import failed', 'error');
  }
}

// ── Real-Time Polling Engine ────────────────────────────────
const _activeLeadPollers = new Map();

function startPollingLead(leadId) {
  if (_activeLeadPollers.has(leadId)) return;

  const interval = setInterval(async () => {
    try {
      const lead = await API.getLead(leadId);
      
      // If status has finished transitioning away from background tasks
      if (lead.status !== 'analyzing' && lead.status !== 'generating') {
        clearInterval(interval);
        _activeLeadPollers.delete(leadId);
        
        // Refresh leads list to show the updated status, score, etc.
        loadLeads(_leadsPage);
        
        // Also refresh dashboard stats if currently viewing dashboard
        if (typeof currentView !== 'undefined' && currentView === 'dashboard') {
          loadDashboard();
        }
        
        // Also, if the lead detail modal is currently open for THIS lead, re-render it to show the fresh analysis!
        if (typeof _currentLeadId !== 'undefined' && _currentLeadId === leadId) {
          openLeadModal(leadId, true); // skip spinner
        }
        
        toast(`Lead "${lead.business_name}" update completed!`, 'success');
      }
    } catch (e) {
      console.error(`Error polling lead #${leadId}:`, e);
      clearInterval(interval);
      _activeLeadPollers.delete(leadId);
    }
  }, 2500);
  
  _activeLeadPollers.set(leadId, interval);
}

// ── Load Leads ──────────────────────────────────────────────
async function loadLeads(page = 1) {
  if (!_qualificationCountLoaded) {
    _qualificationCountLoaded = true;
    API.getLeads({page:1,page_size:1,dashboard_tier:'needs_review',research_status:'any'})
      .then(data => { const count = document.getElementById('qualification-tab-count'); if (count) count.textContent = data.total; })
      .catch(error => console.warn('Could not load qualification count', error));
  }
  _leadsPage = page;
  await loadLeadJobFilter(true);

  const sortValue = document.getElementById('filter-sort')?.value || 'created_at:desc';
  const [sort_by, sort_dir] = sortValue.split(':');

  const params = {
    page,
    page_size: _leadsPageSize,
    status:    document.getElementById('filter-status')?.value || '',
    city:      document.getElementById('filter-city')?.value   || '',
    category:  document.getElementById('filter-niche')?.value || '',
    hiring_status: document.getElementById('filter-hiring')?.value || '',
    min_score: document.getElementById('filter-score')?.value  || '',
    search:    document.getElementById('lead-search')?.value   || '',
    source:    document.getElementById('filter-source')?.value   || '',
    job_id:    document.getElementById('filter-job')?.value      || '',
    dashboard_tier: document.getElementById('filter-qualification')?.value || '',
    scope: document.getElementById('filter-job')?.value ? 'all' : (document.getElementById('filter-scope')?.value || 'master'),
    research_status:'any',
    sort_by,
    sort_dir,
  };

  const tbody = document.getElementById('leads-tbody');
  tbody.innerHTML = '<tr><td colspan="11" class="empty-state">Loading...</td></tr>';

  try {
    const data = await API.getLeads(params);
    _leadsTotal = data.total;

    document.getElementById('leads-count').textContent = data.total;
    if(params.scope==='master'&&!['status','city','category','hiring_status','min_score','search','source','job_id','dashboard_tier'].some(k=>params[k])) document.getElementById('badge-leads').textContent = data.total;
    const allTabCount = document.getElementById('all-tab-count');
    if (allTabCount) allTabCount.textContent = data.total;

    if (!data.leads || data.leads.length === 0) {
      tbody.innerHTML = `<tr><td colspan="11" class="empty-state">
        No leads found. Run the scraper to collect some!
      </td></tr>`;
      document.getElementById('leads-pagination').innerHTML = '';
      return;
    }

    tbody.innerHTML = data.leads.map(lead => `
      <tr>
        <td><input type="checkbox" class="lead-cb" value="${lead.id}" onchange="onCheckboxChange()" /></td>
        <td>
          <div style="display:flex;align-items:center;gap:10px">
            <div class="lead-avatar" style="width:30px;height:30px;font-size:12px">${avatarLetter(lead.business_name)}</div>
            <div>
              <div style="font-size:13px;font-weight:600;color:var(--text);cursor:pointer"
                   onclick="openLeadModal(${lead.id})">${esc(lead.business_name)}</div>
              <div style="font-size:11px;color:var(--text-3)">${esc(lead.phone || '')}</div>
            </div>
          </div>
        </td>
        <td>${esc(lead.city || '—')}</td>
        <td><span class="job-status-badge completed" style="font-size:10px">${lead.scrape_job_id ? `#${lead.scrape_job_id}` : 'Unassigned'}</span></td>
        <td><span style="font-size:11px;color:var(--text-3)">${esc(lead.category || '—')}</span></td>
        <td><strong>${esc(lead.decision_maker_name || '-')}</strong><small style="display:block;color:var(--text-3);font-size:11px">${esc(lead.decision_maker_title || '')}</small></td>
        <td><span style="font-size:12px;font-weight:500;word-break:break-all">${esc(lead.decision_maker_email || '-')}</span></td>
        <td>${esc(lead.decision_maker_phone || '-')}</td>
        <td>${websiteLink(lead.website)}</td>
        <td>${wsStatus(lead.dashboard_quality?.subtype||lead.dashboard_quality?.tier||lead.qualification_status,wsLabel(lead.dashboard_quality?.subtype||lead.dashboard_quality?.tier||lead.qualification_status))}<small style="display:block;color:var(--text-3);font-size:10px;margin-top:3px">${esc(lead.research_status || '')}</small></td>
        <td>
          <div class="action-group">
            <button class="btn-icon" title="View Details" onclick="openLeadModal(${lead.id})"><i data-lucide="eye" style="width:14px;height:14px;display:inline-block;vertical-align:middle"></i></button>
            
            ${lead.status === 'analyzing'
              ? `<button class="btn-icon" title="Analyzing..." disabled><i data-lucide="loader" style="width:14px;height:14px;display:inline-block;vertical-align:middle;animation:spin 1.5s infinite linear"></i></button>`
              : `<button class="btn-icon" title="Analyze" onclick="analyzeLeadInline(${lead.id}, this)"><i data-lucide="cpu" style="width:14px;height:14px;display:inline-block;vertical-align:middle"></i></button>`
            }
            
            ${lead.status === 'generating'
              ? `<button class="btn-icon" title="Generating messages..." disabled><i data-lucide="loader" style="width:14px;height:14px;display:inline-block;vertical-align:middle;animation:spin 1.5s infinite linear"></i></button>`
              : `<button class="btn-icon" title="Generate Messages" onclick="generateMessagesInline(${lead.id}, this)"><i data-lucide="pencil-line" style="width:14px;height:14px;display:inline-block;vertical-align:middle"></i></button>`
            }
            
            <button class="btn-icon" title="Send Email" onclick="openEmailForLead(${lead.id})"><i data-lucide="mail" style="width:14px;height:14px;display:inline-block;vertical-align:middle"></i></button>
            <button class="btn-icon" title="Delete" onclick="deleteLeadInline(${lead.id}, this)" style="color:var(--red)"><i data-lucide="trash-2" style="width:14px;height:14px;display:inline-block;vertical-align:middle"></i></button>
          </div>
        </td>
      </tr>
    `).join('');

    // Pagination
    renderPagination(data.pages, page);

    if (window.lucide) lucide.createIcons();

    // Automatically resume pollers for any loaded leads in background state (e.g., page load/reload)
    data.leads.forEach(lead => {
      if (lead.status === 'analyzing' || lead.status === 'generating') {
        startPollingLead(lead.id);
      }
    });

  } catch (e) {
    console.error('Load leads error:', e);
    tbody.innerHTML = `<tr><td colspan="11" class="empty-state" style="color:var(--red)">Error loading leads: ${esc(e.message)}</td></tr>`;
  }
}

function renderPagination(totalPages, current) {
  const el = document.getElementById('leads-pagination');
  if (totalPages <= 1) { el.innerHTML = ''; return; }

  const pages = [];
  const start = Math.max(1, current - 2);
  const end   = Math.min(totalPages, current + 2);

  if (start > 1) pages.push({ n: 1, label: '1' });
  if (start > 2) pages.push({ n: null, label: '…' });
  for (let i = start; i <= end; i++) pages.push({ n: i, label: String(i) });
  if (end < totalPages - 1) pages.push({ n: null, label: '…' });
  if (end < totalPages) pages.push({ n: totalPages, label: String(totalPages) });

  el.innerHTML = pages.map(p =>
    p.n === null
      ? `<span class="page-btn" style="cursor:default">…</span>`
      : `<button class="page-btn ${p.n === current ? 'active' : ''}"
               onclick="loadLeads(${p.n})">${p.label}</button>`
  ).join('');
}

// Inline actions
async function analyzeLeadInline(id, btn) {
  btn.innerHTML = '<i data-lucide="loader" style="width:14px;height:14px;display:inline-block;vertical-align:middle;animation:spin 1.5s infinite linear"></i>';
  if (window.lucide) lucide.createIcons();
  btn.disabled = true;
  try {
    await API.analyzeLead(id);
    toast(`Analysis started for lead #${id}`, 'info');
    startPollingLead(id);
  } catch (e) {
    toast(e.message, 'error');
    loadLeads(_leadsPage);
  }
}

async function generateMessagesInline(id, btn) {
  btn.innerHTML = '<i data-lucide="loader" style="width:14px;height:14px;display:inline-block;vertical-align:middle;animation:spin 1.5s infinite linear"></i>';
  if (window.lucide) lucide.createIcons();
  btn.disabled = true;
  try {
    await API.generateMessages(id);
    toast(`Message generation started for lead #${id}`, 'info');
    startPollingLead(id);
  } catch (e) {
    toast(e.message, 'error');
    loadLeads(_leadsPage);
  }
}

async function openEmailForLead(id) {
  try {
    const lead = await API.getLead(id);
    openEmailModal(lead);
  } catch (e) { toast(e.message, 'error'); }
}

async function deleteLeadInline(id, btn) {
  if (!confirm('Delete this lead permanently?')) return;
  try {
    await API.deleteLead(id);
    toast('Lead deleted', 'success');
    loadLeads(_leadsPage);
  } catch (e) { toast(e.message, 'error'); }
}

// Checkboxes / bulk
function onCheckboxChange() {
  const checked = document.querySelectorAll('.lead-cb:checked');
  const bulkBar = document.getElementById('bulk-actions');
  bulkBar.style.display = checked.length > 0 ? 'flex' : 'none';
}

document.getElementById('select-all')?.addEventListener('change', e => {
  document.querySelectorAll('.lead-cb').forEach(cb => cb.checked = e.target.checked);
  onCheckboxChange();
});

async function bulkAnalyze() {
  const ids = [...document.querySelectorAll('.lead-cb:checked')].map(cb => Number(cb.value));
  if (!ids.length) return;

  toast(`Starting analysis for ${ids.length} leads...`, 'info');
  let done = 0;
  for (const id of ids) {
    try {
      await API.analyzeLead(id);
      startPollingLead(id);
      done++;
    } catch {}
    await new Promise(r => setTimeout(r, 200));
  }
  toast(`Started AI analysis for ${done} leads. Progress is being monitored in real-time!`, 'success');
}

async function bulkGenerate() {
  const ids = [...document.querySelectorAll('.lead-cb:checked')].map(cb => Number(cb.value));
  if (!ids.length) return;

  toast(`Generating messages for ${ids.length} leads...`, 'info');
  let done = 0;
  for (const id of ids) {
    try {
      await API.generateMessages(id);
      startPollingLead(id);
      done++;
    } catch {}
    await new Promise(r => setTimeout(r, 200));
  }
  toast(`Started draft generation for ${done} leads. Progress is being monitored in real-time!`, 'success');
}

async function bulkDelete() {
  const ids = [...document.querySelectorAll('.lead-cb:checked')].map(cb => Number(cb.value));
  if (!ids.length) return;

  if (!confirm(`Are you sure you want to permanently delete the ${ids.length} selected leads?`)) return;

  toast(`Deleting ${ids.length} leads...`, 'warning');
  let done = 0;
  for (const id of ids) {
    try { await API.deleteLead(id); done++; } catch {}
  }
  toast(`Successfully deleted ${done} leads`, 'success');
  
  // Uncheck select all
  const selectAll = document.getElementById('select-all');
  if (selectAll) selectAll.checked = false;
  
  onCheckboxChange();
  loadLeads(_leadsPage);
}

async function bulkSendEmails() {
  const ids = [...document.querySelectorAll('.lead-cb:checked')].map(cb => Number(cb.value));
  if (!ids.length) return;

  toast(`Preparing to send bulk emails to ${ids.length} leads...`, 'info');
  
  let successCount = 0;
  let skippedCount = 0;
  let errorCount = 0;

  for (const id of ids) {
    try {
      const lead = await API.getLead(id);
      
      // Validation checks
      if (!lead.decision_maker_email || !lead.decision_maker_email.trim()) {
        skippedCount++;
        continue;
      }
      if (!lead.cold_email_body || !lead.cold_email_body.trim()) {
        skippedCount++;
        continue;
      }

      // Trigger the send email API
      await API.sendEmail({
        lead_id: id,
        to_email: lead.decision_maker_email,
        subject: lead.cold_email_subject,
        body: lead.cold_email_body
      });
      successCount++;
    } catch (err) {
      console.error(`Error sending email to lead #${id}:`, err);
      errorCount++;
    }
    // Delay between SMTP deliveries to prevent spam blocks and rate limits
    await new Promise(r => setTimeout(r, 1000));
  }

  if (successCount > 0) {
    toast(`Successfully sent cold emails to ${successCount} leads!`, 'success');
  }
  if (skippedCount > 0) {
    toast(`Skipped ${skippedCount} leads (missing email or drafted message).`, 'warning');
  }
  if (errorCount > 0) {
    toast(`Failed to send emails to ${errorCount} leads due to SMTP/SMTP errors.`, 'error');
  }

  // Reset checkboxes & reload leads
  const selectAll = document.getElementById('select-all');
  if (selectAll) selectAll.checked = false;
  
  onCheckboxChange();
  loadLeads(_leadsPage);
}

// Filter: search on Enter
document.getElementById('lead-search')?.addEventListener('keydown', e => {
  if (e.key === 'Enter') loadLeads(1);
});

['filter-job', 'filter-sort'].forEach(id => {
  document.getElementById(id)?.addEventListener('change', () => loadLeads(1));
});

let _existingQualificationRun=null;
let _existingQualificationTimer=null;
function existingScope() {
  return {category:document.getElementById('existing-qualification-niche')?.value.trim() || '',
          city:document.getElementById('existing-qualification-city')?.value.trim() || ''};
}
function showExistingQualification(result) {
  const status=document.getElementById('qualification-job-status');
  const label='V7.1 research: '+result.processed+'/'+result.total+' checked | '+(result.improved||0)+' improved ('+(result.fields_added||0)+' new fields) | '+(result.new_verified_fields||0)+' new live fields verified | '+(result.reused_evidence_fields||0)+' stored proofs reused | '+(result.qualified||0)+' fully qualified | '+(result.contact_qualified||0)+' contact-qualified | '+(result.promoted||0)+' moved from review | '+result.review+' need review'+(result.retryable?' | '+result.retryable+' provider/source retries possible':'')+(result.failed?' | '+result.failed+' errors':'');
  if(status){status.hidden=false;status.textContent=label;}
  if(result.status!=='running'){
    clearInterval(_existingQualificationTimer); _existingQualificationTimer=null; _existingQualificationRun=null;
    toast(label,result.status==='failed'?'warning':'success');
    loadQualificationQueue(1); loadLeads(1);
  }
}
async function launchExistingQualification(payload) {
  if(_existingQualificationRun){toast('A free qualification run is already active.','warning');return;}
  try {
    const result=await API.qualifyExisting(payload);
    _existingQualificationRun=result.run_id;
    showView('leads'); switchLeadsTab('qualification',document.querySelector('[aria-controls="leads-qualification-panel"]'));
    showExistingQualification(result);
    clearInterval(_existingQualificationTimer);
    _existingQualificationTimer=setInterval(async()=>{
      if(!_existingQualificationRun)return;
      try{showExistingQualification(await API.existingQualificationStatus(_existingQualificationRun));}
      catch(e){clearInterval(_existingQualificationTimer);_existingQualificationRun=null;toast('Could not refresh the run: '+e.message,'warning');}
    },4000);
    toast('V7 targeted enrichment started. Your existing contact details will be preserved.','success');
  }catch(e){toast(e.message,'error');}
}
function bulkQualifyExisting() {
  const ids=[...document.querySelectorAll('.lead-cb:checked')].map(x=>Number(x.value));
  if(!ids.length)return;
  const scope=existingScope();
  if(!scope.category){
    const cat=prompt('Niche for the selected leads (leave blank to use their saved batch/category):','');
    if(cat===null)return;
    scope.category=cat.trim();
  }
  if(!scope.city){
    const city=prompt('Target region/city (leave blank to use saved location or UK):','');
    if(city===null)return;
    scope.city=city.trim();
  }
  launchExistingQualification({lead_ids:ids,limit:Math.min(100,ids.length),...scope});
}
function qualifyExistingQueue(){
  const scope=existingScope();
  const selected=document.getElementById('qualification-job-filter')?.value;
  if(!selected && !scope.category && !confirm('For imported leads without a niche, enter one before starting. Continue using saved niche information only?'))return;
  launchExistingQualification({limit:100,job_id:selected?Number(selected):null,...scope});
}
