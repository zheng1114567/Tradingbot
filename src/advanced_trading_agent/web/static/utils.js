// src/advanced_trading_agent/web/static/utils.js
// Pure JS helpers extracted from console.js. No side effects, no DOM access.
//
// v8.0 配色 (2026-08-09): 跟 app-refined.css 的 --st-* token 对齐,
// 跟 07-real-2rounds.html 的暖米色调一致 (替换原冷绿/纯灰)。

const ROLE_COLORS = {
  market: '#6B89A8',   // 钢蓝 (v8.0 — 跟预览 seat-market 一致)
  event: '#8B73A8',    // 淡紫
  analysis: '#B89048', // 琥珀金
  risk: '#9E5A52',     // 暖红棕
  moderator: '#6E9077',// 草绿
  unknown: '#9c8e7c',
};

export function roleColor(role) {
  return ROLE_COLORS[role] || ROLE_COLORS.unknown;
}

// v8.0 状态色: 跟 .st-rec-fg / .st-watch-fg / .st-rej-fg / .st-neu-fg 一致
const STANCE_STYLES = {
  RECOMMEND: { bg: '#E5EFE5', color: '#4A7C59', border: 'rgba(74,124,89,0.35)', mark: '▲' },
  WATCH:     { bg: '#F5E8D5', color: '#A37034', border: 'rgba(163,112,52,0.35)',  mark: '●' },
  REJECT:    { bg: '#F0DDD9', color: '#9E4F4A', border: 'rgba(158,79,74,0.35)',  mark: '▼' },
  NEUTRAL:   { bg: '#ECE7DE', color: '#7B7670', border: 'rgba(123,118,112,0.25)', mark: '—' },
  DOWNGRADE: { bg: '#F0DDD9', color: '#9E4F4A', border: 'rgba(158,79,74,0.35)',  mark: '↓' },
  VETO:      { bg: '#F0DDD9', color: '#9E4F4A', border: 'rgba(158,79,74,0.35)',  mark: '✕' },
  EXCLUDE:   { bg: '#E5E1D8', color: '#6B6660', border: 'rgba(107,102,96,0.25)',  mark: '⊘' },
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

/** 聊天消息时间戳 (HH:MM / HH:MM:SS) — 2026-08-08: Flowbite chat bubble 头部用;
 *  opts.seconds 为真时含秒 (role-card 证据时间戳, 见 D8)。 */
export function formatTime(date, opts) {
  const d = date instanceof Date ? date : new Date(date || Date.now());
  if (isNaN(d.getTime())) return '';
  const h = String(d.getHours()).padStart(2, '0');
  const m = String(d.getMinutes()).padStart(2, '0');
  if (opts && opts.seconds) {
    const s = String(d.getSeconds()).padStart(2, '0');
    return `${h}:${m}:${s}`;
  }
  return `${h}:${m}`;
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

// 轻量 markdown 渲染 (v6.9): agent 输出是 markdown (标题/粗体/列表/代码块),
// 不能裸插 innerHTML。先 HTML-escape 再应用 markdown 规则 → 防 XSS 且离线可用。
export function md(src) {
  if (src == null) return '';
  // 2026-08-11 (D7): 先 trim — LLM 输出尾部/头部空行是空段落 artifact 的主要来源
  const text = String(src).trim();
  if (!text) return '';

  // 1) 代码块先剥离保护 (内容不再走行级规则)
  const codeBlocks = [];
  let s = text.replace(/```([\s\S]*?)```/g, (_, c) => {
    codeBlocks.push(escapeHtml(c));
    return `\u0000CODE${codeBlocks.length - 1}\u0000`;
  });

  // 2) escape 全部 HTML
  s = escapeHtml(s);

  // 3) 行内代码
  s = s.replace(/`([^`\n]+)`/g, '<code>$1</code>');

  // 4) 标题 (escape 后 # 不变)
  s = s.replace(/^######\s+(.+)$/gm, '<h6>$1</h6>');
  s = s.replace(/^#####\s+(.+)$/gm, '<h5>$1</h5>');
  s = s.replace(/^####\s+(.+)$/gm, '<h4>$1</h4>');
  s = s.replace(/^###\s+(.+)$/gm, '<h3>$1</h3>');
  s = s.replace(/^##\s+(.+)$/gm, '<h2>$1</h2>');
  s = s.replace(/^#\s+(.+)$/gm, '<h1>$1</h1>');

  // 5) 引用 (escape 后 > 变 &gt;)
  s = s.replace(/^&gt;\s*(.+)$/gm, '<blockquote>$1</blockquote>');

  // 6) 粗体 / 斜体
  s = s.replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>');
  s = s.replace(/(^|[\s(])\*([^*\n]+)\*/g, '$1<em>$2</em>');

  // 7) 无序列表: 连续 -/* 行包 <ul>
  s = s.replace(
    /(?:^|\n)((?:[ \t]*[-*+][ \t]+[^\n]*(?:\n|$))+)/g,
    (m, block) => {
      const items = block
        .trim()
        .split('\n')
        .map(l => l.replace(/^\s*[-*+]\s+/, '').trim())
        .filter(Boolean)
        .map(i => `<li>${i}</li>`)
        .join('');
      return items ? `\n<ul>${items}</ul>\n` : m;
    }
  );
  // 8) 有序列表: 连续 1. 2. 行包 <ol>
  s = s.replace(
    /(?:^|\n)((?:[ \t]*\d+[.)][ \t]+[^\n]*(?:\n|$))+)/g,
    (m, block) => {
      const items = block
        .trim()
        .split('\n')
        .map(l => l.replace(/^\s*\d+[.)]\s+/, '').trim())
        .filter(Boolean)
        .map(i => `<li>${i}</li>`)
        .join('');
      return items ? `\n<ol>${items}</ol>\n` : m;
    }
  );

  // 9) 段落与换行
  s = s.replace(/\n{2,}/g, '</p><p>');
  s = s.replace(/\n/g, '<br>');

  // 10) 还原代码块 — 空代码块 (仅语言标记 / 无内容) 直接丢弃, 不产生 <pre>
  s = s.replace(/\u0000CODE(\d+)\u0000/g, (_, i) => {
    const escaped = codeBlocks[Number(i)] || '';
    // 首行视为语言标记; 无换行 → 整个都是标记, 无 body
    const nl = escaped.indexOf('\n');
    const body = nl >= 0 ? escaped.slice(nl + 1) : '';
    if (body.trim() === '') return '';
    return `<pre><code>${escaped}</code></pre>`;
  });

  // (b) 2026-08-11 (D7): 空段落 artifact 清理 — 尾部 </p><p> / <br> 尾巴
  // 与头部 <br> (md 输出无外层 <p>, 空段落形态是 </p><p>)。trim 已处理大部分,
  // 这里兜底列表/代码块还原后产生的尾部 <br>。
  s = s.replace(/^(?:<br>)+/, '');
  s = s.replace(/(?:<\/p><p>|<br>)+$/, '');

  return s;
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
