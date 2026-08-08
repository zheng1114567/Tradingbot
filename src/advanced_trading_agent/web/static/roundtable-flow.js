// src/advanced_trading_agent/web/static/roundtable-flow.js
// Roundtable preview / audit / confirm flow — connects chat input to the
// preview, audit (SSE), and confirm backend endpoints.

import { connectSSE } from './sse.js';
import { escapeHtml, debounce } from './utils.js';
import { scrollToBottom } from './chat.js';
import { apiFetch, unwrapEnvelope } from './api.js';

const PREVIEW_ENDPOINT = '/api/v1/roundtable/preview';
const AUDIT_ENDPOINT   = '/api/v1/roundtable/audit';
const CONFIRM_ENDPOINT = '/api/v1/roundtable/confirm';

// ─── Preview ────────────────────────────────────────────────────────

/**
 * Render a preview card showing intent classification + data scope.
 * @param {{ intent: string, confidence: number, data_scope: object, trade_date: string }} preview
 */
export function renderPreviewCard(preview) {
  // 2026-08-08: 后端 intent 是嵌套对象 {intent: "open", label: "开放问答", ...}
  // 不是字符串; 直接 str() 会变 [object Object]。优先取 label, 兜底 intent/id。
  let intentText = 'unknown';
  const rawIntent = preview.intent ?? preview.intent_class;
  if (typeof rawIntent === 'string') {
    intentText = rawIntent;
  } else if (rawIntent && typeof rawIntent === 'object') {
    intentText =
      rawIntent.label ||
      rawIntent.intent ||
      rawIntent.intent_class ||
      rawIntent.id ||
      JSON.stringify(rawIntent);
  }
  const confidence = preview.confidence != null ? Math.round(preview.confidence * 100) + '%' : '';
  // 防御性: preview.trade_date 偶尔是 object (后端偶发), 强校验类型
  const td = preview.trade_date;
  const tradeDate = typeof td === 'string'
    ? td
    : (td && typeof td === 'object' ? JSON.stringify(td) : '');
  const dataScope = preview.data_scope || {};
  const scopeItems = Object.entries(dataScope).map(([k, v]) => {
    const val = typeof v === 'object' ? JSON.stringify(v) : String(v);
    return `<div class="preview-scope-row"><span class="preview-scope-key">${escapeHtml(k)}</span><span class="preview-scope-val">${escapeHtml(val)}</span></div>`;
  }).join('');

  return `
    <div class="preview-card" data-preview-card>
      <div class="preview-head">
        <span class="preview-icon">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="8"/><path d="M21 21l-4.35-4.35"/></svg>
        </span>
        <span class="preview-intent">${escapeHtml(intentText)}</span>
        ${confidence ? `<span class="preview-confidence">${confidence}</span>` : ''}
      </div>
      ${tradeDate ? `<div class="preview-date">交易日: ${escapeHtml(tradeDate)}</div>` : ''}
      ${scopeItems ? `<div class="preview-scope">${scopeItems}</div>` : ''}
    </div>`;
}

/**
 * Initialize preview debounce on the composer textarea.
 * Calls GET /api/v1/roundtable/preview?q=... after 1s idle.
 * @param {HTMLElement} textarea
 * @param {HTMLElement} [previewContainer] - where to render the preview card
 */
export function initPreview(textarea, previewContainer) {
  if (!textarea) return;

  const fetchPreview = debounce(async (text) => {
    if (!text || text.length < 2) {
      if (previewContainer) previewContainer.innerHTML = '';
      return;
    }
    try {
      const params = new URLSearchParams({ q: text });
      // apiFetch 解包信封; preview 是 best-effort, 异常静默
      const preview = await apiFetch(`${PREVIEW_ENDPOINT}?${params.toString()}`);
      if (!preview || preview.type === 'error') return;
      if (previewContainer) {
        previewContainer.innerHTML = renderPreviewCard(preview);
      }
    } catch (_) {
      // Preview is best-effort; swallow errors silently
    }
  }, 1000);

  textarea.addEventListener('input', () => {
    fetchPreview(textarea.value.trim());
  });
}

// ─── Audit ──────────────────────────────────────────────────────────

/**
 * Render the audit panel with a trigger button and SSE result area.
 * @param {string} [containerId]
 * @returns {{ startAudit: (tradeDate?: string) => void }}
 */
