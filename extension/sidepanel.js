// sidepanel.js — Archive UI: fetch DeepSeek conversation, export XML, save/search with notes + persona.
'use strict';

var DB_NAME = 'chatstore_archive';
var STORE = 'conversations';
var db = null;
var current = null;

function $(id) { return document.getElementById(id); }

function toast(msg) {
  var t = $('toast');
  t.textContent = msg;
  t.classList.add('show');
  clearTimeout(toast._timer);
  toast._timer = setTimeout(function () { t.classList.remove('show'); }, 2600);
}

// ---------- IndexedDB ----------
function openDB() {
  return new Promise(function (resolve, reject) {
    var req = indexedDB.open(DB_NAME, 1);
    req.onupgradeneeded = function () {
      var d = req.result;
      if (!d.objectStoreNames.contains(STORE)) {
        var s = d.createObjectStore(STORE, { keyPath: 'id' });
        s.createIndex('savedAt', 'savedAt');
      }
    };
    req.onsuccess = function () { db = req.result; resolve(db); };
    req.onerror = function () { reject(req.error); };
  });
}

function idbAll() {
  return new Promise(function (resolve, reject) {
    var tx = db.transaction(STORE, 'readonly');
    var req = tx.objectStore(STORE).getAll();
    req.onsuccess = function () { resolve(req.result || []); };
    req.onerror = function () { reject(req.error); };
  });
}

function idbPut(record) {
  return new Promise(function (resolve, reject) {
    var tx = db.transaction(STORE, 'readwrite');
    tx.objectStore(STORE).put(record);
    tx.oncomplete = function () { resolve(); };
    tx.onerror = function () { reject(tx.error); };
  });
}

function idbDelete(id) {
  return new Promise(function (resolve, reject) {
    var tx = db.transaction(STORE, 'readwrite');
    tx.objectStore(STORE).delete(id);
    tx.oncomplete = function () { resolve(); };
    tx.onerror = function () { reject(tx.error); };
  });
}

