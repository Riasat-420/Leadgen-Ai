/* settings.js — Loading, saving, and testing SMTP and IMAP configurations */

async function loadSettings() {
  loadApifyConnections();
  const saveBtn = document.getElementById('save-sett-btn');
  const testBtn = document.getElementById('test-conn-btn');
  
  if (saveBtn) saveBtn.disabled = true;
  if (testBtn) testBtn.disabled = true;
  
  try {
    const res = await fetch('/api/settings');
    if (!res.ok) throw new Error('Failed to retrieve settings');
    
    const settings = await res.json();
    
    document.getElementById('sett-smtp-host').value = settings.smtp_host || '';
    document.getElementById('sett-smtp-port').value = settings.smtp_port || '';
    document.getElementById('sett-smtp-enc').value = settings.smtp_encryption || 'starttls';
    document.getElementById('sett-smtp-name').value = settings.smtp_sender_name || '';
    document.getElementById('sett-smtp-user').value = settings.smtp_user || '';
    document.getElementById('sett-smtp-pass').value = settings.smtp_password || '';
    
    document.getElementById('sett-imap-host').value = settings.imap_host || '';
    document.getElementById('sett-imap-port').value = settings.imap_port || '';
    
    const geminiInput = document.getElementById('sett-gemini-key');
    if (geminiInput) {
      geminiInput.value = '';
      geminiInput.placeholder = settings.gemini_api_key_configured
        ? 'Saved key is stored securely; enter a new key only to replace it'
        : 'Enter your Gemini API Key (e.g. AIzaSy...)';
    }
    const geminiModel = document.getElementById('sett-gemini-model');
    if (geminiModel) geminiModel.value = settings.gemini_model || 'gemini-3.8-flash';

    const openaiInput = document.getElementById('sett-openai-key');
    if (openaiInput) {
      openaiInput.value = '';
      openaiInput.placeholder = settings.openai_api_key_configured
        ? 'Saved key is configured; enter a new key only to replace it'
        : 'Enter your OpenAI API key (sk-...)';
    }
    const openaiModel = document.getElementById('sett-openai-model');
    if (openaiModel) openaiModel.value = settings.openai_model || 'o4-mini-deep-research';
    
  } catch (e) {
    toast('Error loading credentials: ' + e.message, 'error');
  } finally {
    if (saveBtn) saveBtn.disabled = false;
    if (testBtn) testBtn.disabled = false;
  }
}

async function loadApifyConnections() {
  const container = document.getElementById('apify-connections');
  if (!container) return;
  try {
    const items = await API.get('/api/settings/connections/apify');
    container.innerHTML = items.length ? items.map(item => `
      <div class="card" style="padding:12px;display:flex;align-items:center;justify-content:space-between;gap:12px">
        <span><strong>${esc(item.name)}</strong> ${item.account ? `· ${esc(item.account)}` : ''} <small>${esc(item.masked_token)}</small></span>
        ${item.default ? '<span class="job-status-badge completed">Default</span>' : `<button class="btn btn-sm" onclick="setApifyDefault('${item.id}')">Use for new research</button>`}
      </div>`).join('') : '<div class="empty-state">No saved accounts. LeadGen uses APIFY_API_TOKEN from the server environment if configured.</div>';
  } catch (e) { container.innerHTML = `<div class="empty-state">${esc(e.message)}</div>`; }
}

async function addApifyConnection() {
  try {
    await API.post('/api/settings/connections/apify', {
      name: document.getElementById('apify-connection-name').value,
      token: document.getElementById('apify-connection-token').value,
    });
    document.getElementById('apify-connection-name').value = '';
    document.getElementById('apify-connection-token').value = '';
    toast('Apify account connected', 'success');
    loadApifyConnections();
  } catch (e) { toast(e.message, 'error'); }
}

async function setApifyDefault(id) {
  try {
    await API.post('/api/settings/connections/apify/default', { connection_id: id });
    loadApifyConnections();
    toast('Default Apify account changed', 'success');
  } catch (e) { toast(e.message, 'error'); }
}

