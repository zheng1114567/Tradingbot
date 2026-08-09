// src/advanced_trading_agent/web/static/utils.js
// Pure JS helpers extracted from console.js. No side effects, no DOM access.
//
// v9.0 Markdown 渲染增强 (2026-08-12): 表格/引用/代码块/删除线支持,
// 跟 app-refined.css 的 --st-* token 对齐。

const ROLE_COLORS = {
  market: '#6B89A8',
  event: '#8B73A8',
  analysis: '#B89048',
  risk: '#9E5A52',
  moderator: '#6E9077',
  unknown: '#9c8e7c',
};

export function roleColor(role) {
  return ROLE_COLORS[role] || ROLE_COLORS.unknown;
}

// v9.0 状态色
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

/** 解析表格 — 返回 HTML 字符串; 无法解析返回 null */
function _renderTable(src) {
  const lines = src.split('\n').filter((l) => l.trim());
  if (lines.length < 2) return null;
  const sep = lines[1];
  // 2026-08-09: 容忍 LLM 变体分隔行 (| --- | --- | / --- | --- | / --- --- ---)
  if (!/^\|?[\s\-:|]+\|?$/.test(sep)) return null;
  const header = lines[0];
  const bodyLines = lines.slice(2);
  const parseRow = (line) => line
    .trim()
    .replace(/^\|/, '')
    .replace(/\|$/, '')
    .split('|')
    .map((c) => c.trim());
  const headHtml = parseRow(header).map((c) => `<th>${c}</th>`).join('');
  // 2026-08-09: body 行不再强制 startsWith('|') — 容忍省略前导 | 的表格行;
  // 至少 2 列才当数据行 (普通文本被误抓时只有 1 列, 自动过滤)。
  const bodyHtml = bodyLines
    .map((line) => parseRow(line))
    .filter((cells) => cells.length >= 2 && cells.some((c) => c))
    .map((cells) => `<tr>${cells.map((c) => `<td>${c}</td>`).join('')}</tr>`)
    .join('');
  if (!bodyHtml) return null;
  return `<table class="md-table"><thead><tr>${headHtml}</tr></thead><tbody>${bodyHtml}</tbody></table>`;
}

// 轻量 markdown 渲染 (v9.0): 标题/粗体/列表/代码块/表格/引用/删除线
export function md(src) {
  if (src == null) return '';
  const text = String(src).trim();
  if (!text) return '';

  // 1) 代码块先剥离保护
  const codeBlocks = [];
  let s = text.replace(/```([\s\S]*?)```/g, (_, c) => {
    codeBlocks.push(escapeHtml(c));
    return `\u0000CODE${codeBlocks.length - 1}\u0000`;
  });

  // 2) escape 全部 HTML
  s = escapeHtml(s);

  // 3) 行内代码
  s = s.replace(/`([^`\n]+)`/g, '<code>$1</code>');

  // 4) 标题
  s = s.replace(/^######\s+(.+)$/gm, '<h6>$1</h6>');
  s = s.replace(/^#####\s+(.+)$/gm, '<h5>$1</h5>');
  s = s.replace(/^####\s+(.+)$/gm, '<h4>$1</h4>');
  s = s.replace(/^###\s+(.+)$/gm, '<h3>$1</h3>');
  s = s.replace(/^##\s+(.+)$/gm, '<h2>$1</h2>');
  s = s.replace(/^#\s+(.+)$/gm, '<h1>$1</h1>');

  // 5) 删除线
  s = s.replace(/~~([^~\n]+)~~/g, '<del>$1</del>');

  // 6) 粗体 / 斜体
  s = s.replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>');
  s = s.replace(/(^|[\s(])\*([^*\n]+)\*/g, '$1<em>$2</em>');

  // 7) 表格 (2026-08-09 容错: 允许省略首尾 | 的 LLM 变体, 分隔行带空格)
  s = s.replace(
    /(^\|?[^\n]*\|[^\n]*$)\n(^\|?[\s\-:|]+\|?$)\n([\s\S]*?)(?=\n\n|$)/gm,
    (whole, header, sep, body) => {
      const html = _renderTable(`${header}\n${sep}\n${body}`);
      return html ? `\n${html}\n` : whole;
    }
  );

  // 8) 引用
  s = s.replace(
    /(?:^|\n)((?:&gt;\s*[^\n]*(?:\n|$))+)/g,
    (block) => {
      const inner = block
        .trim()
        .split('\n')
        .map((l) => l.replace(/^&gt;\s?/, '').trim())
        .join('<br>');
      return `\n<blockquote>${inner}</blockquote>\n`;
    }
  );

  // 9) 无序列表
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

  // 10) 有序列表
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

  // 11) 水平分隔线
  s = s.replace(/(^|\n)\s*[-]{3,}\s*(?=\n|$)/g, '$1<hr>');

  // 12) 段落与换行: \n\n → 段落边界; 行内 \n → <br>
  //     (块级元素如 h1-6/ul/ol/blockquote/table/hr 不包 <p>, 避免孤儿 </p>)
  s = s.replace(/\n{2,}/g, '\u0001');
  s = s.replace(/\n/g, '<br>');
  s = s.split('\u0001').map((seg) => {
    const t = seg.trim();
    if (!t) return '';
    if (/^(?:<h[1-6][ >]|<ul[ >]|<ol[ >]|<blockquote[ >]|<table|<pre|<hr|<div|\u0000CODE)/.test(t)) return seg;
    return `<p>${t}</p>`;
  }).join('');

  // 12.5) ETF 代码内联高亮 (513090.SH → chip; 在代码块还原前, 避免误伤 <pre>)
  s = s.replace(/\b(\d{6}\.(?:SZ|SH))\b/g, '<span class="etf-code-chip">$1</span>');
  // 13) 还原代码块
  s = s.replace(/\u0000CODE(\d+)\u0000/g, (_, i) => {
    const escaped = codeBlocks[Number(i)] || '';
    const nl = escaped.indexOf('\n');
    const lang = nl >= 0 ? escaped.slice(0, nl).trim() : '';
    const body = nl >= 0 ? escaped.slice(nl + 1) : '';
    if (body.trim() === '') return '';
    const langAttr = lang ? ` data-lang="${escapeHtml(lang)}"` : '';
    const langLabel = lang ? `<span class="code-lang">${escapeHtml(lang)}</span>` : '';
    return `<div class="code-block"${langAttr}>${langLabel}<pre><code>${body}</code></pre></div>`;
  });

  // 14) 空段落 artifact 清理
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
