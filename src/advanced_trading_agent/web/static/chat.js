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

export function renderAssistantPlaceholder(conversationId) {
  return `
    <div class="msg bot" data-conversation-id="${conversationId}">
      <div class="avatar bot">AI</div>
      <div class="bubble placeholder">
        <span class="thinking-dots"><span></span><span></span><span></span></span>
        正在思考…
      </div>
    </div>`;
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
