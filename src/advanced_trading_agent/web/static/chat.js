// src/advanced_trading_agent/web/static/chat.js
// Chat container — user/assistant message rendering + composer.
// 2026-08-08: chat UI 升级,借鉴 Flowbite Chat Bubble 设计 (chat-first v6.10+):
//   - 品牌 "盾" 头像 (替代普通 "AI"/"U" 字母)
//   - 消息 name + time 头部 (更像真实对话)
//   - 自动 URL → 链接预览卡片
//   - ai-progress-card 增加同名头部,与正式消息风格统一

import { md, escapeHtml, formatTime } from './utils.js';
import { apiFetch, ApiError } from './api.js';

const SHIELD_SVG = `
<svg viewBox="0 0 24 24" fill="currentColor" width="14" height="14" aria-hidden="true">
  <path d="M12 2L4 5v6c0 5 3.4 9.4 8 11 4.6-1.6 8-6 8-11V5l-8-3z"/>
</svg>`;

/** 用户头像 (品牌色渐变 + 首字母) */
function _userAvatar(text) {
  const initial = String(text || 'U').trim()[0] || 'U';
  return `<div class="avatar user" aria-label="用户">${escapeHtml(initial.toUpperCase())}</div>`;
}

/** AI 头像 (钱盾 logo - 渐变色 + 盾) */
function _botAvatar() {
  return `<div class="avatar bot" aria-label="钱盾·圆桌">${SHIELD_SVG}</div>`;
}

/** 抽取消息中的 URL (http/https), 最多 3 个, 渲染成预览卡片 */
function _extractUrls(text) {
  if (!text) return [];
  const matches = String(text).match(/https?:\/\/[^\s)<>"']+/g) || [];
  return matches.slice(0, 3).map((u) => u.replace(/[.,;:!?)]+$/, ''));
}

/** 简单 link preview 卡片 (没有 OG metadata, 用 hostname + 路径) */
function _renderLinkPreviews(urls) {
  if (!urls || urls.length === 0) return '';
  return `<div class="link-previews">${urls
    .map((u) => {
      try {
        const parsed = new URL(u);
        const host = parsed.hostname.replace(/^www\./, '');
        const path = (parsed.pathname || '').slice(0, 30);
        return `
          <a href="${escapeHtml(u)}" target="_blank" rel="noopener" class="link-preview">
            <div class="link-preview-favicon">
              <span class="link-preview-initial">${escapeHtml(host[0] || '?').toUpperCase()}</span>
            </div>
            <div class="link-preview-body">
              <div class="link-preview-host">${escapeHtml(host)}</div>
              <div class="link-preview-title">${escapeHtml((parsed.host || '') + path)}</div>
            </div>
            <svg class="link-preview-arrow" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
              <path d="M7 17 17 7M8 7h9v9"/>
            </svg>
          </a>`;
      } catch (e) {
        return '';
      }
    })
    .join('')}</div>`;
}

/**
 * ETF 列表卡片化 (2026-08-08)
 * 模式: <ul> 里 >= 2 个 <li> 形如 `<strong>159570.SZ</strong> ETF 名称<br>理由: ...`
 * 把这种 <ul> 升级为 `<ul class="etf-list">`, 每个匹配 <li> 重排为 etf-card 布局
 * (code chip + name + reason body)。不影响其它普通 markdown 列表。
 */
const _ETF_CODE_RE = /^\s*(\d{6}\.(?:SZ|SH))/;

