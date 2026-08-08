// src/advanced_trading_agent/web/static/memory-panel.js
// Memory management panel for the drawer "记忆" tab.

import { escapeHtml } from './utils.js';
import { apiFetch } from './api.js';

const DECISIONS_ENDPOINT = '/api/v1/memory/decisions';
const CONVERSATIONS_ENDPOINT = '/api/v1/memory/conversations';
const SUMMARIES_ENDPOINT = '/api/v1/memory/summaries';
const SUMMARIZE_ENDPOINT = '/api/v1/memory/summarize';
const CLEAR_ENDPOINT = '/api/v1/memory/clear';

/**
 * Render a single decision entry.
 */
function renderDecision(entry) {
  const ts = entry.created_at
    ? entry.created_at.slice(0, 16).replace('T', ' ')
    : '';
  const ticker = entry.ticker || '';
  const decision = entry.decision || '';
  const reasoning = entry.reasoning || entry.summary || '';
  const stanceClass = (decision || '').toLowerCase();
  return `
    <div class="mem-decision">
      <div class="mem-decision-head">
        <span class="mem-ts">${escapeHtml(ts)}</span>
        ${ticker ? `<span class="mem-ticker">${escapeHtml(ticker)}</span>` : ''}
        ${decision ? `<span class="mem-stance ${escapeHtml(stanceClass)}">${escapeHtml(decision)}</span>` : ''}
      </div>
      ${reasoning ? `<div class="mem-reasoning">${escapeHtml(reasoning)}</div>` : ''}
    </div>`;
}

/**
 * Render a memory conversation group (会话记忆区块).
 */
function renderConversationGroup(group) {
  const title = group.title || group.id || '(无标题)';
  const ts = group.last_active ? group.last_active.slice(0, 16).replace('T', ' ') : '';
  const kinds = (group.kinds || []).join(', ');
  const cid = group.id || '';
  return `
    <div class="mem-conv" data-conv-id="${escapeHtml(cid)}" title="点击恢复到该会话 (${escapeHtml(title)})">
      <div class="mem-conv-title" title="${escapeHtml(title)}">${escapeHtml(title)}</div>
      <div class="mem-conv-meta">${escapeHtml(ts)} · ${group.count || 0} 条${kinds ? ` · ${escapeHtml(kinds)}` : ''} · 点击恢复</div>
    </div>`;
}

/**
 * Render a single memory summary entry.
 */
function renderSummary(item) {
  const title = item.title || item.group_key || '(无标题)';
  const summary = item.summary || item.content || '';
  const ts = item.created_at
    ? item.created_at.slice(0, 16).replace('T', ' ')
    : '';
  const count = item.count || item.entry_count || 0;
  return `
    <div class="mem-summary">
      <div class="mem-summary-head">
        <span class="mem-summary-title">${escapeHtml(title)}</span>
        <span class="mem-summary-meta">${ts}${count ? ` · ${count} 条` : ''}</span>
      </div>
      ${summary ? `<div class="mem-summary-body">${escapeHtml(summary)}</div>` : ''}
    </div>`;
}

/**
 * Render the full memory pane content.
 */
