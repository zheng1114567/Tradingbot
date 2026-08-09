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

/** 判断一行是否是表格分隔行 (含 - 与可选 |). */
function _isTableSep(line) {
  const t = line.trim();
  if (!t || !t.includes('-')) return false;
  return /^\|?[\s\-:|]+\|?$/.test(t);
}

/** 判断一行是否是块级边界 (空行/标题/列表/引用/代码/hr) — marked 同款终止规则. */
function _isBlockBoundary(line) {
  const t = line.trim();
  if (!t) return true;                       // 空行
  if (/^#{1,6}\s/.test(t)) return true;     // 标题
  if (/^>\s?/.test(t)) return true;         // 引用
  if (/^```/.test(t)) return true;          // 代码围栏
  if (/^[-*+]\s/.test(t)) return true;      // 无序列表
  if (/^\d{1,9}[.)]\s/.test(t)) return true; // 有序列表
  if (/^\s*[-*_]{3,}\s*$/.test(t)) return true; // 水平分隔线
  return false;
}

/**
 * 逐行扫描找出所有表格块 (v13)。返回 [{start, end, html}], start/end 为
 * 在源文本中的行区间, html 为渲染后的 <table>。
 *
 * 算法 (参考 marked block matcher):
 *   1. 找「含 | 的表头行 + 下一行是分隔行」的起点;
 *   2. 从分隔行下一行起连续收集数据行, 遇到块级边界 (空行/标题/列表/引用/
 *      代码/hr) 即结束 — 因此表格后的正文/标题不会被吞;
 *   3. 至少 1 个数据行才渲染 (避免把孤立的表头+分隔行当表格)。
 */
function _extractTables(text) {
  const lines = text.split('\n');
  const out = [];
  let i = 0;
  while (i < lines.length) {
    const header = lines[i];
    // 表头: 含 | 且非分隔行本身, 且下一行是分隔行
    if (header.includes('|') && !_isTableSep(header) && i + 1 < lines.length && _isTableSep(lines[i + 1])) {
      const sep = lines[i + 1];
      const bodyLines = [];
      let j = i + 2;
      while (j < lines.length && !_isBlockBoundary(lines[j])) {
        bodyLines.push(lines[j]);
        j++;
      }
      if (bodyLines.length > 0) {
        const html = _renderTable([header, sep, ...bodyLines].join('\n'));
        if (html) {
          out.push({ start: i, end: j, html });
          i = j;
          continue;
        }
      }
    }
    i++;
  }
  return out;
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
  const headCells = parseRow(header);
  const numCols = headCells.length;
  // 2026-08-09: body 行不再强制 startsWith('|') — 容忍省略前导 | 的表格行;
  // 至少 2 列才当数据行 (普通文本被误抓时只有 1 列, 自动过滤)。
  // v12: 列数不一致时用空单元格补齐
  const bodyHtml = bodyLines
    .map((line) => parseRow(line))
    .filter((cells) => cells.length >= 2 && cells.some((c) => c))
    .map((cells) => {
      const padded = cells.length < numCols
        ? cells.concat(Array(numCols - cells.length).fill(''))
        : cells;
      return `<tr>${padded.map((c) => `<td>${_inlineCell(c)}</td>`).join('')}</tr>`;
    })
    .join('');
  if (!bodyHtml) return null;
  const headHtmlCells = headCells.map((c) => `<th>${_inlineCell(c)}</th>`).join('');
  return `<table class="md-table"><thead><tr>${headHtmlCells}</tr></thead><tbody>${bodyHtml}</tbody></table>`;
}

/** 表格单元格内联 (v13: 表格在粗体/删除线替换前提取, 这里补行内处理). */
function _inlineCell(c) {
  return String(c || '')
    .replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>')
    .replace(/~~([^~\n]+)~~/g, '<del>$1</del>');
}

/**
 * 容错表格行扫描 (v13): 表头行不含 | (如 "维度 数值/判断 依据"), 但后续
 * ≥2 行中 ≥1 行含 |。逐行扫描避免 multiline 正则陷阱; 表头疑似列表/标题/
 * 代码/引用则不处理 (防误伤普通段落)。
 */
function _extractFuzzyTables(text) {
  const lines = text.split('\n');
  const out = [];
  let i = 0;
  while (i < lines.length) {
    const h = lines[i].trim();
    // 表头候选: 无 | , 非块级边界, 非分隔行, 长度 ≤80
    const okHeader =
      h && h.length <= 80 &&
      !h.includes('|') &&
      !_isTableSep(lines[i]) &&
      !_isBlockBoundary(lines[i]) &&
      !/^[-*+#>`]|^\d+[.)]/.test(h);
    if (okHeader) {
      const bodyLines = [];
      let j = i + 1;
      while (j < lines.length && !_isBlockBoundary(lines[j])) {
        bodyLines.push(lines[j].trim());
        j++;
      }
      // 后续 ≥2 行 且 ≥1 行含 | 才按表格处理
      if (bodyLines.length >= 2 && bodyLines.some((l) => l.includes('|'))) {
        const html = _renderTableFuzzy([h, ...bodyLines]);
        if (html) {
          out.push({ start: i, end: j, html });
          i = j;
          continue;
        }
      }
    }
    i++;
  }
  return out;
}

