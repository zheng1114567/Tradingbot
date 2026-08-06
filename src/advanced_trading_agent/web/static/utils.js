// src/advanced_trading_agent/web/static/utils.js
// Pure JS helpers extracted from console.js. No side effects, no DOM access.

const ROLE_COLORS = {
  market: '#5a7a8a',   // blue
  event: '#7a5a7a',    // violet
  analysis: '#4f7558', // green
  risk: '#a85046',     // red
  moderator: '#b48142', // amber
  unknown: '#9c8e7c',
};

export function roleColor(role) {
  return ROLE_COLORS[role] || ROLE_COLORS.unknown;
}

const STANCE_STYLES = {
  RECOMMEND: { bg: 'rgba(79,117,88,0.12)', color: '#4f7558', border: 'rgba(79,117,88,0.35)', mark: '▲' },
  WATCH:     { bg: 'rgba(180,129,66,0.12)', color: '#b48142', border: 'rgba(180,129,66,0.35)', mark: '●' },
  REJECT:    { bg: 'rgba(168,80,70,0.12)', color: '#a85046', border: 'rgba(168,80,70,0.35)', mark: '▼' },
  NEUTRAL:   { bg: 'rgba(108,117,125,0.10)', color: '#6b5d4d', border: 'rgba(108,117,125,0.25)', mark: '—' },
  DOWNGRADE: { bg: 'rgba(168,80,70,0.12)', color: '#a85046', border: 'rgba(168,80,70,0.35)', mark: '↓' },
  VETO:      { bg: 'rgba(168,80,70,0.12)', color: '#a85046', border: 'rgba(168,80,70,0.35)', mark: '✕' },
};

export function formatStanceChip(stance) {
  const s = STANCE_STYLES[stance] || STANCE_STYLES.NEUTRAL;
  const key = (stance || 'NEUTRAL').toLowerCase();
  return `<span class="stance ${key}" style="background:${s.bg};color:${s.color};border:1px solid ${s.border}">${s.mark} ${stance || 'neutral'}</span>`;
}

export function formatElapsed(seconds) {
  seconds = Math.max(0, Math.floor(seconds || 0));
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = seconds % 60;
  if (h > 0) return `${h}:${String(m).padStart(2,'0')}:${String(s).padStart(2,'0')}`;
  if (m > 0) return `${m}:${String(s).padStart(2,'0')}`;
  return `${s}s`;
}

export function escapeHtml(s) {
  if (s == null) return '';
  return String(s)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

export function fmtNum(n, digits = 3) {
  if (n == null || isNaN(n)) return '—';
  return Number(n).toFixed(digits);
}

export function debounce(fn, ms = 200) {
  let t;
  return (...args) => {
    clearTimeout(t);
    t = setTimeout(() => fn(...args), ms);
  };
}

export function throttle(fn, ms = 100) {
  let last = 0;
  return (...args) => {
    const now = Date.now();
    if (now - last >= ms) { last = now; fn(...args); }
  };
}