function _enhanceEtfList(html) {
  if (!html || !/\d{6}\.(?:SZ|SH)/.test(html)) return html;

  const wrapper = document.createElement('div');
  wrapper.innerHTML = html;

  const lists = wrapper.querySelectorAll('ul');
  lists.forEach((ul) => {
    const items = Array.from(ul.children).filter((el) => el.tagName === 'LI');
    if (items.length < 2) return;

    const matched = items.filter((li) => {
      const strong = li.querySelector(':scope > strong');
      return strong && _ETF_CODE_RE.test(strong.textContent || '');
    });
    // 至少 2 条才视为 ETF 列表 (避免误判普通 markdown 列表)
    if (matched.length < 2) return;

    ul.classList.add('etf-list');
    matched.forEach((li) => {
      const strong = li.querySelector(':scope > strong');
      const codeMatch = (strong.textContent || '').match(_ETF_CODE_RE);
      const code = codeMatch ? codeMatch[1] : '';

      // 收集 strong 之后的所有兄弟节点文本, 拆 name + reason
      let nameText = '';
      let reasonText = '';
      const parts = [];
      let node = strong.nextSibling;
      while (node) {
        parts.push(node);
        node = node.nextSibling;
      }
      const combined = parts
        .map((n) => (n.nodeType === Node.TEXT_NODE ? n.textContent : n.textContent || ''))
        .join('')
        .replace(/\s+/g, ' ')
        .trim();
      const reasonIdx = combined.search(/理由\s*[:：]/);
      if (reasonIdx >= 0) {
        nameText = combined.slice(0, reasonIdx).trim();
        reasonText = combined.slice(reasonIdx).replace(/^理由\s*[:：]\s*/, '').trim();
      } else {
        // 没 "理由:" — 整段当 name
        nameText = combined;
      }

      li.classList.add('etf-item');
      li.innerHTML = `
        <div class="etf-card">
          <div class="etf-card-head">
            <span class="etf-chip">${escapeHtml(code)}</span>
            <span class="etf-name">${escapeHtml(nameText)}</span>
          </div>
          ${reasonText ? `<div class="etf-card-body">${escapeHtml(reasonText)}</div>` : ''}
        </div>`;
    });
  });

  return wrapper.innerHTML;
}

export function renderUserMessage(text) {
  const safe = String(text || '').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  const urls = _extractUrls(safe);
  const textHtml = md(safe);
  const linksHtml = _renderLinkPreviews(urls);
  return `
    <div class="msg user">
      ${_userAvatar(safe)}
      <div class="bubble-wrap user">
        <div class="msg-head">
          <span class="msg-name">你</span>
          <span class="msg-time">${formatTime(new Date())}</span>
        </div>
        <div class="bubble">${textHtml}</div>
        ${linksHtml}
      </div>
    </div>`;
}

// 2026-08-08: AI 实时阶段指示器 — 用户发问后,placeholder 不会傻等,而是
// 跟着 SSE 阶段切换 (思考 → 准备数据 → 工具调用 → 圆桌讨论 → 终裁)。
// 任何阶段都带 spinner + 进度,绝不让用户面对空白。
const PLACEHOLDER_STAGES = {
  thinking: { label: '正在分析问题…', icon: '💭' },
  data_prep: { label: '正在准备数据…', icon: '📊' },
  market: { label: 'Market Agent 分析市场…', icon: '📈' },
  event: { label: 'Event Agent 抓取事件…', icon: '📰' },
  analysis: { label: 'Analysis Agent 计算技术指标…', icon: '🔬' },
  risk: { label: 'Risk Agent 风控检查…', icon: '🛡️' },
  moderator: { label: 'Moderator 整合裁定…', icon: '🎯' },
  done: { label: '完成', icon: '✓' },
};

export function renderAssistantPlaceholder(conversationId) {
  return `
    <div class="msg bot" data-conversation-id="${conversationId}">
      ${_botAvatar()}
      <div class="bubble-wrap bot">
        <div class="msg-head">
          <span class="msg-name">钱盾</span>
          <span class="msg-time">${formatTime(new Date())}</span>
        </div>
        <div class="bubble placeholder ai-progress-card" data-stage="thinking">
          <div class="ai-progress-head">
            <span class="ai-progress-icon">💭</span>
            <span class="ai-progress-label">正在分析问题…</span>
            <span class="ai-progress-spinner"></span>
          </div>
          <div class="ai-progress-bar">
            <div class="ai-progress-bar-track">
              <div class="ai-progress-bar-fill"></div>
            </div>
            <span class="ai-progress-elapsed" data-elapsed>0s</span>
          </div>
          <div class="ai-thinking-detail" data-thinking-detail></div>
          <div class="ai-thinking-steps">
            <span class="thinking-step is-active" data-step="intent">🧠 意图分析</span>
            <span class="thinking-step" data-step="llm_reclassify">🤖 LLM 推理</span>
            <span class="thinking-step" data-step="data_route">📡 数据路由</span>
          </div>
          <div class="ai-progress-stages">
            <span class="stage" data-stage-key="data_prep">📊 数据</span>
            <span class="stage" data-stage-key="market">📈 市场</span>
            <span class="stage" data-stage-key="event">📰 事件</span>
            <span class="stage" data-stage-key="analysis">🔬 技术</span>
            <span class="stage" data-stage-key="risk">🛡️ 风控</span>
            <span class="stage" data-stage-key="moderator">🎯 终裁</span>
          </div>
        </div>
      </div>
    </div>`;
}

