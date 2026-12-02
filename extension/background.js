// background.js — MV3 service worker: side panel wiring + MAIN-world API hook injection.

chrome.runtime.onInstalled.addListener(() => {
  try { chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true }); } catch (e) {}
});

chrome.action.onClicked.addListener(async (tab) => {
  try { await chrome.sidePanel.open({ tabId: tab.id }); } catch (e) {}
});

// Injected into the page's MAIN world so it can observe DeepSeek's fetch/XHR traffic.
// It only READS responses; it never modifies requests or talks to any external server.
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

  // ---- fetch hook ----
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

  // ---- XHR hook ----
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

chrome.runtime.onMessage.addListener(function (msg, sender, sendResponse) {
  if (msg && msg.type === 'CONTENT_READY' && sender.tab && sender.tab.id) {
    chrome.scripting.executeScript({
      target: { tabId: sender.tab.id },
      world: 'MAIN',
      func: installCaptureHook
    }).catch(function () {});
  }
});