async function saveSettings() {
  const saveBtn = document.getElementById('save-sett-btn');
  const oldText = saveBtn.innerHTML;
  saveBtn.innerHTML = '<i data-lucide="loader" style="width:14px;height:14px;display:inline-block;vertical-align:middle;animation:spin 1s infinite linear;"></i> Saving...';
  if (window.lucide) lucide.createIcons();
  saveBtn.disabled = true;
  
  const payload = {
    smtp_host: document.getElementById('sett-smtp-host').value.trim(),
    smtp_port: document.getElementById('sett-smtp-port').value.trim(),
    smtp_encryption: document.getElementById('sett-smtp-enc').value,
    smtp_sender_name: document.getElementById('sett-smtp-name').value.trim(),
    smtp_user: document.getElementById('sett-smtp-user').value.trim(),
    smtp_password: document.getElementById('sett-smtp-pass').value,
    imap_host: document.getElementById('sett-imap-host').value.trim(),
    imap_port: document.getElementById('sett-imap-port').value.trim(),
    gemini_api_key: document.getElementById('sett-gemini-key') ? document.getElementById('sett-gemini-key').value.trim() : '',
    gemini_model: document.getElementById('sett-gemini-model') ? document.getElementById('sett-gemini-model').value.trim() : '',
    openai_api_key: document.getElementById('sett-openai-key') ? document.getElementById('sett-openai-key').value.trim() : '',
    openai_model: document.getElementById('sett-openai-model') ? document.getElementById('sett-openai-model').value.trim() : ''
  };
  
  try {
    const res = await fetch('/api/settings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });
    
    if (!res.ok) {
      const err = await res.json();
      throw new Error(err.detail || 'Could not save configurations');
    }
    
    toast('Configurations saved successfully!', 'success');
    loadSettings();
  } catch (e) {
    toast(e.message, 'error');
  } finally {
    saveBtn.innerHTML = oldText;
    if (window.lucide) lucide.createIcons();
    saveBtn.disabled = false;
  }
}

async function testOpenAI() {
  const button = document.getElementById('test-openai-btn');
  if (!button) return;
  const oldText = button.innerHTML;
  button.disabled = true;
  button.textContent = 'Testing…';
  try {
    const response = await fetch('/api/settings/test-openai', {
      method: 'POST',
      headers: {'Content-Type':'application/json'},
      body: JSON.stringify({
        openai_api_key: document.getElementById('sett-openai-key')?.value.trim() || '',
        openai_model: document.getElementById('sett-openai-model')?.value.trim() || '',
      }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || 'OpenAI API key validation failed');
    toast(data.message || 'OpenAI API key is valid', 'success');
  } catch (error) {
    toast(error.message || 'OpenAI API key validation failed', 'error');
  } finally {
    button.innerHTML = oldText;
    button.disabled = false;
    if (window.lucide) lucide.createIcons();
  }
}

async function testConnection() {
  const testBtn = document.getElementById('test-conn-btn');
  const oldText = testBtn.innerHTML;
  testBtn.innerHTML = '<i data-lucide="loader" style="width:14px;height:14px;display:inline-block;vertical-align:middle;animation:spin 1s infinite linear;"></i> Testing...';
  if (window.lucide) lucide.createIcons();
  testBtn.disabled = true;
  
  const payload = {
    smtp_host: document.getElementById('sett-smtp-host').value.trim(),
    smtp_port: document.getElementById('sett-smtp-port').value.trim(),
    smtp_encryption: document.getElementById('sett-smtp-enc').value,
    smtp_sender_name: document.getElementById('sett-smtp-name').value.trim(),
    smtp_user: document.getElementById('sett-smtp-user').value.trim(),
    smtp_password: document.getElementById('sett-smtp-pass').value,
    imap_host: document.getElementById('sett-imap-host').value.trim(),
    imap_port: document.getElementById('sett-imap-port').value.trim(),
    gemini_api_key: document.getElementById('sett-gemini-key') ? document.getElementById('sett-gemini-key').value.trim() : '',
    gemini_model: document.getElementById('sett-gemini-model') ? document.getElementById('sett-gemini-model').value.trim() : ''
  };
  
  try {
    const res = await fetch('/api/settings/test', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });
    
    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.detail || 'SMTP test authentication failed');
    }
    
    toast(data.message || 'SMTP Authentication Successful!', 'success');
  } catch (e) {
    toast(e.message, 'error');
  } finally {
    testBtn.innerHTML = oldText;
    if (window.lucide) lucide.createIcons();
    testBtn.disabled = false;
  }
}

async function testGemini() {
  const testBtn = document.getElementById('test-gemini-btn');
  if (!testBtn) return;
  const oldText = testBtn.innerHTML;
  testBtn.innerHTML = '<i data-lucide="loader" style="width:14px;height:14px;display:inline-block;vertical-align:middle;animation:spin 1s infinite linear;"></i> Testing...';
  if (window.lucide) lucide.createIcons();
  testBtn.disabled = true;
  
  const payload = {
    smtp_host: document.getElementById('sett-smtp-host').value.trim(),
    smtp_port: document.getElementById('sett-smtp-port').value.trim(),
    smtp_encryption: document.getElementById('sett-smtp-enc').value,
    smtp_sender_name: document.getElementById('sett-smtp-name').value.trim(),
    smtp_user: document.getElementById('sett-smtp-user').value.trim(),
    smtp_password: document.getElementById('sett-smtp-pass').value,
    imap_host: document.getElementById('sett-imap-host').value.trim(),
    imap_port: document.getElementById('sett-imap-port').value.trim(),
    gemini_api_key: document.getElementById('sett-gemini-key') ? document.getElementById('sett-gemini-key').value.trim() : ''
  };
  
  try {
    const res = await fetch('/api/settings/test-gemini', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });
    
    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.detail || 'Gemini API key validation failed');
    }
    
    toast(data.message || 'Gemini API Key is valid and working!', 'success');
  } catch (e) {
    toast(e.message, 'error');
  } finally {
    testBtn.innerHTML = oldText;
    if (window.lucide) lucide.createIcons();
    testBtn.disabled = false;
  }
}