/**
 * v11.2 容错表格 (用户报"表格渲染不够"): 处理 LLM 混合变体 —
 * 表头行不带 | (如 `维度 数值/判断 依据`), 数据行部分带 | 部分按 2+ 空格分隔
 * (如 `Market 3.6 EXCLUDE ...` 与 `| Event | — | WATCH | ...` 混排)。
 * 启发式: 单元格优先按 | 切, 切不出 ≥2 列再按 2+ 空格切。
 */
function _renderTableFuzzy(lines) {
  if (!Array.isArray(lines) || lines.length < 2) return null;
  const parse = (line) => {
    const t = String(line).trim();
    if (t.includes('|')) {
      const cells = t.replace(/^\|/, '').replace(/\|$/, '').split('|').map((c) => c.trim());
      if (cells.length > 1) return cells;
    }
    return t.split(/\s{2,}/).map((c) => c.trim()).filter(Boolean);
  };
  const rows = lines.map(parse);
  const header = rows[0] || [];
  if (header.length < 2) return null;
  const cols = Math.max(header.length, ...rows.slice(1).map((r) => r.length));
  const body = rows.slice(1)
    .filter((r) => r.length > 0 && r.some((c) => c) && !(r.length === 1 && /^-{2,}$/.test(r[0])));
  if (body.length === 0) return null;
  const cell = (r, i) => _inlineCell(i < r.length ? r[i] : '');
  const pad = (n) => Array.from({ length: Math.max(0, cols - n) }, () => '<th></th>').join('');
  return `<table class="md-table"><thead><tr>${header.map((c) => `<th>${_inlineCell(c)}</th>`).join('')}${pad(header.length)}</tr></thead>`
    + `<tbody>${body.map((r) => `<tr>${Array.from({ length: cols }, (_, i) => `<td>${cell(r, i)}</td>`).join('')}</tr>`).join('')}</tbody></table>`;
}

/** 检测 markdown 文本中是否存在“未完成的表格” (用于流式渲染降级).
 *
 * 规则: 文本末尾存在含 | 的行, 且该行之后没有空行闭合 → 表格可能还在写入,
 * 此时不能调 md() 渲染 (半截表格会解析错误), 应降级纯文本, 等 agent_speak
 * 完整事件到达后再整体 md()。
 *
 * @param {string} src 增量累积的 markdown 文本
 * @returns {boolean} true = 存在未完成表格
 */
export function tablePending(src) {
  if (src == null) return false;
  const lines = String(src).split('\n');
  let lastPipe = -1;
  for (let i = lines.length - 1; i >= 0; i--) {
    if (lines[i].includes('|')) { lastPipe = i; break; }
  }
  if (lastPipe < 0) return false;
  // 表格闭合判定: lastPipe 之后必须有空行 (或该行本身是分隔行后缺数据行 → 也算未完成)
  // 分隔行 (| --- | --- |) 之后没有数据行 → 未完成
  if (/^\|?[\s\-:|]+\|?$/.test(lines[lastPipe].trim()) && lastPipe === lines.length - 1) {
    return true;
  }
  for (let i = lastPipe + 1; i < lines.length; i++) {
    if (lines[i].trim() === '') return false; // 有空行 → 表格已闭合
  }
  return true; // 到末尾仍无空行 → 表格未完成
}

