// content.js — reads the visible DeepSeek conversation.
// Two sources: (1) MAIN-world network hook for messages sent/generated while the panel is open,
// (2) DOM scraping with layout + text heuristics that work despite DeepSeek's hashed CSS classes.
(function () {
  'use strict';
  var STORE_KEY = 'chatstore_captured';
  var captured = [];
  var seen = {};

  try { chrome.runtime.sendMessage({ type: 'CONTENT_READY' }); } catch (e) {}

  function keyOf(type, text) {
    return (type || '') + '|' + String(text || '').slice(0, 120);
  }

  function remember(payload) {
    if (!payload || typeof payload.text !== 'string') return;
    var text = payload.text.trim();
    if (text.length < 2) return;
    var type = payload.type === 'user' ? 'user' : 'assistant';
    var key = keyOf(type, text);
    if (seen[key]) return;
    seen[key] = 1;
    captured.push({ type: type, text: text, ts: payload.ts || Date.now(), source: payload.source || 'hook' });
    if (captured.length > 400) captured = captured.slice(-400);
    try { chrome.storage.session.set({ [STORE_KEY]: captured }); } catch (e) {}
  }

  window.addEventListener('message', function (event) {
    if (event.source !== window) return;
    var d = event.data;
    if (d && d.__chatstore && d.payload) remember(d.payload);
  });

  // Best-effort restore; never blocks the UI.
  try {
    chrome.storage.session.get(STORE_KEY, function (r) {
      var items = (r && r[STORE_KEY]) || [];
      items.forEach(function (m) {
        var k = keyOf(m.type, m.text);
        if (!seen[k]) { seen[k] = 1; captured.push(m); }
      });
    });
  } catch (e) {}

  // Short UI labels that are never conversation messages.
  var UI_LABEL = /^(复制|点赞|点踩|分享|朗读|重试|编辑|深度思考|联网搜索|发送消息|给 DeepSeek 发送消息|请求|停止|新对话|深度思考 \(R1\)$|内容由 AI 生成|仅供参考)/;

  function scrapeDOM() {
    var out = [];
    var localSeen = {};
    var nodes = document.querySelectorAll('div, article, section, p');
    var leftCut = Math.min(210, window.innerWidth * 0.2);
    var vw = window.innerWidth;
    for (var i = 0; i < nodes.length; i++) {
      var el = nodes[i];
      var txt = (el.innerText || '').trim();
      if (txt.length < 4 || txt.length > 12000) continue;
      if (UI_LABEL.test(txt)) continue;
      // Skip wrappers whose text is essentially just one child's text.
      var dup = false;
      for (var j = 0; j < el.children.length; j++) {
        var ct = (el.children[j].innerText || '').trim();
        if (ct.length >= 4 && ct.length >= txt.length * 0.9 && txt.indexOf(ct) >= 0) { dup = true; break; }
      }
      if (dup) continue;
      var rect = el.getBoundingClientRect();
      if (rect.width < 40 || rect.height < 8) continue;
      if (rect.left < leftCut) continue;                       // DeepSeek history sidebar
      if (rect.top > window.innerHeight + 400) continue;      // far below viewport
      var key = txt.slice(0, 80);
      if (localSeen[key] || seen[key]) continue;
      localSeen[key] = 1;
      // User bubbles sit to the right of the chat column; assistant replies span the left/width.
      var type = rect.left > vw * 0.45 ? 'user' : 'assistant';
      out.push({ type: type, text: txt, ts: Date.now(), source: 'dom' });
    }
    return out;
  }

  function titleFromPage() {
    var t = document.title || '';
    return t.replace(/\s*[-–|]\s*DeepSeek.*$/i, '').trim() || 'DeepSeek conversation';
  }

  function getConversation() {
    var dom = scrapeDOM();
    var messages = captured.slice();
    dom.forEach(function (m) {
      var k = keyOf(m.type, m.text);
      if (!seen[k]) { seen[k] = 1; messages.push(m); }
    });
    return {
      title: titleFromPage(),
      url: location.href,
      messages: messages.map(function (m) {
        return { type: m.type, text: m.text, ts: m.ts, source: m.source };
      }),
      fetchedAt: Date.now()
    };
  }

  // Synchronous reply — never leaves the side panel waiting.
  chrome.runtime.onMessage.addListener(function (msg, sender, sendResponse) {
    if (!msg || !msg.type) return;
    if (msg.type === 'GET_CONVERSATION') {
      try { sendResponse({ ok: true, data: getConversation() }); }
      catch (e) { sendResponse({ ok: true, data: { title: titleFromPage(), url: location.href, messages: [], fetchedAt: Date.now() } }); }
      return true;
    }
    if (msg.type === 'PING') { sendResponse({ ok: true, url: location.href }); return true; }
  });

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
      try { chrome.runtime.sendMessage({ type: 'EXPORT_XML_FROM_PAGE', data: getConversation() }); } catch (e) {}
    });
    (document.body || document.documentElement).appendChild(btn);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', injectButton);
  else injectButton();

  try {
    var observer = new MutationObserver(function () { injectButton(); });
    observer.observe(document.documentElement, { childList: true, subtree: true });
  } catch (e) {}
})();