export function renderAuditPanel(containerId = 'auditContainer') {
  return `
    <div class="audit-panel" data-audit-panel>
      <button class="audit-trigger-btn" id="auditTriggerBtn" type="button">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/></svg>
        数据审计
      </button>
      <div id="${containerId}" class="audit-result"></div>
    </div>`;
}

/**
 * Render audit result items.
 * @param {{ items: object[], status: string, message?: string }} data
 */
export function renderAuditResult(data) {
  const items = data.items || [];
  const status = data.status || 'unknown';
  const statusClass = `audit-status-${status}`;
  const statusLabel = status === 'ok' ? '数据充足' : status === 'degraded' ? '部分降级' : status === 'insufficient' ? '数据不足' : status;

  const itemsHtml = items.map(item => {
    const name = item.name || item.source || '';
    const itemStatus = item.status || '';
    const note = item.note || item.message || '';
    const cls = itemStatus === 'ok' ? 'audit-ok' : itemStatus === 'degraded' ? 'audit-warn' : 'audit-fail';
    return `
      <div class="audit-item ${cls}">
        <span class="audit-item-icon">${itemStatus === 'ok' ? '✓' : itemStatus === 'degraded' ? '⚠' : '✕'}</span>
        <span class="audit-item-name">${escapeHtml(name)}</span>
        ${note ? `<span class="audit-item-note">${escapeHtml(note)}</span>` : ''}
      </div>`;
  }).join('');

  return `
    <div class="audit-result-content ${statusClass}">
      <div class="audit-result-head">
        <span class="audit-result-status ${statusClass}">${statusLabel}</span>
      </div>
      ${data.message ? `<div class="audit-message">${escapeHtml(data.message)}</div>` : ''}
      <div class="audit-items">${itemsHtml}</div>
    </div>`;
}

/**
 * Initialize audit SSE. Returns a controller.
 * @param {string} [resultContainerId]
 * @returns {{ startAudit: (tradeDate?: string) => void, stopAudit: () => void }}
 */
export function initAudit(resultContainerId = 'auditResultContainer') {
  let sseHandle = null;

  function getResultEl() {
    return document.getElementById(resultContainerId);
  }

  function startAudit(tradeDate) {
    stopAudit();
    const el = getResultEl();
    if (el) el.innerHTML = '<div class="audit-loading">审计中…</div>';

    const body = { live_confirmed: true };
    if (tradeDate) body.trade_date = tradeDate;

    // Audit endpoint returns SSE (text/event-stream) on the happy path,
    // but plain JSON for locked/busy — dispatch on Content-Type.
    // JSON 分支会被全局信封包裹, 用 unwrapEnvelope 解包.
    fetch(AUDIT_ENDPOINT, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }).then(async (resp) => {
      if (!resp.ok) {
        if (el) el.innerHTML = `<div class="audit-error">审计请求失败 (HTTP ${resp.status})</div>`;
        return;
      }
      const ctype = resp.headers.get('content-type') || '';
      if (!ctype.includes('text/event-stream')) {
        let json;
        try {
          json = unwrapEnvelope(await resp.json());
        } catch (err) {
          if (el) el.innerHTML = `<div class="audit-error">${escapeHtml(err.message || '审计被拒绝')}</div>`;
          return;
        }
        if (json.type === 'locked') {
          if (el) el.innerHTML = `<div class="audit-error">${escapeHtml(json.message || '数据审计已锁定')}</div>`;
          return;
        }
        if (json.type === 'busy') {
          if (el) el.innerHTML = `<div class="audit-error">${escapeHtml(json.message || '已有采集在运行')}</div>`;
          return;
        }
        if (el) {
          el.innerHTML = renderAuditResult({
            items: json.items || json.snapshot?.items || [],
            status: json.status || 'ok',
            message: json.msg || json.message || '',
          });
        }
        return;
      }
      // SSE 流: data: {...} 逐行解析, 渲染进度 → data_source → 完成
      await streamAudit(resp.body, el);
    }).catch((err) => {
      if (el) el.innerHTML = `<div class="audit-error">审计错误: ${escapeHtml(err.message)}</div>`;
    });
  }

  /**
   * Read a POST-SSE response body line by line and dispatch audit events.
   */
  async function streamAudit(body, el) {
    const reader = body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const parts = buffer.split('\n');
      buffer = parts.pop() || '';
      for (const line of parts) {
        const trimmed = line.trim();
        if (!trimmed.startsWith('data:')) continue;
        const payload = trimmed.slice(5).trim();
        if (!payload || payload === '[DONE]') continue;
        let ev;
        try { ev = JSON.parse(payload); } catch { continue; }
        handleAuditEvent(ev, el);
      }
    }
  }

  /**
   * Render one audit SSE event into the result container.
   */
  function handleAuditEvent(ev, el) {
    if (!el) return;
    switch (ev.type) {
      case 'build_cache_progress':
        // 数据采集阶段: 显示进度而不是空白
        el.innerHTML = `<div class="audit-loading">正在采集数据: ${escapeHtml(ev.msg || ev.stage || '')}</div>`;
        break;
      case 'data_source':
        el.innerHTML = renderAuditResult({
          items: ev.items || ev.snapshot?.items || [],
          status: ev.status || 'ok',
          message: ev.msg || ev.message || '',
        });
        break;
      case 'audit_complete':
        break;
      case 'error':
        el.innerHTML = `<div class="audit-error">审计错误: ${escapeHtml(ev.message || '审计失败')}</div>`;
        break;
      default:
        break;
    }
  }

  function stopAudit() {
    if (sseHandle) { sseHandle.close(); sseHandle = null; }
  }

  return { startAudit, stopAudit };
}