// 轻量 markdown 渲染 (v9.0): 标题/粗体/列表/代码块/表格/引用/删除线
export function md(src) {
  if (src == null) return '';
  const text = String(src).trim();
  if (!text) return '';

  // 控制台调试 (v12.1): ?md_debug=1 时打印 md 原文, 帮助区分格式问题 vs 样式问题。
  // 格式问题 = md 原文缺竖线/分隔行/空行 (LLM 输出问题, 查 prompt);
  // 样式问题 = 原文正常但渲染后表格样式不对 (查 .md-table CSS)。
  const MD_DEBUG = typeof globalThis !== 'undefined' && globalThis.__MD_DEBUG === true;
  if (MD_DEBUG) {
    // 提取疑似表格块供诊断
    const pipeLines = text.split('\n').filter((l) => l.includes('|'));
    const sepOk = /^\|?[\s\-:|]+\|?$/.test((text.split('\n')[1] || '').trim());
    console.debug('[md-debug] input:', text);
    if (pipeLines.length > 0) {
      console.debug('[md-debug] pipe-lines:', pipeLines.length, '| sep-line-ok:', sepOk);
      if (!sepOk) {
        console.warn('[md-debug] 格式问题: 分隔行缺失或不标准 (应 |---|---|), 可能渲染成普通文本');
      }
    }
  }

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

  // 3.5) 表格 (v13: 逐行扫描, 彻底避开 multiline 正则的 ^/$ 行锚点陷阱 —
  //     旧实现用 gm flag, $ 在每行行尾都匹配, 非贪婪 body 只吃到第一行数据)。
  //     参考 marked 的 block 终止规则: 表格体遇到空行/标题/列表/引用/代码/hr
  //     即结束。必须在标题/加粗替换**之前**执行 — 否则 `## 标题` 已被替换成
  //     <h2>, _isBlockBoundary 检测不到, 标题行会被当表格行吞掉。
  //     渲染结果用占位符保护, 在代码块还原时一并还原 (单元格内加粗由
  //     _renderTable 内联处理)。
  const _tblPlaceholders = [];
  const _replaceTables = (src) => {
    const tables = _extractTables(src);
    for (let t = tables.length - 1; t >= 0; t--) {
      const tbl = tables[t];
      const linesArr = src.split('\n');
      const chStart = linesArr.slice(0, tbl.start).join('\n').length + (tbl.start > 0 ? 1 : 0);
      const chEnd = linesArr.slice(0, tbl.end).join('\n').length + (tbl.end > 0 ? 1 : 0);
      _tblPlaceholders.push(tbl.html);
      const ph = `\u0000TBL${_tblPlaceholders.length - 1}\u0000`;
      src = src.slice(0, chStart) + '\n' + ph + '\n' + src.slice(chEnd);
    }
    // fuzzy 表头 (v13 行扫描): 表头行不带 | 的 LLM 变体
    const fuzzy = _extractFuzzyTables(src);
    for (let t = fuzzy.length - 1; t >= 0; t--) {
      const tbl = fuzzy[t];
      const linesArr = src.split('\n');
      const chStart = linesArr.slice(0, tbl.start).join('\n').length + (tbl.start > 0 ? 1 : 0);
      const chEnd = linesArr.slice(0, tbl.end).join('\n').length + (tbl.end > 0 ? 1 : 0);
      _tblPlaceholders.push(tbl.html);
      const ph = `\u0000TBL${_tblPlaceholders.length - 1}\u0000`;
      src = src.slice(0, chStart) + '\n' + ph + '\n' + src.slice(chEnd);
    }
    return src;
  };
  s = _replaceTables(s);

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

  // 12) 段落与换行: \n\n → 段落边界; 单 \n → 空格 (合并为同一段落)
  //     (块级元素如 h1-6/ul/ol/blockquote/table/hr 不包 <p>, 避免孤儿 </p>)
  s = s.replace(/\n{2,}/g, '\u0001');
  // v12: 单换行合并为同一段落 (而非转 <br>), 减少 LLM 一句一行产生的碎行
  s = s.replace(/([^\s])\n([^\s])/g, '$1 $2');
  s = s.replace(/\n/g, ' ');
  s = s.split('\u0001').map((seg) => {
    const t = seg.trim();
    if (!t) return '';
    if (/^(?:<h[1-6][ >]|<ul[ >]|<ol[ >]|<blockquote[ >]|<table|<pre|<hr|<div|\u0000CODE|\u0000TBL)/.test(t)) return seg;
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

  // 13.5) 还原表格占位符 (v13: 表格在标题/加粗替换前提取, 这里还原 <table>)
  s = s.replace(/\u0000TBL(\d+)\u0000/g, (_, i) => _tblPlaceholders[Number(i)] || '');

  // 14) 空段落 artifact 清理
  s = s.replace(/^(?:<br>)+/, '');
  s = s.replace(/(?:<\/p><p>|<br>)+$/, '');

  if (MD_DEBUG) {
    // 渲染后诊断: 原文含竖线但没渲染出 <table> → 格式问题 (LLM 没按模板输出);
    // 渲染出 <table> → 格式 OK, 若页面样式不对 → 样式问题 (查 .md-table CSS)。
    if (text.includes('|') && !s.includes('<table')) {
      console.warn('[md-debug] 格式问题: 原文含 | 但未渲染成表格 (分隔行/空行/竖线缺失)');
    } else if (s.includes('<table')) {
      console.debug('[md-debug] 表格渲染成功 (格式 OK; 若样式不对 → 样式问题, 查 .md-table CSS)');
    }
  }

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