/** 更新 placeholder 阶段 (会被 SSE 事件触发) */
export function updateAssistantPlaceholderStage(stage) {
  const meta = PLACEHOLDER_STAGES[stage] || PLACEHOLDER_STAGES.thinking;
  const ph = document.querySelector('.ai-progress-card');
  if (!ph) return;
  ph.dataset.stage = stage;
  const icon = ph.querySelector('.ai-progress-icon');
  const label = ph.querySelector('.ai-progress-label');
  if (icon) icon.textContent = meta.icon;
  if (label) label.textContent = meta.label;
  // 标记完成的小阶段
  // 2026-08-11 FIX: stage 不在 6 大 stage 列表时不做“全标 done”副作用 —
  // 否则 thinking_progress 事件会把 6 大 stage 全标 is-done, 出现
  // “data-stage=thinking + 全 done”的视觉矛盾 (残留卡片截图根因之一)。
  const stageKeys = new Set(['data_prep', 'market', 'event', 'analysis', 'risk', 'moderator']);
  const stageEls = ph.querySelectorAll('.stage');
  if (!stageKeys.has(stage)) {
    if (stage === 'done') {
      // 最终态: 全部收拢为完成 (final_reply / 超时兜底期望)
      stageEls.forEach((el) => { el.classList.add('is-done'); el.classList.remove('is-active'); });
    }
    // 其余未知 stage (thinking 等): 不动 stage 状态
  } else {
    let activeFound = false;
    for (const el of stageEls) {
      const key = el.dataset.stageKey;
      if (key === stage) {
        el.classList.add('is-active');
        el.classList.remove('is-done');
        activeFound = true;
      } else if (!activeFound) {
        el.classList.add('is-done');
        el.classList.remove('is-active');
      } else {
        el.classList.remove('is-active', 'is-done');
      }
    }
  }
  // 离开 thinking 阶段后隐藏思考子步骤
  const thinkingSteps = ph.querySelector('.ai-thinking-steps');
  if (thinkingSteps) {
    thinkingSteps.style.display = (stage === 'thinking') ? '' : 'none';
  }
}

/** 更新 data_prep 阶段的耗时 (后端 build_cache_progress 推 elapsed_s) */
export function updateAssistantProgressElapsed(elapsedS) {
  const ph = document.querySelector('.ai-progress-card');
  if (!ph) return;
  const el = ph.querySelector('.ai-progress-elapsed');
  if (!el) return;
  const s = Math.max(0, Math.floor(Number(elapsedS) || 0));
  el.textContent = s < 60 ? `${s}s` : `${Math.floor(s / 60)}m${s % 60}s`;
}

// ── 2026-08-08: 思考阶段客户端计时器 + 子步骤更新 ──
// POST → SSE 建连有 1-3s gap,用户看到空白 spinner。客户端计时器
// 在 appendPlaceholder 时立即启动,不等 SSE 事件。
let _placeholderTimerId = null;
let _placeholderStartTime = 0;

// 2026-08-11: placeholder 总超时兜底 — SSE 连接保持 open 但无任何事件
// (后端 data_prep 扫描卡死 / LLM 调用挂起) 时, final_reply/error/ended/failed
// 都不会触发, 卡片会永久残留。到时派发 ata:placeholder-timeout, main.js 走
// 标准清理序列 + 超时重试卡。
const PLACEHOLDER_MAX_MS = 120000; // 120s: 圆桌 5 agent 流式通常 < 90s
let _placeholderTimeoutId = null;