/**
 * Bind the audit trigger button inside the data pane.
 * @param {ReturnType<typeof initAudit>} auditController
 */
export function bindAuditButton(auditController) {
  const btn = document.getElementById('auditTriggerBtn');
  if (!btn) return;
  btn.addEventListener('click', () => {
    btn.disabled = true;
    btn.textContent = '审计中…';
    auditController.startAudit();
    setTimeout(() => {
      btn.disabled = false;
      btn.textContent = '重新审计';
    }, 3000);
  });
}

// ─── Confirm ────────────────────────────────────────────────────────

/**
 * Render a "confirm to continue" card when roundtable signals data insufficient.
 * @param {{ session_token: string, message?: string }} data
 */
export function renderConfirmCard(data) {
  const token = data.session_token || '';
  const message = data.message || '数据准备未就绪，是否确认继续？';
  return `
    <div class="confirm-card" data-confirm-card data-session-token="${escapeHtml(token)}">
      <div class="confirm-icon">
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M10.29 3.86 1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>
      </div>
      <div class="confirm-body">
        <p class="confirm-message">${escapeHtml(message)}</p>
        <div class="confirm-actions">
          <button class="confirm-yes-btn" type="button" data-action="confirm">确认继续</button>
          <button class="confirm-no-btn" type="button" data-action="cancel">取消</button>
        </div>
      </div>
    </div>`;
}

/**
 * Initialize confirm flow — binds confirm/cancel buttons in the chat area.
 * Listens for SSE events that indicate data insufficient and shows confirm card.
 * @param {string} chatContainerId
 */
export function initConfirm(chatContainerId = 'chatScroll') {
  const container = document.getElementById(chatContainerId);
  if (!container) return;

  // Delegated click handler for confirm/cancel buttons
  container.addEventListener('click', async (e) => {
    const btn = e.target.closest('[data-action]');
    if (!btn) return;
    const card = btn.closest('[data-confirm-card]');
    if (!card) return;
    const token = card.dataset.sessionToken || '';

    if (btn.dataset.action === 'confirm') {
      btn.disabled = true;
      btn.textContent = '确认中…';
      try {
        const json = await apiFetch(CONFIRM_ENDPOINT, {
          method: 'POST',
          body: { session_token: token },
        });
        if (json.type === 'confirmed' && json.ok) {
          card.innerHTML = '<div class="confirm-done">✓ 已确认，数据就绪</div>';
        } else {
          card.innerHTML = `<div class="confirm-error">${escapeHtml(json.message || '确认失败')}</div>`;
        }
      } catch (err) {
        card.innerHTML = `<div class="confirm-error">确认错误: ${escapeHtml(err.message)}</div>`;
      }
    } else if (btn.dataset.action === 'cancel') {
      card.innerHTML = '<div class="confirm-done">已取消</div>';
    }
  });
}

/**
 * Show a confirm card in the chat area when the SSE stream signals data insufficient.
 * @param {{ session_token: string, message?: string }} data
 */
export function showConfirmInChat(data) {
  const container = document.getElementById('chatScroll');
  if (!container) return;
  container.insertAdjacentHTML('beforeend', `
    <div class="msg bot">
      <div class="avatar bot">AI</div>
      <div class="bubble">${renderConfirmCard(data)}</div>
    </div>`);
  scrollToBottom();
}