export function renderMemoryPane(decisions, count, conversations, summaries) {
  const listHtml = (decisions && decisions.length > 0)
    ? decisions.map(renderDecision).join('')
    : '<div class="mem-empty">暂无决策记录</div>';
  const convHtml = (conversations && conversations.length > 0)
    ? conversations.map(renderConversationGroup).join('')
    : '<div class="mem-empty">暂无会话记忆</div>';
  const summaryHtml = (summaries && summaries.length > 0)
    ? summaries.map(renderSummary).join('')
    : '<div class="mem-empty">暂无记忆总结</div>';

  return `
    <div class="mem-pane">
      <div class="mem-header">
        <div class="mem-header-info">
          <span class="mem-count">${count || 0} 条决策</span>
        </div>
        <button class="mem-new-conv-btn" id="memNewConvBtn" title="新开一个对话窗口">
          <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 5v14M5 12h14"/></svg>
          新建对话
        </button>
        <button class="mem-clear-btn" id="memClearBtn" title="清除所有记忆">
          <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="3 6 5 6 21 6"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/></svg>
          清除记忆
        </button>
      </div>
      <div class="mem-section-title">记忆总结</div>
      <div class="mem-list" id="memSummariesList">${summaryHtml}</div>
      <div class="mem-summarize-actions">
        <button class="mem-summarize-btn" id="memSummarizeBtn" title="基于当前记忆生成总结">
          <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2v4M12 18v4M4.93 4.93l2.83 2.83M16.24 16.24l2.83 2.83M2 12h4M18 12h4M4.93 19.07l2.83-2.83M16.24 7.76l2.83-2.83"/></svg>
          生成总结
        </button>
        <span class="mem-summarize-status" id="memSummarizeStatus"></span>
      </div>
      <div class="mem-section-title">近期裁定</div>
      <div class="mem-list">${listHtml}</div>
      <div class="mem-section-title">会话记忆</div>
      <div class="mem-list">${convHtml}</div>
    </div>`;
}

/**
 * Load memory decisions + conversation groups and render into the memory pane.
 */
export async function loadMemoryPane() {
  const pane = document.getElementById('memoryPane');
  if (!pane) return;
  pane.innerHTML = '<div class="pane-loading skeleton">加载中…</div>';

  try {
    // 并行拉取决策、会话记忆与总结; 会话/总结拉取失败不阻断主面板
    const [decisionsPayload, conversationsPayload, summariesPayload] = await Promise.all([
      apiFetch(DECISIONS_ENDPOINT),
      apiFetch(CONVERSATIONS_ENDPOINT).catch(() => null),
      apiFetch(SUMMARIES_ENDPOINT).catch(() => null),
    ]);
    const payload = decisionsPayload || {};
    const conversations = (conversationsPayload && conversationsPayload.items) || [];
    const summaries = (summariesPayload && summariesPayload.items) || [];
    pane.innerHTML = renderMemoryPane(payload.items || [], payload.count || 0, conversations, summaries);
    bindClearButton();
    bindNewConversation();
    bindSummarizeButton();
    bindConversationResume();
  } catch (e) {
    pane.innerHTML = `<div class="mem-empty">加载失败: ${escapeHtml(e.message)}</div>`;
  }
}

/**
 * 2026-08-11: 记忆面板会话组点击 → 恢复该会话到主聊天区 (md 渲染 + 可追问)。
 * 与 sidebar 的“继续对话”一致, 通过 window 事件交给 main.js 处理。
 */
function bindConversationResume() {
  const pane = document.getElementById('memoryPane');
  if (!pane) return;
  pane.querySelectorAll('.mem-conv[data-conv-id]').forEach((el) => {
    el.addEventListener('click', () => {
      const cid = el.dataset.convId;
      if (cid) {
        window.dispatchEvent(
          new CustomEvent('ata:load-conversation', { detail: { conversation_id: cid } })
        );
      }
    });
  });
}

/**
 * Bind the “＋ 新建对话” button — new conversation window.
 * Emits a window event consumed by main.js (closes SSE, resets chat).
 */
function bindNewConversation() {
  const btn = document.getElementById('memNewConvBtn');
  if (!btn) return;
  btn.addEventListener('click', () => {
    window.dispatchEvent(new CustomEvent('ata:new-conversation'));
    // 关闭抽屉, 让用户看到新对话窗口
    const closeBtn = document.getElementById('drawerClose');
    if (closeBtn) closeBtn.click();
  });
}

/**
 * Bind the "生成总结" button — triggers POST /api/v1/memory/summarize.
 */