function _formatElapsed(s) {
  s = Math.max(0, Math.floor(s));
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m${s % 60}s`;
}

/** 启动客户端计时器 — appendPlaceholder 后立即调用 */
export function startPlaceholderTimer() {
  stopPlaceholderTimer();
  _placeholderStartTime = Date.now();
  _updateElapsedDisplay();
  _placeholderTimerId = setInterval(_updateElapsedDisplay, 1000);
  clearTimeout(_placeholderTimeoutId);
  _placeholderTimeoutId = setTimeout(() => {
    _placeholderTimeoutId = null;
    try { window.dispatchEvent(new CustomEvent('ata:placeholder-timeout')); } catch (_) { /* 无 window (node 测试) 时静默 */ }
  }, PLACEHOLDER_MAX_MS);
}

/** 停止客户端计时器 — final_reply / error / placeholder 移除时调用 */
export function stopPlaceholderTimer() {
  if (_placeholderTimerId) {
    clearInterval(_placeholderTimerId);
    _placeholderTimerId = null;
  }
  if (_placeholderTimeoutId) {
    clearTimeout(_placeholderTimeoutId);
    _placeholderTimeoutId = null;
  }
}

function _updateElapsedDisplay() {
  const ph = document.querySelector('.ai-progress-card');
  if (!ph) return;
  const el = ph.querySelector('[data-elapsed]');
  if (!el) return;
  const elapsedS = Math.floor((Date.now() - _placeholderStartTime) / 1000);
  el.textContent = _formatElapsed(elapsedS);
}

/** 更新思考阶段子步骤 (意图分析 / LLM 推理 / 数据路由) */
export function updateThinkingSubStep(step) {
  const ph = document.querySelector('.ai-progress-card');
  if (!ph) return;
  const steps = ph.querySelectorAll('.thinking-step');
  let activeFound = false;
  for (const el of steps) {
    const key = el.dataset.step;
    if (key === step) {
      el.classList.add('is-active');
      el.classList.remove('is-done');
      activeFound = true;
    } else if (!activeFound) {
      el.classList.add('is-done');
      el.classList.remove('is-active');
    } else {
      el.classList.remove('is-active', 'is-done');
    }
  }
}

/** 更新思考阶段详情行 (LLM 实际分析结论/理由) */
export function updateThinkingDetail(detail) {
  const ph = document.querySelector('.ai-progress-card');
  if (!ph) return;
  const el = ph.querySelector('[data-thinking-detail]');
  if (!el) return;
  if (detail) {
    el.textContent = detail;
    el.style.display = '';
  } else {
    el.style.display = 'none';
  }
}

/**
 * 终结所有思考子步骤 (D4/D6): 流终结兜底 — 防止 data_route 等子步骤
 * 在 placeholder 移除前仍冻结 is-active。幂等, 无 placeholder 时直接返回。
 */
export function finishThinkingSteps() {
  const ph = document.querySelector('.ai-progress-card');
  if (!ph) return;
  ph.querySelectorAll('.thinking-step').forEach((el) => {
    el.classList.add('is-done');
    el.classList.remove('is-active');
  });
}

/** 渲染标准 AI 消息 (替代 final_reply 内部 HTML,保持风格统一) */
export function renderAssistantMessage({ text = '', name = '钱盾·圆桌', sub = '5 角色 · AutoGen', ts = null } = {}) {
  const urls = _extractUrls(text);
  const textHtml = _enhanceEtfList(md(text));
  const linksHtml = _renderLinkPreviews(urls);
  const time = ts || new Date();
  // data-msg-id 让 🔍挑刺 按钮可以定位自己对应的 assistant bubble 拿原文
  const msgId = `msg-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
  return `
    <div class="msg bot assistant-message" data-msg-id="${msgId}">
      ${_botAvatar()}
      <div class="bubble-wrap bot">
        <div class="msg-head">
          <span class="msg-name">钱盾</span>
          <span class="msg-time">${formatTime(time)}</span>
        </div>
        <div class="bubble assistant-bubble">${textHtml}</div>
        <div class="msg-actions">
          <button class="msg-action-btn" type="button"
                  data-action="reflection-audit"
                  data-msg-id="${msgId}"
                  title="对这段分析做挑刺审计 — 找出无数据支撑 / 过度推断 / 数据过期 / 矛盾论据">
            <span aria-hidden="true">🔍</span> 挑刺
          </button>
        </div>
        ${linksHtml}
        <div class="reflection-result" data-msg-id="${msgId}" hidden></div>
      </div>
    </div>`;
}

// ── 反思审计 (reflection audit) 集成 ─────────────────────────────────
// 模仿 Vibe-Research backend/reflection.py 的产品功能, 单次 LLM 调用,
// 不给投资建议, 只挑刺论证质量。

const _ISSUE_TYPE_LABEL = {
  unsupported: '无数据支撑',
  overreach: '过度推断',
  stale_data: '数据过期',
  contradiction: '自相矛盾',
};

