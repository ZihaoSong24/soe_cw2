// background.js — MV3 service worker: side panel wiring, MAIN-world hook, and direct DOM extraction.
// The side panel asks this worker to inject extractConversationFromPage() into the live DeepSeek tab.
// This path does NOT depend on whether content.js was injected before or after an extension reload.

chrome.runtime.onInstalled.addListener(() => {
  try { chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true }); } catch (e) {}
});

chrome.action.onClicked.addListener(async (tab) => {
  try { await chrome.sidePanel.open({ tabId: tab.id }); } catch (e) {}
});

// ---------- Extractor (runs inside the DeepSeek tab) ----------
// Self-contained on purpose: chrome.scripting.executeScript serialises this function,
// so it must not reference anything from the outer scope.
function extractConversationFromPage() {
  'use strict';
  function clean(s) {
    return String(s == null ? '' : s)
      .replace(/\u00a0/g, ' ')
      .replace(/\n{3,}/g, '\n\n')
      .trim();
  }
  var vw = window.innerWidth;
  var vh = window.innerHeight;
  var bodyText = clean((document.body && document.body.innerText) || '');
  var pageTitle = clean(document.title || '')
    .replace(/\s*[-–|]\s*DeepSeek.*$/i, '')
    .trim() || 'DeepSeek conversation';

  var UI = /^(复制|点赞|点踩|分享|朗读|重试|编辑|深度思考|联网搜索|发送消息|给 DeepSeek 发送消息|请求|停止|新对话|内容由 AI 生成|仅供参考|收起|展开|深度思考\s*\(R1\)$)/;
  var nodes = Array.prototype.slice.call(document.querySelectorAll('div,article,section,p,li,blockquote'));
  var leftCut = Math.min(190, vw * 0.22);   // DeepSeek history sidebar lives left of this
  var split = Math.max(leftCut + 80, vw * 0.42); // right-hand bubbles are user messages

  var seen = {};
  var cands = [];
  for (var i = 0; i < nodes.length; i++) {
    var el = nodes[i];
    var txt = clean(el && el.innerText);
    if (txt.length < 6 || txt.length > 12000) continue;
    if (UI.test(txt)) continue;
    if (txt.indexOf('给 DeepSeek 发送消息') >= 0) continue;
    if (txt.indexOf('内容由 AI 生成') >= 0) continue;
    var r = el.getBoundingClientRect();
    if (r.width < 50 || r.height < 8) continue;
    if (r.bottom < 0 || r.top > vh + 800) continue;
    if (r.left < leftCut) continue;
    if (r.top < 20) continue;                       // page header, not a message
    if (txt === pageTitle) continue;                // same header, matched by title

    // Keep the deepest element that owns the text, not its wrappers.
    var duplicated = false;
    for (var c = 0; c < el.children.length; c++) {
      var ct = clean(el.children[c].innerText);
      if (ct.length >= 6 && ct.length >= txt.length * 0.92) { duplicated = true; break; }
    }
    if (duplicated) continue;

    var key = txt.slice(0, 120);
    if (seen[key]) continue;
    seen[key] = 1;
    cands.push({ text: txt, left: r.left, top: r.top, w: r.width, h: r.height });
  }

  // Drop a giant wrapper that contains the whole chat column.
  var kept = cands.filter(function (c) { return !(c.h > vh * 0.88 && cands.length > 2); });
  if (kept.length) cands = kept;

  // Drop container elements whose text is just the concatenation of smaller candidates.
  cands = cands.filter(function (a, ai) {
    for (var bi = 0; bi < cands.length; bi++) {
      if (ai === bi) continue;
      var b = cands[bi];
      if (a.text.length > b.text.length + 20 && a.text.indexOf(b.text) >= 0) return false;
    }
    return true;
  });

  var messages = cands.map(function (c) {
    return {
      type: c.left > split ? 'user' : 'assistant',
      text: c.text,
      ts: Date.now(),
      source: 'dom'
    };
  });

  // Fallback 1: the scrollable chat container as one block of text.
  if (!messages.length) {
    var best = null;
    for (var j = 0; j < nodes.length; j++) {
      var node = nodes[j];
      var cs = window.getComputedStyle(node);
      var rr = node.getBoundingClientRect();
      if ((cs.overflowY === 'auto' || cs.overflowY === 'scroll') &&
          node.clientHeight > 200 &&
          node.scrollHeight > node.clientHeight + 40 &&
          rr.left >= leftCut && rr.width > 250) {
        if (!best || node.clientHeight > best.clientHeight) best = node;
      }
    }
    if (best) {
      var block = clean(best.innerText);
      if (block.length > 10) {
        messages = [{ type: 'assistant', text: block.slice(0, 20000), ts: Date.now(), source: 'scroll-fallback' }];
      }
    }
  }

  // Fallback 2: visible page text, so an export always produces something.
  if (!messages.length && bodyText.length > 20) {
    messages = [{ type: 'assistant', text: bodyText.slice(0, 20000), ts: Date.now(), source: 'body-fallback' }];
  }

  return {
    title: pageTitle,
    url: location.href,
    messages: messages.slice(0, 120),
    fetchedAt: Date.now(),
    diag: {
      vw: Math.round(vw),
      vh: Math.round(vh),
      bodyLen: bodyText.length,
      candidates: cands.length,
      preview: cands.slice(0, 10).map(function (c) {
        return {
          left: Math.round(c.left), top: Math.round(c.top),
          w: Math.round(c.w), h: Math.round(c.h),
          text: c.text.slice(0, 100)
        };
      })
    }
  };
}