function bindSummarizeButton() {
  const btn = document.getElementById('memSummarizeBtn');
  if (!btn) return;
  btn.addEventListener('click', async () => {
    const statusEl = document.getElementById('memSummarizeStatus');
    btn.disabled = true;
    btn.textContent = '生成中…';
    if (statusEl) statusEl.textContent = '';
    try {
      // 2026-08-08: use_llm=true 让后端真调 LLM 生成总结 (不再走 deterministic 降级)。
      // 后端缺 key 时会返回 503 + 明确错误, 提示给用户去抽屉配 key。
      await apiFetch(`${SUMMARIZE_ENDPOINT}?max_groups=10&use_llm=true`, {
        method: 'POST',
      });
      if (statusEl) statusEl.textContent = '总结生成完成';
      // Reload summaries list
      const summariesPayload = await apiFetch(SUMMARIES_ENDPOINT).catch(() => null);
      const summaries = (summariesPayload && summariesPayload.items) || [];
      const listEl = document.getElementById('memSummariesList');
      if (listEl) {
        listEl.innerHTML = summaries.length > 0
          ? summaries.map(renderSummary).join('')
          : '<div class="mem-empty">暂无记忆总结</div>';
      }
    } catch (e) {
      if (statusEl) statusEl.textContent = `生成失败: ${e.message}`;
    } finally {
      btn.disabled = false;
      btn.innerHTML = `
        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2v4M12 18v4M4.93 4.93l2.83 2.83M16.24 16.24l2.83 2.83M2 12h4M18 12h4M4.93 19.07l2.83-2.83M16.24 7.76l2.83-2.83"/></svg>
        生成总结`;
    }
  });
}

/**
 * Bind the clear memory button.
 */
function bindClearButton() {
  const btn = document.getElementById('memClearBtn');
  if (!btn) return;
  btn.addEventListener('click', async () => {
    if (!confirm('确定清除所有记忆？此操作不可撤销。')) return;
    btn.disabled = true;
    btn.textContent = '清除中…';
    try {
      await apiFetch(CLEAR_ENDPOINT, { method: 'DELETE' });
      // Reload the pane
      await loadMemoryPane();
      // Also notify sidebar to refresh
      const sidebarPane = document.getElementById('sidebarPane');
      if (sidebarPane) {
        import('./sidebar.js').then(mod => mod.loadConversationList());
      }
    } catch (e) {
      btn.disabled = false;
      btn.textContent = '清除记忆';
      console.error('Failed to clear memory:', e);
    }
  });
}

/**
 * Render system status pane content.
 */
export function renderSystemStatus(data) {
  const status = data.status || 'unknown';
  const provider = data.llm_provider || '-';
  const model = data.llm_model || '-';
  const statusClass = status === 'ok' ? 'status-ok' : 'status-warn';
  const statusLabel = status === 'ok' ? '正常' : status;
  const version = data.version || '-';
  const uptime = data.uptime || '';
  const tradeDate = data.trade_date || '';

  return `
    <div class="card">
      <div class="card-title">
        <span>系统状态</span>
        <span class="${statusClass}">${escapeHtml(statusLabel)}</span>
      </div>
      <div class="sys-info-grid">
        <div class="sys-info-row">
          <span class="sys-label">LLM Provider</span>
          <span class="sys-value">${escapeHtml(provider)}</span>
        </div>
        <div class="sys-info-row">
          <span class="sys-label">Model</span>
          <span class="sys-value mono">${escapeHtml(model)}</span>
        </div>
        ${tradeDate ? `<div class="sys-info-row">
          <span class="sys-label">交易日</span>
          <span class="sys-value mono">${escapeHtml(tradeDate)}</span>
        </div>` : ''}
        <div class="sys-info-row">
          <span class="sys-label">版本</span>
          <span class="sys-value mono">${escapeHtml(version)}</span>
        </div>
        ${uptime ? `<div class="sys-info-row">
          <span class="sys-label">运行时间</span>
          <span class="sys-value mono">${escapeHtml(uptime)}</span>
        </div>` : ''}
      </div>
    </div>
    <div class="card">
      <div class="card-title">就绪检查</div>
      <div id="systemReadiness" class="sys-info-grid">加载中…</div>
    </div>`;
}