function _renderReflectionCard(data) {
  const report = data.report || {};
  const findings = (report.findings || [])
    .map((f, i) => {
      const typeLabel = _ISSUE_TYPE_LABEL[f.issue_type] || f.issue_type || '未分类';
      const issueType = escapeHtml(f.issue_type || 'unsupported');
      return `<li class="reflection-finding reflection-finding-${issueType}">
        <span class="reflection-finding-num">${i + 1}</span>
        <div class="reflection-finding-body">
          <div class="reflection-finding-quote">"${escapeHtml(f.quote || '')}"</div>
          <div class="reflection-finding-issue">
            <span class="reflection-issue-type">${escapeHtml(typeLabel)}</span>
            ${escapeHtml(f.issue || '')}
          </div>
          ${f.needs_data ? `<div class="reflection-needs-data">需验证: ${escapeHtml(f.needs_data)}</div>` : ''}
        </div>
      </li>`;
    })
    .join('');
  const checklist = (report.verification_checklist || [])
    .map((item) => `<li>${escapeHtml(item)}</li>`)
    .join('');
  const confidencePct = Math.round((report.confidence || 0) * 100);
  const truncatedNote = data.truncated
    ? '<span class="reflection-truncated-note">(原文超长已截断)</span>'
    : '';
  const summaryHtml = report.summary
    ? `<div class="reflection-summary-text">${escapeHtml(report.summary)}</div>`
    : '';
  const findingsHtml = findings ? `<ol class="reflection-findings">${findings}</ol>` : '';
  const checklistHtml = checklist
    ? `<div class="reflection-checklist">
          <div class="reflection-label">验证清单</div>
          <ol>${checklist}</ol>
        </div>`
    : '';
  return `<div class="reflection-card">
      <div class="reflection-card-head">
        <span class="reflection-card-title"><span aria-hidden="true">🔍</span> 反思审计</span>
        <span class="reflection-card-meta">${escapeHtml(data.provider || '')} · ${escapeHtml(data.model || '')} · ${data.latency_ms}ms ${truncatedNote}</span>
        <button class="reflection-close" type="button" aria-label="关闭">×</button>
      </div>
      <div class="reflection-summary">
        <span class="reflection-label">最薄弱环节</span>
        ${escapeHtml(report.weakest_link || '')}
      </div>
      ${summaryHtml}
      ${findingsHtml}
      ${checklistHtml}
      <div class="reflection-foot">confidence: <strong>${confidencePct}%</strong><span class="reflection-disclaimer">不构成投资建议 — 仅质疑论证质量</span></div>
    </div>`;
}

async function _runReflectionAudit(btn) {
  const msgId = btn.dataset.msgId;
  const resultEl = document.querySelector(`.reflection-result[data-msg-id="${msgId}"]`);
  if (!resultEl) return;
  const bubble = btn.closest('.assistant-message')?.querySelector('.assistant-bubble');
  const text = (bubble?.innerText || bubble?.textContent || '').trim();
  if (text.length < 10) {
    resultEl.hidden = false;
    resultEl.innerHTML = `<div class="reflection-error">原文太短 (${text.length} 字), 无法审计</div>`;
    return;
  }
  btn.disabled = true;
  const originalLabel = btn.innerHTML;
  btn.innerHTML = '<span aria-hidden="true">⏳</span> 审计中…';
  resultEl.hidden = false;
  resultEl.innerHTML = '<div class="reflection-loading">反思审计中…</div>';
  try {
    const data = await apiFetch('/api/v1/reflection/audit', {
      method: 'POST',
      body: { text, use_cache: true },
    });
    resultEl.innerHTML = _renderReflectionCard(data);
  } catch (err) {
    const detail = err instanceof ApiError ? err.message : (err && err.message) || '未知错误';
    const status = err instanceof ApiError ? err.status : 0;
    resultEl.innerHTML = `<div class="reflection-error">反思审计失败${status ? ` (HTTP ${status})` : ''}: ${escapeHtml(detail)}</div>`;
  } finally {
    btn.disabled = false;
    btn.innerHTML = originalLabel;
  }
}

/** 全局事件代理 — 监听 chat 容器里的 🔍挑刺 按钮点击 + 关闭按钮 */
export function attachReflectionHandlers() {
  const container = document.getElementById('chatScroll');
  if (!container || container.dataset.reflectionWired === '1') return;
  container.dataset.reflectionWired = '1';
  container.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-action="reflection-audit"]');
    if (btn) { e.preventDefault(); _runReflectionAudit(btn); return; }
    const close = e.target.closest('.reflection-close');
    if (close) { const card = close.closest('.reflection-result'); if (card) card.hidden = true; }
  });
}

export function appendUserMessage(text) {
  const container = document.getElementById('chatScroll');
  if (!container) return;
  container.insertAdjacentHTML('beforeend', renderUserMessage(text));
  scrollToBottom();
}