// ---------- MAIN-world network hook (captures messages sent while the panel is open) ----------
function installCaptureHook() {
  if (window.__chatStoreHookInstalled) return;
  window.__chatStoreHookInstalled = true;
  var CHANNEL = '__chatstore_capture__';
  function emit(payload) {
    try { window.postMessage({ __chatstore: true, payload: payload }, '*'); } catch (e) {}
  }
  function textOf(content) {
    if (typeof content === 'string') return content;
    if (Array.isArray(content)) {
      return content.map(function (c) { return (c && c.text) || (c && c.content) || ''; }).join('');
    }
    return '';
  }
  function isChatUrl(url) {
    return /chat\.deepseek\.com\/api\/.*(chat|completion)/.test(url || '') ||
           /\/api\/v0\/chat\//.test(url || '');
  }
  var origFetch = window.fetch;
  window.fetch = function (input, init) {
    var url = typeof input === 'string' ? input : (input && input.url) || '';
    var method = (init && init.method) || (input && input.method) || 'GET';
    if (isChatUrl(url) && method !== 'GET') {
      try {
        var body = init && init.body ? (typeof init.body === 'string' ? JSON.parse(init.body) : init.body) : null;
        if (body && Array.isArray(body.messages)) {
          var last = body.messages[body.messages.length - 1];
          if (last && last.role === 'user') {
            emit({ type: 'user', text: textOf(last.content), ts: Date.now(), source: 'fetch-request' });
          }
        }
      } catch (e) {}
    }
    return origFetch.apply(this, arguments).then(function (resp) {
      try {
        if (isChatUrl(url) && resp && resp.body && resp.clone) {
          var reader = resp.clone().body.getReader();
          var decoder = new TextDecoder();
          var buffer = '';
          var collected = '';
          (function pump() {
            return reader.read().then(function (result) {
              if (result.done) {
                if (collected.trim()) emit({ type: 'assistant', text: collected.trim(), ts: Date.now(), source: 'fetch-stream' });
                return;
              }
              buffer += decoder.decode(result.value, { stream: true });
              var lines = buffer.split('\n');
              buffer = lines.pop() || '';
              for (var i = 0; i < lines.length; i++) {
                var line = lines[i].trim();
                if (line.indexOf('data:') !== 0) continue;
                var raw = line.slice(5).trim();
                if (!raw || raw === '[DONE]') continue;
                try {
                  var obj = JSON.parse(raw);
                  var choice = obj.choices && obj.choices[0];
                  var delta = choice && (choice.delta || choice.message);
                  if (delta && typeof delta.content === 'string') collected += delta.content;
                } catch (e) {}
              }
              return pump();
            });
          })().catch(function () {});
        }
      } catch (e) {}
      return resp;
    });
  };

  var OriginalXHR = window.XMLHttpRequest;
  function HookedXHR() {
    var xhr = new OriginalXHR();
    var currentUrl = '';
    var origOpen = xhr.open;
    xhr.open = function (method, url) { currentUrl = url || ''; return origOpen.apply(this, arguments); };
    var origSend = xhr.send;
    xhr.send = function (body) {
      if (isChatUrl(currentUrl) && body) {
        try {
          var data = typeof body === 'string' ? JSON.parse(body) : body;
          if (data && Array.isArray(data.messages)) {
            var last = data.messages[data.messages.length - 1];
            if (last && last.role === 'user') {
              emit({ type: 'user', text: textOf(last.content), ts: Date.now(), source: 'xhr-request' });
            }
          }
        } catch (e) {}
      }
      xhr.addEventListener('load', function () {
        try {
          if (!isChatUrl(currentUrl)) return;
          var raw = xhr.responseText || '';
          if (raw.indexOf('data:') === -1) return;
          var collected = '';
          raw.split('\n').forEach(function (line) {
            var t = line.trim();
            if (t.indexOf('data:') !== 0) return;
            var payload = t.slice(5).trim();
            if (!payload || payload === '[DONE]') return;
            try {
              var obj = JSON.parse(payload);
              var choice = obj.choices && obj.choices[0];
              var delta = choice && (choice.delta || choice.message);
              if (delta && typeof delta.content === 'string') collected += delta.content;
            } catch (e) {}
          });
          if (collected.trim()) emit({ type: 'assistant', text: collected.trim(), ts: Date.now(), source: 'xhr-response' });
        } catch (e) {}
      });
      return origSend.apply(this, arguments);
    };
    return xhr;
  }
  HookedXHR.prototype = OriginalXHR.prototype;
  window.XMLHttpRequest = HookedXHR;
}

