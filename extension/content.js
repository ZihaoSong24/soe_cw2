// content.js — Runs in DeepSeek page isolated world.
// Collects captured messages from the MAIN-world hook, scrapes DOM as fallback,
// and injects a small floating "Export XML" button into the page.

(function () {
  'use strict';
  var STORE_KEY = 'chatstore_captured';
  var CHANNEL = '__chatstore_capture__';

  // Let the service worker install the MAIN-world fetch/XHR hook.
  try { chrome.runtime.sendMessage({ type: 'CONTENT_READY' }); } catch (e) {}

  // Receive messages emitted by the MAIN-world hook.
  window.addEventListener('message', function (event) {
    if (event.source !== window) return;
    var data = event.data;
    if (!data || !data.__chatstore || !data.payload) return;
    var payload = data.payload;
    if (!payload.text || typeof payload.text !== 'string') return;
    try {
      chrome.storage.session.get(STORE_KEY, function (result) {
        var items = result[STORE_KEY] || [];
        // Deduplicate: same role + same text within 3 seconds.
        var dup = items.some(function (x) {
          return x.type === payload.type && x.text === payload.text && Math.abs(x.ts - payload.ts) < 3000;
        });
        if (!dup) {
          items.push({ type: payload.type, text: payload.text, ts: payload.ts || Date.now(), source: payload.source || 'hook' });
          if (items.length > 400) items = items.slice(-400);
          chrome.storage.session.set({ [STORE_KEY]: items });
        }
      });
    } catch (e) {}
  });

  // DOM scraping selectors — multiple strategies for DeepSeek's changing markup.
  var DOM_SELECTORS = [
    '[data-testid*="message"]',
    '[class*="message-content"]',
    '[class*="chat-message"]',
    '[class*="Message"]',
    'div[class*="assistant"]',
    'div[class*="user-message"]'
  ];

  function scrapeDOM() {
    var results = [];
    var seen = new Set();
    DOM_SELECTORS.forEach(function (selector) {
      try {
        var nodes = document.querySelectorAll(selector);
        nodes.forEach(function (node) {
          var text = (node.innerText || node.textContent || '').trim();
          if (!text || text.length < 2 || text.length > 8000) return;
          if (seen.has(text)) return;
          var cls = ((node.className && node.className.toString()) || '').toLowerCase();
          var role = /user|human|self/.test(cls) ? 'user' : /assistant|ai|bot|response/.test(cls) ? 'assistant' : 'unknown';
          results.push({ type: role, text: text, ts: Date.now(), source: 'dom' });
          seen.add(text);
        });
      } catch (e) {}
    });
    return results;
  }

  function titleFromPage() {
    var t = document.title || '';
    return t.replace(/\s*[-–|]\s*DeepSeek.*$/i, '').trim() || 'DeepSeek conversation';
  }

  function getConversation(callback) {
    chrome.storage.session.get(STORE_KEY, function (result) {
      var captured = result[STORE_KEY] || [];
      var dom = scrapeDOM();
      // Merge: prefer hook-captured messages, add DOM-only ones if hook is empty.
      var messages = captured.slice();
      if (!messages.length) messages = dom;
      callback({
        title: titleFromPage(),
        url: location.href,
        messages: messages.map(function (m) {
          return { type: m.type, text: m.text, ts: m.ts, source: m.source };
        }),
        fetchedAt: Date.now()
      });
    });
  }

  // Answer queries from side panel.
  chrome.runtime.onMessage.addListener(function (msg, sender, sendResponse) {
    if (!msg || !msg.type) return;
    if (msg.type === 'GET_CONVERSATION') {
      getConversation(function (data) { sendResponse({ ok: true, data: data }); });
      return true;
    }
    if (msg.type === 'PING') {
      sendResponse({ ok: true, url: location.href });
      return true;
    }
  });

  // Inject a floating export button into the DeepSeek page.
  function injectButton() {
    if (document.getElementById('chatstore-export-btn')) return;
    var btn = document.createElement('button');
    btn.id = 'chatstore-export-btn';
    btn.title = 'Export this DeepSeek conversation to XML (ChatStore)';
    btn.innerHTML = '<span style="font-size:15px">&#8681;</span> XML';
    btn.style.cssText = [
      'position:fixed', 'right:22px', 'bottom:96px', 'z-index:2147483000',
      'background:#0f766e', 'color:#fff', 'border:0', 'border-radius:22px',
      'padding:9px 15px', 'font:600 13px -apple-system,BlinkMacSystemFont,sans-serif',
      'cursor:pointer', 'box-shadow:0 6px 20px rgba(0,0,0,.28)'
    ].join(';');
    btn.addEventListener('mouseenter', function () { btn.style.background = '#0d9488'; });
    btn.addEventListener('mouseleave', function () { btn.style.background = '#0f766e'; });
    btn.addEventListener('click', function () {
      getConversation(function (data) {
        try { chrome.runtime.sendMessage({ type: 'EXPORT_XML_FROM_PAGE', data: data }); } catch (e) {}
      });
    });
    (document.body || document.documentElement).appendChild(btn);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', injectButton);
  } else {
    injectButton();
  }
  // Re-inject after SPA navigation.
  var observer = new MutationObserver(function () { injectButton(); });
  observer.observe(document.documentElement, { childList: true, subtree: true });
})();
