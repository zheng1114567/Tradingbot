// src/advanced_trading_agent/web/static/sidebar.js
// Left-side collapsible conversation history panel.

import { escapeHtml, md } from './utils.js';
import { apiFetch } from './api.js';

const CONV_ENDPOINT = '/api/v1/roundtable/conversations';

let allConversations = []; // 全量会话缓存

/**
 * Render a single conversation item in the sidebar list.
 */
function renderConvItem(conv) {
  const id = conv.id || '';
  const title = conv.title || '(无标题)';
  const count = conv.count || 0;
  const lastActive = conv.last_active || '';
  const shortDate = lastActive ? lastActive.slice(0, 16).replace('T', ' ') : '';
  return `
    <div class="sb-conv" data-conv-id="${escapeHtml(id)}">
      <div class="sb-conv-main">
        <div class="sb-conv-title" title="${escapeHtml(title)}">${escapeHtml(title)}</div>
        <div class="sb-conv-meta">${shortDate} · ${count} 条</div>
      </div>
      <button class="sb-conv-del" data-del-id="${escapeHtml(id)}" title="删除" aria-label="删除会话">
        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="3 6 5 6 21 6"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/></svg>
      </button>
    </div>`;
}

/**
 * Render the full sidebar panel content.
 */
function renderSidebarContent(conversations) {
  if (!conversations || conversations.length === 0) {
    return `
      <div class="sb-empty">
        <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>
        <span>暂无历史会话</span>
      </div>`;
  }
  return `<div class="sb-list">${conversations.map(renderConvItem).join('')}</div>`;
}

/**
 * Render conversation detail view.
 */
function renderConvDetail(entries, convId) {
  if (!entries || entries.length === 0) {
    return `<div class="sb-empty"><span>该会话无内容</span></div>`;
  }
  const items = entries.map((e, i) => {
    const q = escapeHtml(e.question || '');
    const a = md(String(e.answer || '')); // 历史回答 Markdown 渲染
    const ts = e.ts ? e.ts.slice(0, 16).replace('T', ' ') : '';
    return `
      <div class="sb-detail-item">
        <div class="sb-detail-head">
          <span class="sb-detail-idx">#${i + 1}</span>
          <span class="sb-detail-ts">${ts}</span>
        </div>
        <div class="sb-detail-q">Q: ${q}</div>
        <div class="sb-detail-a markdown-body">${a}</div>
      </div>`;
  }).join('');
  return `
    <div class="sb-detail">
      <button class="sb-back-btn" id="sbBackBtn">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="15 18 9 12 15 6"/></svg>
        返回列表
      </button>
      <button class="sb-resume-btn" id="sbResumeBtn" data-conv-id="${escapeHtml(convId)}">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>
        继续对话
      </button>
      ${items}
    </div>`;
}

/**
 * 切换侧边栏折叠态 (2026-08-11 D1): 顶栏历史按钮 (桌面端) 与侧边栏自身
 * toggle 共用同一入口 — 折叠态样式/持久化/aria 语义单一事实源。幂等。
 */
export function toggleSidebar() {
  const sidebar = document.getElementById('sidebar');
  if (!sidebar) return;
  sidebar.classList.toggle('is-collapsed');
  const isCollapsed = sidebar.classList.contains('is-collapsed');
  const toggleBtn = document.getElementById('sidebarToggle');
  if (toggleBtn) toggleBtn.setAttribute('aria-expanded', isCollapsed ? 'false' : 'true');
  document.body.classList.toggle('sidebar-collapsed', isCollapsed);
  try { localStorage.setItem('qiandun_sidebar', isCollapsed ? 'collapsed' : 'expanded'); } catch (e) {}
}

/**
 * Initialize the sidebar: load conversations, bind events.
 * @param {object} callbacks - { onConvClick, onConvDelete }
 */
export function initSidebar(callbacks = {}) {
  const sidebar = document.getElementById('sidebar');
  const toggleBtn = document.getElementById('sidebarToggle');
  if (!sidebar || !toggleBtn) return;

  // Toggle collapse (共用 toggleSidebar — 桌面端顶栏历史按钮也走它)
  toggleBtn.addEventListener('click', toggleSidebar);

  // Restore state
  try {
    const saved = localStorage.getItem('qiandun_sidebar');
    if (saved === 'collapsed') {
      sidebar.classList.add('is-collapsed');
      document.body.classList.add('sidebar-collapsed');
      toggleBtn.setAttribute('aria-expanded', 'false');
    }
  } catch (e) {}

  loadConversationList();
}

/**
 * Fetch and render conversation list.
 */
export async function loadConversationList() {
  const pane = document.getElementById('sidebarPane');
  if (!pane) return;
  pane.innerHTML = '<div class="pane-loading skeleton">加载中…</div>';

  try {
    // apiFetch 解包 {ok,data:{items}} 信封
    const payload = await apiFetch(CONV_ENDPOINT);
    allConversations = (payload && payload.items) || [];
    renderList(pane);
  } catch (e) {
    pane.innerHTML = `<div class="sb-empty"><span>加载失败: ${escapeHtml(e.message)}</span></div>`;
  }
}

/** 渲染会话列表. */
function renderList(pane) {
  pane.innerHTML = renderSidebarContent(allConversations);
  bindListEvents();
}

/**
 * Bind click events on conversation list items.
 */
function bindListEvents() {
  // Click to view detail
  document.querySelectorAll('.sb-conv').forEach(el => {
    el.addEventListener('click', async (e) => {
      // Don't trigger if clicking delete button
      if (e.target.closest('.sb-conv-del')) return;
      const convId = el.dataset.convId;
      if (!convId) return;
      await showConvDetail(convId);
    });
  });

  // Delete buttons
  document.querySelectorAll('.sb-conv-del').forEach(btn => {
    btn.addEventListener('click', async (e) => {
      e.stopPropagation();
      const convId = btn.dataset.delId;
      if (!convId) return;
      await deleteConversation(convId);
    });
  });
}

/**
 * Show conversation detail.
 */
async function showConvDetail(convId) {
  const pane = document.getElementById('sidebarPane');
  if (!pane) return;
  pane.innerHTML = '<div class="pane-loading skeleton">加载中…</div>';

  try {
    const payload = await apiFetch(`${CONV_ENDPOINT}/${encodeURIComponent(convId)}`);
    pane.innerHTML = renderConvDetail((payload && payload.items) || [], convId);

    const backBtn = document.getElementById('sbBackBtn');
    if (backBtn) {
      backBtn.addEventListener('click', () => loadConversationList());
    }
    const resumeBtn = document.getElementById('sbResumeBtn');
    if (resumeBtn) {
      resumeBtn.addEventListener('click', () => {
        const cid = resumeBtn.dataset.convId;
        if (cid) {
          // 全局事件: main.js 监听 ata:load-conversation 恢复会话到主聊天区
          window.dispatchEvent(
            new CustomEvent('ata:load-conversation', { detail: { conversation_id: cid } })
          );
        }
      });
    }
  } catch (e) {
    pane.innerHTML = `<div class="sb-empty"><span>加载失败: ${escapeHtml(e.message)}</span></div>`;
  }
}

/**
 * Delete a conversation and refresh list.
 */
async function deleteConversation(convId) {
  try {
    await apiFetch(`${CONV_ENDPOINT}/${encodeURIComponent(convId)}`, { method: 'DELETE' });
    await loadConversationList();
  } catch (e) {
    console.error('Failed to delete conversation:', e);
  }
}
