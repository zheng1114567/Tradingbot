// src/advanced_trading_agent/web/static/scan-progress.js
// Scan progress SSE — subscribes to GET /api/v1/scan/stream and renders
// real-time 4-channel MarketScanner progress inside the data popover.
// 2026-08-08: 暴露全局 scan state + listener,让顶部 data-pill 与 popover
// 共享同一份实时进度 (关掉 popover 也能看到 spinner + count)。

import { connectSSE } from './sse.js';
import { escapeHtml } from './utils.js';

const SCAN_STREAM_ENDPOINT = '/api/v1/scan/stream';

/** Channel labels — aligned with scanner.scan_streaming() phase names. */
const CHANNEL_LABELS = {
  scan: '市场扫描',
  collect_shared: '共享数据',
  ticker: '逐票采集',
};

// ── 全局 scan state ────────────────────────────────────────────────────
// 让顶部 data-pill 和 popover 都能订阅同一份进度。
// 单连接 (last-wins): 不管谁 start,旧连接自动 stop; 防止多 tab 多连接。
let _activeController = null;   // { stop, start, ... } 当前活跃的 scan ctrl
let _latestChannels = {};       // { phase: { status, count, label } }
let _latestStatus = 'idle';     // idle | running | done | error
let _latestMessage = '';
let _latestStartTs = 0;
let _listeners = new Set();     // onChange 回调
let _suppressListeners = false; // 调试/单测用

function _emit() {
  if (_suppressListeners) return;
  const snapshot = {
    status: _latestStatus,
    channels: { ..._latestChannels },
    message: _latestMessage,
    elapsed_s: _latestStartTs ? Math.floor((Date.now() - _latestStartTs) / 1000) : 0,
    channelList: Object.values(_latestChannels),
    activeCount: Object.values(_latestChannels).filter((c) => c.status === 'running').length,
    doneCount: Object.values(_latestChannels).filter((c) => c.status === 'done').length,
    totalCount: Object.values(_latestChannels).filter((c) => c.status !== 'pending').length,
    tickerCount: _latestChannels.ticker?.count || 0,
  };
  for (const fn of _listeners) {
    try { fn(snapshot); } catch (e) { console.warn('scan listener error', e); }
  }
}

export function onScanStateChange(fn) {
  _listeners.add(fn);
  // 立即推一次当前状态
  _emit();
  return () => _listeners.delete(fn);
}

export function getScanState() {
  return {
    status: _latestStatus,
    channels: { ..._latestChannels },
    message: _latestMessage,
    elapsed_s: _latestStartTs ? Math.floor((Date.now() - _latestStartTs) / 1000) : 0,
    activeCount: Object.values(_latestChannels).filter((c) => c.status === 'running').length,
    doneCount: Object.values(_latestChannels).filter((c) => c.status === 'done').length,
    totalCount: Object.values(_latestChannels).filter((c) => c.status !== 'pending').length,
    tickerCount: _latestChannels.ticker?.count || 0,
  };
}

/**
 * Render a single scan channel progress row.
 * @param {{ channel: string, status: string, count?: number, label?: string }} ch
 */
function renderChannelRow(ch) {
  const label = ch.label || CHANNEL_LABELS[ch.channel] || ch.channel || '未知通道';
  const statusClass = ch.status || 'pending';
  const countText = ch.count != null ? `<span class="scan-count">${ch.count}</span>` : '';
  const spinner = statusClass === 'running'
    ? '<span class="scan-spinner"></span>'
    : statusClass === 'done'
      ? '<span class="scan-check">✓</span>'
      : statusClass === 'error'
        ? '<span class="scan-error">✕</span>'
        : '<span class="scan-pending">·</span>';
  return `
    <div class="scan-channel ${statusClass}" data-channel="${escapeHtml(ch.channel || '')}">
      ${spinner}
      <span class="scan-label">${escapeHtml(label)}</span>
      ${countText}
    </div>`;
}

/**
 * Render the full scan progress panel.
 * @param {{ channels: object[], status: string, elapsed_s?: number, message?: string }} state
 */
export function renderScanProgress(state) {
  const channels = state.channels || [];
  const status = state.status || 'idle';
  const elapsed = state.elapsed_s != null ? `${state.elapsed_s}s` : '';
  const statusLabel = status === 'running' ? '扫描中…'
    : status === 'done' ? '扫描完成'
    : status === 'error' ? '扫描出错'
    : '等待开始';
  const statusClass = `scan-status-${status}`;

  return `
    <div class="scan-progress" data-scan-panel>
      <div class="scan-head">
        <span class="scan-title">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><path d="M12 2a15.3 15.3 0 0 1 4 10.5 15.3 15.3 0 0 1-4 10.5 15.3 15.3 0 0 1-4-10.5 15.3 15.3 0 0 1 4-10.5z"/></svg>
          市场扫描
        </span>
        <span class="scan-status-badge ${statusClass}">${statusLabel}</span>
        ${elapsed ? `<span class="scan-elapsed">${elapsed}</span>` : ''}
      </div>
      <div class="scan-channels">
        ${channels.map(renderChannelRow).join('')}
      </div>
      ${state.message ? `<div class="scan-message">${escapeHtml(state.message)}</div>` : ''}
    </div>`;
}

