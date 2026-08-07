// src/advanced_trading_agent/web/static/shortcuts.js
// Global keyboard shortcuts: `/` focus composer · `n` new conversation ·
// `r` retry last message · `Esc` close drawer / mobile nav.
//
// Dependency-injectable for tests: no window/document access at module scope.

/**
 * True when the keydown target is a typing surface (input / textarea / select /
 * contenteditable) — shortcuts must not steal keys while the user types.
 */
export function isTypingTarget(el) {
  if (!el) return false;
  const tag = el.tagName;
  return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || el.isContentEditable === true;
}

/** True when the event should be ignored (modifier held, or typing in a field). */
export function shouldIgnore(e) {
  if (e.ctrlKey || e.metaKey || e.altKey) return true;
  return isTypingTarget(e.target);
}

/**
 * Route one keydown event to the matching handler. Handlers are all optional:
 * { onFocus, onNew, onRetry, onEsc }.
 * @returns {boolean} true if a shortcut consumed the event
 */
export function handleKeydown(e, handlers = {}) {
  if (shouldIgnore(e)) return false;
  switch (e.key) {
    case '/':
      e.preventDefault();
      if (handlers.onFocus) handlers.onFocus();
      return true;
    case 'n':
      if (handlers.onNew) handlers.onNew();
      return true;
    case 'r':
      if (handlers.onRetry) handlers.onRetry();
      return true;
    case 'Escape':
    case 'Esc':
      if (handlers.onEsc) handlers.onEsc();
      return true;
    default:
      return false;
  }
}

/** Wire global keydown handling onto a window-like object. */
export function initShortcuts(win, handlers) {
  if (!win || typeof win.addEventListener !== 'function') return;
  win.addEventListener('keydown', (e) => { handleKeydown(e, handlers); });
}
