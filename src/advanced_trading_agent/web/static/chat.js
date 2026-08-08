// src/advanced_trading_agent/web/static/chat.js
// Chat container — user/assistant message rendering + composer.

export function renderUserMessage(text) {
  const safe = String(text || '').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  return `
    <div class="msg user">
      <div class="avatar user">U</div>
      <div class="bubble">${safe}</div>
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
      <div class="avatar bot">AI</div>
      <div class="bubble placeholder ai-progress-card" data-stage="thinking">
        <div class="ai-progress-head">
          <span class="ai-progress-icon">💭</span>
          <span class="ai-progress-label">正在分析问题…</span>
          <span class="ai-progress-spinner"></span>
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
  const stageEls = ph.querySelectorAll('.stage');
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
        <p class="welcome-tagline">A 股板块 ETF 多智能体分析助手 · 圆桌 5 角色 · 三层硬风控</p>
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