async function findDeepSeekTab() {
  var tabs = await chrome.tabs.query({ active: true, currentWindow: true });
  var tab = tabs && tabs[0];
  if (tab && /chat\.deepseek\.com/.test(tab.url || '')) return tab;
  try {
    var all = await chrome.tabs.query({ url: 'https://chat.deepseek.com/*' });
    return (all && all[0]) || null;
  } catch (e) { return null; }
}

chrome.runtime.onMessage.addListener(function (msg, sender, sendResponse) {
  if (!msg || !msg.type) return;

  if (msg.type === 'CONTENT_READY' && sender.tab && sender.tab.id) {
    chrome.scripting.executeScript({
      target: { tabId: sender.tab.id },
      world: 'MAIN',
      func: installCaptureHook
    }).catch(function () {});
    return;
  }

  if (msg.type === 'FETCH_PAGE') {
    (async function () {
      var tab = await findDeepSeekTab();
      if (!tab) return { ok: false, error: 'No chat.deepseek.com tab found' };
      var results = await chrome.scripting.executeScript({
        target: { tabId: tab.id },
        func: extractConversationFromPage
      });
      var value = results && results[0] && results[0].result;
      if (!value) return { ok: false, error: 'Injection returned no result' };
      return { ok: true, data: value, tabId: tab.id };
    })().then(function (r) {
      try { sendResponse(r); } catch (e) {}
    }).catch(function (e) {
      try { sendResponse({ ok: false, error: String(e && e.message || e) }); } catch (x) {}
    });
    return true; // keep the message channel open for the async response
  }

  if (msg.type === 'PING_PAGE') {
    findDeepSeekTab().then(function (tab) {
      try { sendResponse({ ok: !!tab, url: tab && tab.url }); } catch (e) {}
    });
    return true;
  }
});