/**
 * Load system status into the system pane.
 */
export async function loadSystemStatus() {
  const pane = document.getElementById('systemPane');
  if (pane) pane.innerHTML = '<div class="pane-loading skeleton">加载中…</div>';

  try {
    const data = await apiFetch('/api/v1/system/status');
    if (pane) pane.innerHTML = renderSystemStatus(data || {});
    // Update the topbar date pill with the resolved trade_date
    if (data && data.trade_date) {
      const dateEl = document.getElementById('dataDate');
      if (dateEl) dateEl.textContent = data.trade_date;
    }
    // 版本号单一来源: 后端 system/status → 页脚 badge (不再硬编码)
    if (data && data.version) {
      const versionEl = document.getElementById('appVersion');
      if (versionEl) versionEl.textContent = data.version;
    }
    // Load readiness checks asynchronously
    loadReadinessChecks();
  } catch (e) {
    if (pane) pane.innerHTML = `<div class="card">无法加载系统状态: ${escapeHtml(e.message)}</div>`;
  }
}

/**
 * Load readiness probe results into the system pane.
 */
async function loadReadinessChecks() {
  const el = document.getElementById('systemReadiness');
  if (!el) return;
  try {
    const resp = await fetch('/readyz');
    const json = await resp.json();
    const checks = json.checks || {};
    el.innerHTML = Object.entries(checks).map(([name, info]) => {
      const cls = info.ok ? 'status-ok' : 'status-warn';
      const label = info.ok ? '✓' : '✕';
      const detail = info.detail ? ` — ${escapeHtml(info.detail)}` : '';
      return `<div class="sys-info-row"><span class="sys-label">${escapeHtml(name)}</span><span class="sys-value ${cls}">${label}${detail}</span></div>`;
    }).join('');
  } catch {
    el.textContent = '无法加载就绪检查';
  }
}

/**
 * Render cache refresh button for the data pane.
 * Returns HTML string to append after existing data pane content.
 */
export function renderCacheRefreshButton() {
  return `
    <div class="cache-refresh">
      <button class="cache-refresh-btn" id="cacheRefreshBtn">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="23 4 23 10 17 10"/><polyline points="1 20 1 14 7 14"/><path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15"/></svg>
        刷新数据缓存
      </button>
      <div class="cache-refresh-status" id="cacheRefreshStatus"></div>
    </div>`;
}

/**
 * Bind cache refresh button events.
 */
export function bindCacheRefresh() {
  const btn = document.getElementById('cacheRefreshBtn');
  if (!btn) return;
  btn.addEventListener('click', async () => {
    btn.disabled = true;
    const statusEl = document.getElementById('cacheRefreshStatus');
    if (statusEl) statusEl.textContent = '正在刷新…';

    try {
      const json = await apiFetch('/api/v1/data/cache/refresh', {
        method: 'POST',
        body: { live_confirmed: true },
      });
      if (json.type === 'locked') {
        if (statusEl) statusEl.textContent = '需要确认 live 模式';
        if (statusEl) statusEl.className = 'cache-refresh-status warn';
      } else if (json.type === 'ok') {
        if (statusEl) statusEl.textContent = `刷新完成 (${json.trade_date || ''})`;
        if (statusEl) statusEl.className = 'cache-refresh-status ok';
      } else if (json.type === 'non_trading_day') {
        if (statusEl) statusEl.textContent = '非交易日';
        if (statusEl) statusEl.className = 'cache-refresh-status warn';
      } else {
        if (statusEl) statusEl.textContent = json.detail || '刷新失败';
        if (statusEl) statusEl.className = 'cache-refresh-status error';
      }
    } catch (e) {
      if (statusEl) statusEl.textContent = `错误: ${e.message}`;
      if (statusEl) statusEl.className = 'cache-refresh-status error';
    } finally {
      btn.disabled = false;
    }
  });
}
