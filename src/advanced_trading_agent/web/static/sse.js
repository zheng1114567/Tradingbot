// src/advanced_trading_agent/web/static/sse.js
// SSE EventSource wrapper with auto-reconnect and event parsing.

/**
 * Parse a raw SSE event block (terminated by blank line) into a JSON object.
 * Returns null for comment-only / heartbeat blocks.
 */
export function parseSSEEvent(raw) {
  if (!raw || raw.trim() === '') return null;
  const lines = raw.split(/\r?\n/);
  const dataLines = [];
  for (const line of lines) {
    if (line.startsWith(':')) continue;            // SSE comment
    if (line.startsWith('data:')) dataLines.push(line.slice(5).trim());
    else if (line.startsWith('event:')) continue;  // we use named events
    else if (line.startsWith('id:')) continue;
  }
  if (dataLines.length === 0) return null;
  // Concatenate multiline data WITHOUT newlines (we expect single JSON object)
  const joined = dataLines.join('');
  try { return JSON.parse(joined); } catch (e) { return null; }
}

/**
 * Connect to an SSE endpoint with exponential-backoff reconnect.
 * @param {string} url
 * @param {(event: object) => void} onEvent
 * @param {(status: string) => void} [onStatus]  'connecting' | 'open' | 'retrying' | 'closed'
 * @returns {{ close: () => void }}
 */
export function connectSSE(url, onEvent, onStatus) {
  let es = null;
  let attempt = 0;
  let closed = false;
  let buffer = '';

  const emit = (s) => { if (onStatus) { try { onStatus(s); } catch (_) { /* UI callback must not break the stream */ } } };

  const open = () => {
    if (closed) return;
    emit('connecting');
    es = new EventSource(url);
    es.onopen = () => { attempt = 0; emit('open'); };
    es.onmessage = (e) => {
      buffer += e.data + '\n';
      const blocks = buffer.split(/\r?\n\r?\n/);
      buffer = blocks.pop() || '';
      for (const block of blocks) {
        const ev = parseSSEEvent(block);
        if (ev) { attempt = 0; onEvent(ev); }
      }
    };
    es.onerror = () => {
      if (closed) return;
      es.close();
      emit('retrying');
      const delay = Math.min(1000 * Math.pow(2, attempt), 30000);
      attempt++;
      setTimeout(open, delay);
    };
  };

  open();
  return {
    close() { closed = true; if (es) es.close(); emit('closed'); },
  };
}