// ---------- XML helpers ----------
function esc(s) {
  return String(s == null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&apos;');
}

function xmlFor(record) {
  var lines = [];
  lines.push('<?xml version="1.0" encoding="UTF-8"?>');
  lines.push('<conversation id="' + esc(record.id) + '" title="' + esc(record.title) +
    '" persona="' + esc(record.persona || '') + '" saved_at="' + esc(record.savedAt || '') + '">');
  if (record.note) lines.push('  <note>' + esc(record.note) + '</note>');
  (record.messages || []).forEach(function (m) {
    lines.push('  <message role="' + esc(m.type) + '" source="' + esc(m.source || '') +
      '" ts="' + esc(m.ts || '') + '">' + esc(m.text) + '</message>');
  });
  lines.push('</conversation>');
  return lines.join('\n');
}

function xmlForAll(records) {
  var lines = ['<?xml version="1.0" encoding="UTF-8"?>', '<archive generated_at="' + new Date().toISOString() + '">'];
  records.forEach(function (r) {
    lines.push(xmlFor(r).split('\n').filter(function (l) { return l.indexOf('<?xml') !== 0; }).join('\n'));
  });
  lines.push('</archive>');
  return lines.join('\n');
}

function downloadXML(text, filename) {
  var blob = new Blob([text], { type: 'application/xml;charset=utf-8' });
  var url = URL.createObjectURL(blob);
  var a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
}

function safeName(s) {
  return String(s || 'conversation').replace(/[^a-zA-Z0-9_-]+/g, '_').slice(0, 60) || 'conversation';
}

// ---------- Communication with DeepSeek tab ----------
function activeDeepSeekTab() {
  return new Promise(function (resolve) {
    chrome.tabs.query({ active: true, currentWindow: true }, function (tabs) {
      var tab = tabs && tabs[0];
      if (tab && /chat\.deepseek\.com/.test(tab.url || '')) resolve(tab);
      else resolve(null);
    });
  });
}

// Ask the service worker to inject a fresh extractor into the live DeepSeek tab.
// This avoids depending on an already-injected content script (which goes stale
// whenever the extension is reloaded but the page is not).
function fetchFromBackground() {
  return new Promise(function (resolve) {
    try {
      chrome.runtime.sendMessage({ type: 'FETCH_PAGE' }, function (resp) {
        if (chrome.runtime.lastError) resolve({ ok: false, error: chrome.runtime.lastError.message });
        else resolve(resp || { ok: false, error: 'No response from extension worker' });
      });
    } catch (e) { resolve({ ok: false, error: e.message }); }
  });
}

async function refreshConnection() {
  var tab = await activeDeepSeekTab();
  $('connection-dot').className = 'dot ' + (tab ? 'dot-on' : 'dot-off');
  $('connection-dot').title = tab ? 'DeepSeek page connected' : 'Open chat.deepseek.com to use this extension';
  return tab;
}

async function fetchConversation() {
  var btn = $('btn-fetch');
  btn.disabled = true;
  btn.innerHTML = '<span class="btn-ico">◌</span> Fetching…';
  btn.style.opacity = '.75';
  $('status').textContent = 'Fetching from the DeepSeek page…';
  var tab = await refreshConnection();
  function restore() {
    btn.disabled = false;
    btn.innerHTML = '<span class="btn-ico">↓</span> Fetch conversation';
    btn.style.opacity = '';
  }
  restore();
  if (!tab) {
    $('status').textContent = 'Open chat.deepseek.com first, then press Fetch conversation.';
    toast('Not on a DeepSeek chat page');
    return;
  }
  var resp = await fetchFromBackground();
  if (!resp || !resp.ok || !resp.data) {
    var why = (resp && resp.error) ? ' (' + resp.error + ')' : '';
    $('status').textContent = 'Could not read the page' + why + '. Reload the extension once and try again.';
    toast('Fetch failed');
    return;
  }
  var data = resp.data;
  current = {
    id: 'conv_' + Date.now().toString(36) + '_' + Math.random().toString(36).slice(2, 7),
    title: data.title || 'DeepSeek conversation',
    persona: '',
    note: '',
    messages: data.messages || [],
    savedAt: new Date().toISOString(),
    sourceUrl: data.url || ''
  };
  $('meta-title').value = current.title;
  $('meta-persona').value = '';
  $('meta-note').value = '';
  renderMessages(current.messages);
  var n = current.messages.length;
  if (n) {
    $('status').textContent = 'Fetched ' + n + ' message' + (n === 1 ? '' : 's') + '. Add a note/persona, then save or export.';
    toast('✓ Got ' + n + ' message' + (n === 1 ? '' : 's'));
  } else {
    var d = data.diag || {};
    $('status').textContent = 'Page read, but no messages detected. Scanned ' +
      (d.candidates == null ? '?' : d.candidates) + ' text blocks / ' +
      (d.bodyLen == null ? '?' : d.bodyLen) + ' characters. Scroll the chat and retry.';
    toast('No messages detected');
  }
}

function renderMessages(messages) {
  var box = $('message-list');
  var badge = $('msg-count');
  var n0 = (messages || []).length;
  if (badge) {
    badge.textContent = n0;
    badge.classList.remove('bump');
    void badge.offsetWidth; // restart the animation
    if (n0) badge.classList.add('bump');
  }
  if (!messages || !messages.length) {
    box.innerHTML = '<div class="empty"><div class="empty-ico">◇</div><div>No messages yet</div><div class="empty-hint">Fetch a chat to see it here</div></div>';
    return;
  }
  box.innerHTML = '';
  messages.forEach(function (m) {
    var div = document.createElement('div');
    div.className = 'msg msg-' + (m.type === 'user' ? 'user' : m.type === 'assistant' ? 'assistant' : 'unknown');
    var head = document.createElement('div');
    head.className = 'msg-head';
    head.textContent = m.type + (m.source ? ' · ' + m.source : '');
    var body = document.createElement('div');
    body.textContent = m.text;
    div.appendChild(head);
    div.appendChild(body);
    box.appendChild(div);
  });
}

function syncMeta() {
  if (!current) return;
  current.title = $('meta-title').value.trim() || 'DeepSeek conversation';
  current.persona = $('meta-persona').value.trim();
  current.note = $('meta-note').value.trim();
}

async function saveCurrent() {
  if (!current) { toast('Fetch a conversation first'); return; }
  syncMeta();
  current.savedAt = new Date().toISOString();
  await idbPut(current);
  $('save-hint').textContent = 'Saved at ' + new Date().toLocaleTimeString();
  toast('Saved to archive');
  loadArchive();
}

function exportCurrent() {
  if (!current) { toast('Fetch a conversation first'); return; }
  syncMeta();
  downloadXML(xmlFor(current), safeName(current.title) + '.xml');
  toast('XML exported');
}

// ---------- Archive ----------
async function loadArchive() {
  var all = await idbAll();
  all.sort(function (a, b) { return (b.savedAt || '').localeCompare(a.savedAt || ''); });
  var q = ($('archive-search').value || '').trim().toLowerCase();
  if (q) {
    all = all.filter(function (r) {
      var blob = (r.title + ' ' + (r.persona || '') + ' ' + (r.note || '') + ' ' +
        (r.messages || []).map(function (m) { return m.text; }).join(' ')).toLowerCase();
      return blob.indexOf(q) !== -1;
    });
  }
  var box = $('archive-list');
  if (!all.length) {
    box.innerHTML = '<div class="empty"><div class="empty-ico">' + (q ? '⌕' : '▤') + '</div><div>' + (q ? 'No matches found' : 'Archive is empty') + '</div><div class="empty-hint">' + (q ? 'Try a different search' : 'Save a conversation to get started') + '</div></div>';
    return;
  }
  box.innerHTML = '';
  all.forEach(function (r) {
    var item = document.createElement('div');
    item.className = 'archive-item';
    var title = document.createElement('div');
    title.className = 'archive-title';
    title.textContent = r.title;
    var meta = document.createElement('div');
    meta.className = 'archive-meta';
    meta.textContent = (r.messages || []).length + ' messages · ' +
      (r.savedAt ? new Date(r.savedAt).toLocaleString() : '') +
      (r.persona ? ' · ' + r.persona : '');
    var actions = document.createElement('div');
    actions.className = 'archive-actions';

    var view = document.createElement('button');
    view.textContent = 'View';
    view.onclick = function () {
      current = JSON.parse(JSON.stringify(r));
      $('meta-title').value = current.title;
      $('meta-persona').value = current.persona || '';
      $('meta-note').value = current.note || '';
      renderMessages(current.messages);
      switchTab('current');
      $('status').textContent = 'Loaded archived conversation (' + (r.messages || []).length + ' messages).';
    };
    var exp = document.createElement('button');
    exp.textContent = 'XML';
    exp.onclick = function () { downloadXML(xmlFor(r), safeName(r.title) + '.xml'); };
    var del = document.createElement('button');
    del.textContent = 'Delete';
    del.onclick = async function () {
      if (!confirm('Delete "' + r.title + '" from the local archive?')) return;
      await idbDelete(r.id);
      toast('Deleted');
      loadArchive();
    };
    actions.appendChild(view);
    actions.appendChild(exp);
    actions.appendChild(del);
    item.appendChild(title);
    item.appendChild(meta);
    if (r.note) {
      var note = document.createElement('div');
      note.className = 'archive-meta';
      note.textContent = 'Note: ' + r.note;
      item.appendChild(note);
    }
    item.appendChild(actions);
    box.appendChild(item);
  });
}

async function exportAll() {
  var all = await idbAll();
  if (!all.length) { toast('Archive is empty'); return; }
  downloadXML(xmlForAll(all), 'chatstore_archive.xml');
  toast('Exported ' + all.length + ' conversation(s)');
}

// ---------- Tabs ----------
function switchTab(name) {
  document.querySelectorAll('.tab').forEach(function (t) {
    t.classList.toggle('active', t.getAttribute('data-tab') === name);
  });
  document.querySelectorAll('.tab-panel').forEach(function (p) {
    p.classList.toggle('active', p.id === 'tab-' + name);
  });
}

// ---------- Wire up ----------
document.querySelectorAll('.tab').forEach(function (t) {
  t.addEventListener('click', function () { switchTab(t.getAttribute('data-tab')); });
});
$('btn-fetch').addEventListener('click', function () { fetchConversation().catch(function (e) { toast(e.message); }); });
$('btn-export').addEventListener('click', exportCurrent);
$('btn-save').addEventListener('click', function () { saveCurrent().catch(function (e) { toast(e.message); }); });
$('btn-export-all').addEventListener('click', function () { exportAll().catch(function (e) { toast(e.message); }); });
$('archive-search').addEventListener('input', function () { loadArchive().catch(function () {}); });

// "Export XML" button injected into the DeepSeek page.
chrome.runtime.onMessage.addListener(function (msg) {
  if (msg && msg.type === 'EXPORT_XML_FROM_PAGE' && msg.data) {
    var d = msg.data;
    var record = {
      id: 'conv_' + Date.now().toString(36),
      title: d.title || 'DeepSeek conversation',
      persona: '', note: '',
      messages: d.messages || [],
      savedAt: new Date().toISOString(),
      sourceUrl: d.url || ''
    };
    downloadXML(xmlFor(record), safeName(record.title) + '.xml');
    toast('XML exported from page');
  }
});

openDB().then(function () {
  refreshConnection();
  loadArchive();
}).catch(function (e) { toast('Storage error: ' + e.message); });