export function appendAssistantPlaceholder(conversationId) {
  const container = document.getElementById('chatScroll');
  if (!container) return;
  container.insertAdjacentHTML('beforeend', renderAssistantPlaceholder(conversationId));
  scrollToBottom();
}

export function scrollToBottom() {
  const c = document.getElementById('chatScroll');
  if (c) c.scrollTop = c.scrollHeight;
}

export function isChatEmpty() {
  const c = document.getElementById('chatScroll');
  if (!c) return true;
  return c.children.length === 0 || c.querySelector('.welcome-block') !== null;
}

export function renderWelcome() {
  const prompts = [
    { icon: 'chart',  text: '当前有哪些热门板块值得关注？',   sub: '基于今日资金流向 + 板块动量' },
    { icon: 'bolt',   text: '新能源 ETF 现在还能上车吗？',     sub: '圆桌 5 Agent 同步分析' },
    { icon: 'clock',  text: '复盘一下上周三的圆桌结论',         sub: '历史会话 + 实际市场走势对照' },
    { icon: 'shield', text: '解释一下硬风控的 3 层规则',         sub: '仓位 / 集中度 / 波动率 阈值' },
  ];
  const iconSvg = (kind) => {
    if (kind === 'chart')  return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="4" y1="20" x2="20" y2="20"/><rect x="6" y="13" width="3" height="7"/><rect x="11" y="9" width="3" height="11"/><rect x="16" y="5" width="3" height="15"/></svg>';
    if (kind === 'bolt')   return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M13 2L3 14h9l-1 8 10-12h-9l1-8z"/></svg>';
    if (kind === 'clock')  return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>';
    return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></svg>';
  };
  const promptHtml = prompts.map((p) => `
    <button class="welcome-prompt" data-prompt="${p.text.replace(/"/g, '&quot;')}">
      <span class="welcome-prompt-icon">${iconSvg(p.icon)}</span>
      <span class="welcome-prompt-body">
        <span class="welcome-prompt-text">${p.text}</span>
        <span class="welcome-prompt-sub">${p.sub}</span>
      </span>
    </button>`).join('');

  return `
    <section class="welcome-block" data-welcome>
      <div class="welcome-hero">
        <div class="welcome-badge">v6.6 · 单租户 · 研究辅助</div>
        <h1 class="welcome-title">你好，我是 <span class="welcome-accent">钱盾</span></h1>
      </div>
      <div class="welcome-grid">${promptHtml}</div>
    </section>`;
}

export function injectWelcome() {
  const container = document.getElementById('chatScroll');
  if (!container || !isChatEmpty()) return;
  container.insertAdjacentHTML('beforeend', renderWelcome());
  container.querySelectorAll('.welcome-prompt').forEach((btn) => {
    btn.addEventListener('click', () => {
      const text = btn.dataset.prompt;
      if (!text) return;
      const ta = document.getElementById('composerTextarea');
      if (ta) {
        ta.value = text;
        ta.focus();
        ta.dispatchEvent(new Event('input'));
      }
    });
  });
}

export function removeWelcome() {
  const w = document.querySelector('.welcome-block');
  if (w) w.remove();
}

/**
 * Reset the chat window to a fresh state (new conversation):
 * clear all messages + show the welcome block again.
 */
export function resetChat() {
  const container = document.getElementById('chatScroll');
  if (container) {
    container.innerHTML = '';
    container.insertAdjacentHTML('beforeend', renderWelcome());
    container.querySelectorAll('.welcome-prompt').forEach((btn) => {
      btn.addEventListener('click', () => {
        const text = btn.dataset.prompt;
        if (!text) return;
        const ta = document.getElementById('composerTextarea');
        if (ta) {
          ta.value = text;
          ta.focus();
          ta.dispatchEvent(new Event('input'));
        }
      });
    });
  }
}

export function initComposer(onSend) {
  const textarea = document.getElementById('composerTextarea');
  const sendBtn = document.getElementById('composerSend');
  if (!textarea || !sendBtn) return;

  const submit = () => {
    const text = textarea.value.trim();
    if (!text) return;
    textarea.value = '';
    textarea.style.height = 'auto';
    onSend(text);
  };

  sendBtn.addEventListener('click', submit);
  textarea.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); submit(); }
  });
  textarea.addEventListener('input', () => {
    textarea.style.height = 'auto';
    textarea.style.height = Math.min(textarea.scrollHeight, 160) + 'px';
  });
}