/**
 * Initialize scan progress SSE. Returns a controller.
 * @param {string} [containerId] - DOM id to render into (default: scanProgressContainer)
 * @returns {{ start: (tradeDate?: string) => void, stop: () => void }}
 */
export function initScanProgress(containerId = 'scanProgressContainer') {
  let sseHandle = null;
  const channels = {};
  let startTime = 0;
  let elapsedTimer = null;

  function getContainer() {
    return document.getElementById(containerId);
  }

  function rerender(status, message) {
    const el = getContainer();
    if (!el) return;
    const channelList = Object.values(channels);
    el.innerHTML = renderScanProgress({
      channels: channelList,
      status,
      elapsed_s: startTime ? Math.floor((Date.now() - startTime) / 1000) : 0,
      message,
    });
  }

  // 同步到全局 state 并通知 topbar 订阅者
  function _syncGlobal() {
    _latestChannels = { ...channels };
    _latestStatus = localStatus;
    _latestMessage = localMessage;
    _latestStartTs = startTime;
    _emit();
  }

  let localStatus = 'idle';
  let localMessage = '';

  function start(tradeDate) {
    // 单连接: 新 start 之前停掉旧 controller (last-wins)
    if (_activeController && _activeController !== ctrlApi) {
      _activeController.stop();
    }
    stop(); // cleanup local
    startTime = Date.now();
    localStatus = 'running';
    localMessage = '';
    // Reset channels
    for (const key of Object.keys(channels)) delete channels[key];

    const params = new URLSearchParams();
    if (tradeDate) params.set('trade_date', tradeDate);
    const url = `${SCAN_STREAM_ENDPOINT}${params.toString() ? '?' + params.toString() : ''}`;

    rerender('running');
    _syncGlobal();
    // Elapsed timer
    elapsedTimer = setInterval(() => {
      rerender('running');
      _syncGlobal();
    }, 3000);

    sseHandle = connectSSE(url, (ev) => {
      const eventType = ev.event || ev.type || '';

      if (eventType === 'start' || eventType === 'scan_start') {
        rerender('running');
        _syncGlobal();
      } else if (eventType === 'phase_start') {
        const ph = ev.phase || ev.channel || '';
        if (ph) {
          channels[ph] = {
            channel: ph,
            status: 'running',
            count: ev.count ?? channels[ph]?.count,
            label: ev.label || CHANNEL_LABELS[ph] || ph,
          };
          rerender('running');
          _syncGlobal();
        }
      } else if (eventType === 'phase_end' || eventType === 'phase_complete') {
        const ph = ev.phase || ev.channel || '';
        if (ph && channels[ph]) {
          channels[ph].status = 'done';
          channels[ph].count = ev.count ?? channels[ph].count;
        } else if (ph) {
          channels[ph] = { channel: ph, status: 'done', count: ev.count, label: ev.label || CHANNEL_LABELS[ph] || ph };
        }
        rerender('running');
        _syncGlobal();
      } else if (eventType === 'ticker_start' || eventType === 'ticker_end') {
        // 逐票采集计数 (phase=collect_shared 内部逐 ticker)
        const key = 'ticker';
        const prev = channels[key]?.count || 0;
        channels[key] = {
          channel: key,
          status: 'running',
          count: eventType === 'ticker_start' ? prev + 1 : prev,
          label: '逐票采集',
        };
        rerender('running');
        _syncGlobal();
      } else if (eventType === 'phase_error' || eventType === 'channel_error') {
        const ph = ev.phase || ev.channel || '';
        if (ph && channels[ph]) channels[ph].status = 'error';
        localMessage = ev.message || '';
        rerender('running', localMessage);
        _syncGlobal();
      } else if (eventType === 'end' || eventType === 'scan_complete' || eventType === 'scan_end') {
        // Mark all pending as done
        for (const ch of Object.values(channels)) {
          if (ch.status === 'running') ch.status = 'done';
        }
        localStatus = 'done';
        rerender('done');
        _syncGlobal();
        stopTimer();
        // 6s 后回 idle,方便下次启动明显
        setTimeout(() => {
          if (localStatus === 'done') {
            localStatus = 'idle';
            _syncGlobal();
          }
        }, 6000);
      } else if (eventType === 'error') {
        localStatus = 'error';
        localMessage = ev.message || '扫描出错';
        rerender('error', localMessage);
        _syncGlobal();
        stopTimer();
      } else if (eventType === 'stream_close') {
        stopTimer();
        if (sseHandle) { sseHandle.close(); sseHandle = null; }
      }
    });
  }

  function stopTimer() {
    if (elapsedTimer) { clearInterval(elapsedTimer); elapsedTimer = null; }
  }

  function stop() {
    stopTimer();
    if (sseHandle) { sseHandle.close(); sseHandle = null; }
    startTime = 0;
    localStatus = 'idle';
    localMessage = '';
  }

  const ctrlApi = { start, stop };
  _activeController = ctrlApi;
  return ctrlApi;
}
