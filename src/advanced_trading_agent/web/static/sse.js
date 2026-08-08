// src/advanced_trading_agent/web/static/sse.js
// SSE EventSource wrapper with auto-reconnect and event parsing.
// 2026-08-08: 识别后端 stream_end sentinel, 主动 close EventSource;
//             加 max attempts 上限, 防止真网络故障时无限重连.
// 2026-08-08 FIX: onmessage 直接 JSON.parse(e.data) — EventSource API
//             已解析 SSE 协议, e.data 是纯 JSON 字符串, 不含 data: 前缀。
//             旧代码用 buffer + parseSSEEvent(block) 重新解析, 但 parseSSEEvent
//             期望 raw SSE 块 (含 data: 前缀), 导致所有事件被丢弃 → UI 永远卡住。

/**
 * Parse a raw SSE event block (terminated by blank line) into a JSON object.
 * Returns null for comment-only / heartbeat blocks.
 *
 * NOTE: This function is used by roundtable-flow.js streamAudit() which reads
 * raw SSE from a fetch() ReadableStream (NOT EventSource). For EventSource,
 * use the direct JSON.parse path in onmessage below.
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
 * @param {(status: string) => void} [onStatus]  'connecting' | 'open' | 'retrying' | 'closed' | 'ended' | 'failed'
 * @returns {{ close: () => void }}
 */
export function connectSSE(url, onEvent, onStatus) {
  let es = null;
  let attempt = 0;
  let closed = false;

  // 上限: 1+2+4+8+16+32+30+30 = 123s 累计, 之后停止重连 → 'failed'
  // 覆盖正常流程 (server 完成后发 stream_end, 不应走到上限)
  const MAX_ATTEMPTS = 8;
  const MAX_DELAY_MS = 30000;

  const emit = (s) => { if (onStatus) { try { onStatus(s); } catch (_) { /* UI callback must not break the stream */ } } };

  /**
   * Dispatch a parsed event to onEvent, handling stream_end / error sentinels.
   * Returns true if the stream should close (terminal event), false otherwise.
   */
  function dispatchEvent(ev) {
    // 流正常结束 sentinel (server 发的最后一个事件) → 主动 close, 不重连。
    // 2026-08-11: 状态用 'ended' 而非 'closed' — 'closed' 还由手动 close() 触发
    // (sendMessage/newConversation 关旧连接), 不能拿它当“流终结”信号, 否则会
    // 误删刚插入的新 placeholder。'ended' 是无歧义的流自然结束信号。
    if (ev.type === 'stream_end') {
      closed = true;
      es.close();
      emit('ended');
      return true;
    }
    // Terminal error from server (e.g. session expired) — stop reconnecting.
    if (ev.type === 'error') {
      attempt = 0;
      onEvent(ev);
      closed = true;
      es.close();
      emit('closed');
      return true;
    }
    attempt = 0;
    onEvent(ev);
    return false;
  }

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
    // EventSource API already parses the SSE protocol: each call to onmessage
    // delivers ONE event's data payload (string, without the "data:" prefix).
    // We just JSON.parse it directly — no need to re-buffer or re-parse.
    es.onmessage = (e) => {
      if (closed) return;
      if (!e.data) return;
      try {
        const ev = JSON.parse(e.data);
        dispatchEvent(ev);
      } catch (err) {
        // Non-JSON data (e.g. heartbeat) — ignore silently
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
