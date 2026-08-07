// src/advanced_trading_agent/web/static/scan-progress.js
// Scan progress SSE — subscribes to GET /api/v1/scan/stream and renders
// real-time 4-channel MarketScanner progress inside the data popover.

import { connectSSE } from './sse.js';
import { escapeHtml } from './utils.js';

const SCAN_STREAM_ENDPOINT = '/api/v1/scan/stream';

/** Channel labels — aligned with scanner.scan_streaming() phase names. */
const CHANNEL_LABELS = {
  scan: '市场扫描',
  collect_shared: '共享数据',
  ticker: '逐票采集',
};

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

  function start(tradeDate) {
    stop(); // cleanup any prior connection
    startTime = Date.now();
    // Reset channels
    for (const key of Object.keys(channels)) delete channels[key];

    const params = new URLSearchParams();
    if (tradeDate) params.set('trade_date', tradeDate);
    const url = `${SCAN_STREAM_ENDPOINT}${params.toString() ? '?' + params.toString() : ''}`;

    rerender('running');
    // Elapsed timer
    elapsedTimer = setInterval(() => rerender('running'), 3000);

    sseHandle = connectSSE(url, (ev) => {
      const eventType = ev.event || ev.type || '';

      if (eventType === 'start' || eventType === 'scan_start') {
        rerender('running');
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
      } else if (eventType === 'phase_error' || eventType === 'channel_error') {
        const ph = ev.phase || ev.channel || '';
        if (ph && channels[ph]) channels[ph].status = 'error';
        rerender('running', ev.message);
      } else if (eventType === 'end' || eventType === 'scan_complete' || eventType === 'scan_end') {
        // Mark all pending as done
        for (const ch of Object.values(channels)) {
          if (ch.status === 'running') ch.status = 'done';
        }
        rerender('done');
        stopTimer();
      } else if (eventType === 'error') {
        rerender('error', ev.message || '扫描出错');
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
  }

  return { start, stop };
}
