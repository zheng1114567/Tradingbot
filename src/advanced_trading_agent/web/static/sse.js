// src/advanced_trading_agent/web/static/sse.js
// SSE EventSource wrapper with auto-reconnect and event parsing.
// 2026-08-08: 识别后端 stream_end sentinel, 主动 close EventSource;
//             加 max attempts 上限, 防止真网络故障时无限重连.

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
 * @param {(status: string) => void} [onStatus]  'connecting' | 'open' | 'retrying' | 'closed' | 'failed'
 * @returns {{ close: () => void }}
 */
export function connectSSE(url, onEvent, onStatus) {
  let es = null;
  let attempt = 0;
  let closed = false;
  let buffer = '';

  // 上限: 1+2+4+8+16+32+30+30 = 123s 累计, 之后停止重连 → 'failed'
  // 覆盖正常流程 (server 完成后发 stream_end, 不应走到上限)
  const MAX_ATTEMPTS = 8;
  const MAX_DELAY_MS = 30000;

  const emit = (s) => { if (onStatus) { try { onStatus(s); } catch (_) { /* UI callback must not break the stream */ } } };

  const open = () => {
    if (closed) return;
    if (attempt >= MAX_ATTEMPTS) {
      // 真网络故障: 停掉重连循环, 让上层决定怎么处理
      closed = true;
      emit('failed');
      return;
    }
    emit('connecting');
    es = new EventSource(url);
    es.onopen = () => { attempt = 0; emit('open'); };
    es.onmessage = (e) => {
      buffer += e.data + '\n';
      const blocks = buffer.split(/\r?\n\r?\n/);
      buffer = blocks.pop() || '';
      for (const block of blocks) {
        const ev = parseSSEEvent(block);
        if (ev) {
          // 流正常结束 sentinel (server 发的最后一个事件) → 主动 close, 不重连
          if (ev.type === 'stream_end') {
            closed = true;
            es.close();
            emit('closed');
            return;
          }
          // Terminal error from server (e.g. session expired) — stop reconnecting.
          if (ev.type === 'error') {
            attempt = 0;
            onEvent(ev);
            closed = true;
            es.close();
            emit('closed');
            return;
          }
          attempt = 0;
          onEvent(ev);
        }
      }
    };
    es.onerror = () => {
      if (closed) return;
      es.close();
      emit('retrying');
      const delay = Math.min(1000 * Math.pow(2, attempt), MAX_DELAY_MS);
      attempt++;
      setTimeout(open, delay);
    };
  };

  open();
  return {
    close() { closed = true; if (es) es.close(); emit('closed'); },
  };
}
