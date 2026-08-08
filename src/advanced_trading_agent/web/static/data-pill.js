// src/advanced_trading_agent/web/static/data-pill.js
// 顶部 data-pill 实时进度指示器 (2026-08-08):
// - 默认: 灰点 + 交易日
// - 扫描中: 蓝点旋转 + 数字 (active/done/total + ticker count + elapsed)
// - 完成: 绿点 ✓ 持续 6s
// - 错误: 红点 ✕ + 错误数
// - 点击 pill → 切换到 data tab (用户可不开 popover 直接看)

import { onScanStateChange } from './scan-progress.js';
import { openDrawerAndSelectTab } from './drawer.js';

const HIDE_DONE_AFTER_MS = 6000;

function _setText(pill, text) {
  const label = pill.querySelector('.data-pill-label');
  if (label) label.textContent = text;
}

function _setStatus(pill, status) {
  pill.dataset.status = status; // idle | running | done | error
  const dot = pill.querySelector('.dot');
  if (dot) dot.dataset.status = status;
}

function _formatProgress(s) {
  // s.activeCount / s.doneCount / s.totalCount / s.tickerCount / s.elapsed_s
  if (s.status === 'idle') return null;
  if (s.status === 'error') {
    return s.message ? `采集出错: ${s.message.slice(0, 18)}` : '采集出错';
  }
  // running / done
  const parts = [];
  if (s.activeCount > 0) parts.push(`${s.activeCount} 进行`);
  if (s.doneCount > 0) parts.push(`${s.doneCount}/${s.totalCount} 完成`);
  if (s.tickerCount > 0) parts.push(`${s.tickerCount} 票`);
  if (s.elapsed_s > 0) parts.push(`${s.elapsed_s}s`);
  return parts.length ? parts.join(' · ') : '扫描中…';
}

function _pillHasSpinner(pill) {
  return !!pill.querySelector('.data-pill-spinner');
}

function _showSpinner(pill, on) {
  let sp = pill.querySelector('.data-pill-spinner');
  if (on && !sp) {
    sp = document.createElement('span');
    sp.className = 'data-pill-spinner';
    sp.setAttribute('aria-hidden', 'true');
    pill.querySelector('.dot')?.after(sp);
  } else if (!on && sp) {
    sp.remove();
  }
}

let _hideTimer = null;

export function initDataPill() {
  const pill = document.getElementById('dataPill');
  if (!pill) return;

  // 初始 idle (灰点)
  _setStatus(pill, 'idle');

  // 默认 label 用 dataDate (兼容旧行为)
  const fallbackDate = document.getElementById('dataDate')?.textContent || '';
  if (fallbackDate && fallbackDate !== '—') {
    _setText(pill, `📅 ${fallbackDate}`);
  }

  // 点击 → 打开控制台 data tab (用户可不开 popover)
  pill.addEventListener('click', (e) => {
    e.preventDefault();
    openDrawerAndSelectTab('data');
  });
  pill.style.cursor = 'pointer';
  pill.setAttribute('role', 'button');
  pill.setAttribute('aria-label', '数据采集状态 — 当前交易日 · 点击查看详情');
  pill.setAttribute(
    'title',
    '当前 A 股交易日 · 周末/凌晨自动回退到上一交易日 · 点击查看采集详情',
  );
  pill.tabIndex = 0;

  // 键盘可达
  pill.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      openDrawerAndSelectTab('data');
    }
  });

  onScanStateChange((s) => {
    if (_hideTimer) { clearTimeout(_hideTimer); _hideTimer = null; }

    if (s.status === 'idle') {
      // 静默回到 idle (除非还在 done 的 6s 倒计时)
      if (pill.dataset.status === 'done') {
        // 等 6s 计时器自己收
        return;
      }
      _setStatus(pill, 'idle');
      _showSpinner(pill, false);
      const fallback = document.getElementById('dataDate')?.textContent || '—';
      _setText(pill, fallback && fallback !== '—' ? `📅 ${fallback}` : fallback);
      return;
    }

    if (s.status === 'running') {
      _setStatus(pill, 'running');
      _showSpinner(pill, true);
      _setText(pill, _formatProgress(s) || '扫描中…');
      return;
    }

    if (s.status === 'done') {
      _setStatus(pill, 'done');
      _showSpinner(pill, false);
      const t = s.tickerCount > 0 ? ` ✓ 完成 ${s.tickerCount} 票` : ' ✓ 完成';
      _setText(pill, _formatProgress(s) + t);
      // 6s 后回 idle
      _hideTimer = setTimeout(() => {
        if (pill.dataset.status === 'done') {
          _setStatus(pill, 'idle');
          const fallback = document.getElementById('dataDate')?.textContent || '—';
          _setText(pill, fallback && fallback !== '—' ? `📅 ${fallback}` : fallback);
        }
      }, HIDE_DONE_AFTER_MS);
      return;
    }

    if (s.status === 'error') {
      _setStatus(pill, 'error');
      _showSpinner(pill, false);
      _setText(pill, _formatProgress(s));
      return;
    }
  });
}
