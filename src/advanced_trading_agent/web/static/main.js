// src/advanced_trading_agent/web/static/main.js
// Entry point — orchestrates chat / timeline / popover / drawer modules.

import { connectSSE } from './sse.js';
import { appendUserMessage, appendAssistantPlaceholder, initComposer, scrollToBottom, injectWelcome, removeWelcome } from './chat.js';
import { renderRoleNode, renderRoundDivider, renderModeratorQuestion, renderVerdictCard, renderFinalReply } from './timeline.js';
import { renderPopover, initPopover } from './popover.js';
import { renderApiKeySection, initDrawer } from './drawer.js';

const CONV_ENDPOINT = '/api/v1/roundtable/run';
const SSE_ENDPOINT = '/api/v1/roundtable/stream';

let currentConvId = null;
let sseHandle = null;

async function sendMessage(text) {
  removeWelcome();
  appendUserMessage(text);
  const placeholderId = `conv-${Date.now()}`;
  appendAssistantPlaceholder(placeholderId);
  currentConvId = placeholderId;

  try {
    const resp = await fetch(CONV_ENDPOINT, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ message: text, conversation_id: currentConvId }),
    });
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const json = await resp.json();
    currentConvId = json.conversation_id || currentConvId;
    if (sseHandle) sseHandle.close();
    sseHandle = subscribeToSSE();
  } catch (e) {
    replacePlaceholder(currentConvId, `<div class="bubble">错误：${e.message}</div>`);
  }
}

function subscribeToSSE() {
  return connectSSE(`${SSE_ENDPOINT}?conversation_id=${currentConvId}`, onSSEEvent);
}

function onSSEEvent(ev) {
  const container = document.querySelector(`[data-conversation-id="${currentConvId}"]`);
  if (!container) return;

  switch (ev.type) {
    case 'conversation_started':
      container.insertAdjacentHTML('beforeend', renderThinkHeader(ev));
      break;
    case 'agent_evidence':
      container.insertAdjacentHTML('beforeend', renderRoleNode(ev));
      scrollToBottom();
      break;
    case 'moderator_question':
      container.insertAdjacentHTML('beforeend', renderModeratorQuestion(ev.text, ev.timestamp));
      scrollToBottom();
      break;
    case 'round_divider':
      container.insertAdjacentHTML('beforeend', renderRoundDivider(ev.round));
      scrollToBottom();
      break;
    case 'verdict':
      container.insertAdjacentHTML('beforeend', renderVerdictCard(ev));
      scrollToBottom();
      break;
    case 'final_reply':
      container.insertAdjacentHTML('beforeend', renderFinalReply(ev));
      scrollToBottom();
      removePlaceholder();
      break;
    case 'error':
      container.insertAdjacentHTML('beforeend', `<div class="callout warn">⚠ ${ev.message || 'Unknown error'}</div>`);
      scrollToBottom();
      removePlaceholder();
      break;
  }
}

function renderThinkHeader(ev) {
  return `
    <article class="think-card">
      <header class="think-head">
        <span class="brain"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="6" r="1.5"/><circle cx="9" cy="12" r="1.5"/><circle cx="15" cy="12" r="1.5"/><circle cx="12" cy="18" r="1.5"/><path d="M12 7.5v3M10.5 13.5l1.5 3M13.5 13.5l-1.5 3"/></svg></span>
        <h3>深度思考 · 圆桌会议</h3>
        <span class="status">进行中</span>
      </header>
      <div class="vote-bar">${(ev.agents || []).map(renderVoteChip).join('')}</div>
    </article>`;
}

function renderVoteChip({ role, stance }) {
  return `<span class="vote-chip" data-role="${role}"><span class="role-dot">${role[0].toUpperCase()}</span>${role}<span class="stance-mark ${(stance || 'neutral').toLowerCase()}">●</span></span>`;
}

function removePlaceholder() {
  document.querySelectorAll('.bubble.placeholder').forEach(el => el.remove());
}

function replacePlaceholder(id, html) {
  const el = document.querySelector(`[data-conversation-id="${id}"] .bubble.placeholder`);
  if (el) el.outerHTML = html;
}

function initTheme() {
  // v6.6: theme toggle (light/dark) with localStorage persistence
  const STORAGE_KEY = 'qiandun-theme';
  const btn = document.getElementById('themeToggleBtn');
  if (!btn) return;
  const saved = (() => { try { return localStorage.getItem(STORAGE_KEY); } catch (e) { return null; } })();
  const initial = saved || 'light';
  const apply = (mode) => {
    document.documentElement.setAttribute('data-theme', mode);
    btn.setAttribute('aria-pressed', mode === 'dark' ? 'true' : 'false');
    btn.setAttribute('aria-label', mode === 'dark' ? '浅色' : '暗色');
    btn.setAttribute('title', mode === 'dark' ? '切换浅色' : '切换暗色');
    try { localStorage.setItem(STORAGE_KEY, mode); } catch (e) { /* ignore */ }
  };
  apply(initial);
  btn.addEventListener('click', () => {
    const cur = document.documentElement.getAttribute('data-theme') || 'light';
    apply(cur === 'dark' ? 'light' : 'dark');
  });
}

function loadDrawerContent() {
  // Fetch LLM config
  // Backend response shape: { data: { active_provider, api_key_masked, base_url, model, providers: [{id, name, default_model}] } }
  fetch('/api/v1/system/llm-config')
    .then(r => r.ok ? r.json() : { data: null })
    .then(json => {
      const cfg = json && json.data ? json.data : {};
      // Use backend's provider list if present, else fallback to hardcoded
      const fallback = [
        { id: 'minimax',   name: 'MiniMax' },
        { id: 'openai',    name: 'OpenAI' },
        { id: 'anthropic', name: 'Anthropic' },
        { id: 'deepseek',  name: 'DeepSeek' },
      ];
      const backendProviders = cfg.providers || fallback;
      const byId = Object.fromEntries(backendProviders.map(p => [p.id, p]));
      const providers = fallback.map(fb => {
        const bp = byId[fb.id] || {};
        return {
          id: fb.id,
          name: bp.name || fb.name,
          meta: bp.default_model || '',
          active: cfg.active_provider === fb.id,
        };
      });
      const llmPane = document.getElementById('llmPane');
      if (llmPane) {
        llmPane.innerHTML = renderApiKeySection({
          providers,
          apiKey: cfg.api_key_masked || '',
          baseUrl: cfg.base_url || '',
        });
      }
    }).catch(() => {
      const llmPane = document.getElementById('llmPane');
      if (llmPane) llmPane.innerHTML = '<div class="card">无法加载 LLM 配置</div>';
    });

  // Fetch data collection status
  // Backend response shape: { data: { trade_date, overall_status, coverage, probes, ... } }
  fetch('/api/v1/data/health')
    .then(r => r.ok ? r.json() : { data: null })
    .then(json => {
      const data = json && json.data ? json.data : { overall_status: 'unknown' };
      const dataPane = document.getElementById('dataPane');
      if (dataPane) {
        dataPane.innerHTML = renderPopover({
          date: data.trade_date,
          topN: data.top_n || 10,
          steps: data.steps || [],
          failures: data.failures || [],
          state: data.overall_status || 'unknown',
        });
      }
    }).catch(() => {
      const dataPane = document.getElementById('dataPane');
      if (dataPane) dataPane.innerHTML = '<div class="card">无法加载数据状态</div>';
    });
}

document.addEventListener('DOMContentLoaded', () => {
  initComposer(sendMessage);
  initDrawer(loadDrawerContent);
  initPopover();
  injectWelcome();
  initTheme();
});
