// src/advanced_trading_agent/web/static/timeline.js
// Deep thinking timeline + VERDICT climax card + final reply callouts.

import { md, escapeHtml, formatTime } from './utils.js';

const ROLE_ICONS = {
  market: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><line x1="4" y1="20" x2="20" y2="20"/><rect x="6" y="13" width="3" height="7"/><rect x="11" y="9" width="3" height="11"/><rect x="16" y="5" width="3" height="15"/></svg>',
  event: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 5h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2z"/><line x1="6" y1="9" x2="18" y2="9"/><line x1="6" y1="13" x2="18" y2="13"/><line x1="6" y1="17" x2="12" y2="17"/></svg>',
  analysis: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><polyline points="3,18 8,12 13,15 21,5"/><polyline points="15,5 21,5 21,11"/></svg>',
  risk: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2L4 6v6c0 5.5 3.8 10.7 8 12 4.2-1.3 8-6.5 8-12V6z"/><line x1="8" y1="11" x2="16" y2="11"/><line x1="8" y1="14" x2="16" y2="14"/></svg>',
  moderator: '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M12 1.5l2.6 7.4 7.4 2.6-7.4 2.6L12 21.5l-2.6-7.4L2 11.5l7.4-2.6z"/></svg>',
};

const ROLE_NAMES = {
  market: 'Market', event: 'Event', analysis: 'Analysis',
  risk: 'Risk', moderator: 'Moderator',
};

const ROLE_NAMES_EN = {
  market: 'market', event: 'event', analysis: 'analysis',
  risk: 'risk', moderator: 'moderator',
};

// 2026-08-11 (D8): 证据来源友好名 — ev_xxx ID 命中则显示中文, 其余保持原样
// (保留证据可追溯性, 不做过滤删除)。
const EVIDENCE_SOURCE_LABELS = {
  ev_roundtable_dialogue: '圆桌对话记录',
};

// ── think-card 5 角色卡 (v8.0) ────────────────────────────────────
// 立场色: 跟 utils.js STANCE_STYLES + app-refined.css --st-* 一致

const STANCE_STYLES_RC = {
  RECOMMEND: { bg: 'var(--st-rec-bg)',  color: 'var(--st-rec-fg)',  mark: '▲', label: 'RECOMMEND' },
  WATCH:     { bg: 'var(--st-watch-bg)', color: 'var(--st-watch-fg)', mark: '●', label: 'WATCH' },
  REJECT:    { bg: 'var(--st-rej-bg)',  color: 'var(--st-rej-fg)',  mark: '▼', label: 'REJECT' },
  NEUTRAL:   { bg: 'var(--st-neu-bg)',  color: 'var(--st-neu-fg)',  mark: '—', label: 'NEUTRAL' },
  DOWNGRADE: { bg: 'var(--st-rej-bg)',  color: 'var(--st-rej-fg)',  mark: '↓', label: 'DOWNGRADE' },
  VETO:      { bg: 'var(--st-rej-bg)',  color: 'var(--st-rej-fg)',  mark: '✕', label: 'VETO' },
  EXCLUDE:   { bg: 'var(--st-ex-bg)',   color: 'var(--st-ex-fg)',   mark: '⊘', label: 'EXCLUDE' },
  // 2026-08-09 (?demo=1): Analysis 立场 (BLOCK) — 综合分 < 阈值 但不达 NEUTRAL/REJECT。
  //   用拒绝色但更柔和的标记, 区别于 REJECT (▼) / VETO (✕) / EXCLUDE (⊘)。
  BLOCK:     { bg: 'var(--st-rej-bg)',  color: 'var(--st-rej-fg)',  mark: '◐', label: 'BLOCK' },
};

/**
 * 渲染 5 张角色卡（默认全部折叠）— v8.0 结构
 * 卡内 3 段: .rc-steps (结构化步骤) + .rc-tools (工具列表) + .rc-foot (立场 + 置信度)
 * @param {{role: string, stance?: string, round?: number}[]} agents
 */
/**
 * 单张角色卡模板 (v10: 横排全宽 / 渐进式创建 / R1+R2 双段)
 * 卡内结构: 头(图标+名+立场+预览+chevron) + 体(R1: summary/steps/tools + R2: round2段) + 底(立场+置信度)
 * @param {{role: string, stance?: string, round?: number}} agent
 */
export function renderRoleCard(agent = {}) {
  const seat = agent.role || '';
  const icon = ROLE_ICONS[seat] || '';
  const name = ROLE_NAMES[seat] || seat || 'Agent';
  const seatEn = ROLE_NAMES_EN[seat] || seat || 'agent';
  const stance = (agent.stance || 'NEUTRAL').toUpperCase();
  const s = STANCE_STYLES_RC[stance] || STANCE_STYLES_RC.NEUTRAL;
  const round = agent.round || 1;
  return `
    <article class="role-card collapsed" data-seat="${escapeHtml(seat)}" data-round="${round}" data-expanded="false">
      <div class="role-card-head rc-head">
        <div class="rc-id">
          <span class="role-icon rc-icon ${escapeHtml(seat)}">${icon}</span>
          <div class="rc-name-stack">
            <span class="rc-name">${escapeHtml(name)}</span>
            <span class="rc-seat">SEAT ${escapeHtml(seatEn.toUpperCase())} · ROUND ${round}</span>
            <span class="role-card-status-text">等待输入</span>
          </div>
        </div>
        <span class="stance ${stance.toLowerCase()}" style="background:${s.bg};color:${s.color}">${s.mark} ${s.label}</span>
        <span class="role-card-preview" data-preview hidden></span>
        <span class="role-card-chevron chev">▾</span>
      </div>
      <div class="role-card-body rc-body">
        <div class="role-card-summary"></div>
        <div class="rc-steps"></div>
        <div class="rc-tools" hidden></div>
        <div class="rc-round2" hidden>
          <div class="rc-round2-label">ROUND 2 · 回应追问</div>
          <div class="rc-round2-summary"></div>
          <div class="rc-round2-steps"></div>
        </div>
        <div class="role-card-meta" hidden>
          <span class="role-card-sources"></span>
          <span class="role-card-confidence" hidden>
            置信度 <span class="conf-bar"></span><span class="role-card-conf-num"></span>
          </span>
          <span class="role-card-ts"></span>
        </div>
        <div class="role-card-extras"></div>
      </div>
    </article>`;
}

/** 折叠态预览: 摘要首行 (去 markdown 符号, 截断) */
function _previewOf(src) {
  const t = String(src || '')
    .replace(/[*#`>_~|\[\]]/g, '')
    .replace(/\s+/g, ' ')
    .trim();
  return t.length > 64 ? `${t.slice(0, 64)}…` : t;
}

/** 折叠态预览可见性: 折叠且有内容才显示 */
function _syncPreview(card) {
  const p = card.querySelector('[data-preview]');
  if (!p) return;
  const collapsed = card.classList.contains('collapsed');
  p.hidden = !collapsed || !p.textContent;
}

/**
 * 渲染角色卡网格 — v10: 只渲染实际派发的 agent (0/1/2/5 皆可),
 * 不兜底补 5 张假卡 (问题不派 agent 时就不显示席位)。
 * @param {{role: string, stance?: string, round?: number}[]} agents
 */
export function renderRoleCards(agents = []) {
  if (!Array.isArray(agents) || agents.length === 0) return '';
  const cards = agents.map(renderRoleCard).join('');
  return `<div class="role-cards rt-grid">${cards}</div>`;
}

/**
 * 把 summary markdown 解析成结构化步骤 — 跟 07-preview 的 "STEP 1 · 情绪" 格式对齐
 * 兼容三种 step 标记:
 *   - "STEP 1: 情绪" / "STEP 1 · 情绪" / "STEP 1：情绪"
 *   - markdown heading "### 1. 情绪" / "## STEP 1: 情绪"
 *   - 纯加粗 "**STEP 1** 情绪"
 * 解析失败时兜底: 整段作为单一步骤 (label="推理", body=全文)
 *
 * @param {string} summary
 * @returns {{label: string, body: string}[]}
 */
export function parseSummaryToSteps(summary) {
  if (!summary) return [];
  const text = String(summary).replace(/\r\n/g, '\n').trim();
  const lines = text.split('\n');
  const matches = [];

  const normalizeMarkerLine = (line) => String(line || '')
    .replace(/^\s*[│|>•\-–—]\s*/, '')
    .trim();

  const matchStepLine = (line) => {
    const clean = normalizeMarkerLine(line);
    // 1) 显式 "STEP N (label): rest" / "STEP N · label" — 只取语义标签, 不加 STEP 前缀
    let m = clean.match(/^(?:#{1,4}\s*)?(?:\*\*)?\s*STEP\s*\d+\s*(?:[\(（]([^\)）\n]+)[\)）])?\s*(?:(?:[:：·\.]|[\-–—])\s*(.*?))?\s*(?:\*\*)?\s*$/i);
    if (m) {
      const parenLabel = (m[1] || '').trim();
      const rest = (m[2] || '').replace(/\*+$/, '').trim();
      if (parenLabel) return { label: parenLabel, firstBody: rest };
      if (!rest) return { label: '推理', firstBody: '' };
      const labelBody = rest.match(/^([^:：]{1,18})\s*[:：]\s*(.+)$/);
      if (labelBody) return { label: labelBody[1].trim(), firstBody: labelBody[2].trim() };
      const isBodyLike = rest.length > 18 || /[，,；;。]|→|=|>|<|%|\[ev_/i.test(rest);
      return isBodyLike ? { label: '推理', firstBody: rest } : { label: rest, firstBody: '' };
    }
    // 2) 编号标题 "### 1. 流动性" → 流动性
    m = clean.match(/^#{1,4}\s*(\d+)[\.、]\s*(.+?)\s*$/);
    if (m) return { label: m[2].trim(), firstBody: '' };
    // 3) 语义化标题 "## 流动性" / "## 情绪面" (v10.1: 报告用语义小标题分节)
    m = clean.match(/^#{1,4}\s+([^#\n]{1,24}?)\s*$/);
    if (m) return { label: m[1].trim(), firstBody: '' };
    return null;
  };

  let offset = 0;
  for (let i = 0; i < lines.length; i++) {
    const hit = matchStepLine(lines[i]);
    if (hit) {
      matches.push({
        line: i,
        index: offset,
        num: hit.num,
        label: hit.label,
        firstBody: hit.firstBody,
      });
    }
    offset += lines[i].length + 1;
  }
  if (matches.length === 0) {
    // 兜底: 整段作为单步
    return [{ label: '推理', body: md(text) }];
  }

  // 切片: 每段从当前 step 后一行开始到下一个 step 之前; header 同行正文并入 body。
  return matches.map((s, i) => {
    const startLine = s.line + 1;
    const endLine = i + 1 < matches.length ? matches[i + 1].line : lines.length;
    const bodyParts = [];
    if (s.firstBody) bodyParts.push(s.firstBody);
    bodyParts.push(lines.slice(startLine, endLine).join('\n').trim());
    const body = bodyParts.filter(Boolean).join('\n').trim();
    return {
      label: s.label,
      body: body ? md(body) : '',
    };
  });
}

/**
 * 渲染工具列表 (跟 07-preview 的 get_xxx_spot_detail 列表对齐)
 * @param {string[]} tools
 * @returns {string}
 */
function renderToolList(tools) {
  // v11: 工具只显示调用次数, 不逐个列出
  if (!Array.isArray(tools) || tools.length === 0) {
    return `<div class="tools-list"><div class="tool-item is-empty">未调用工具</div></div>`;
  }
  return `<div class="tools-list"><div class="tool-item">⚙ 调用工具 <b>${tools.length}</b> 次</div></div>`;
}

/**
 * 局部更新某角色卡的完整报告（不重渲染整个 card，保持折叠态）— v8.0
 * 把 summary 解析为结构化步骤; 工具列表 / 立场带单独渲染
 * @param {string} seat
 * @param {{stance?: string, summary?: string, sources?: string[], conf?: number,
 *          ts?: string, round?: number, tools?: string[]}} evidence
 */
export function updateRoleCard(seat, evidence = {}) {
  // v10.2: 双轮各一组卡片 — 按轮次作用域查询 (R2 内容更新 R2 的卡, 不动 R1)
  const qRound = Number(evidence.round) || 1;
  const card = document.querySelector(`.role-card[data-seat="${CSS.escape(seat)}"][data-round="${qRound}"]`)
    || document.querySelector(`.role-card[data-seat="${CSS.escape(seat)}"]`);
  if (!card) return false;

  // v10.2: 双轮各一组卡 — round 只用于选卡, 内容一律进该卡主 summary/steps
  const round = Number(evidence.round) || Number(card.dataset.round) || 1;
  card.dataset.round = String(round);

  const meta = card.querySelector('.role-card-meta');
  const sourcesEl = card.querySelector('.role-card-sources');
  const confWrap = card.querySelector('.role-card-confidence');
  const tsEl = card.querySelector('.role-card-ts');
  const summaryEl = card.querySelector('.role-card-summary');
  const stepsEl = card.querySelector('.rc-steps');
  const toolsEl = card.querySelector('.rc-tools');
  const footStance = card.querySelector('.rc-foot-stance');
  const footConf = card.querySelector('.rc-foot-conf');

  // 立场 — 头部 chip + 立场带 (两轮共用, 后者覆盖)
  if (evidence.stance) {
    const key = evidence.stance.toUpperCase();
    const s = STANCE_STYLES_RC[key] || STANCE_STYLES_RC.NEUTRAL;
    const headChip = card.querySelector('.role-card-head .stance');
    if (headChip) {
      headChip.className = `stance ${key.toLowerCase()}`;
      headChip.style.background = s.bg;
      headChip.style.color = s.color;
      headChip.textContent = `${s.mark} ${s.label}`;
    }
    if (footStance) footStance.textContent = s.label;
  }

  // Round
  if (evidence.round) {
    const seatEl = card.querySelector('.rc-seat');
    if (seatEl) seatEl.textContent = `SEAT ${(ROLE_NAMES_EN[card.dataset.seat] || '').toUpperCase()} · ROUND ${evidence.round}`;
  }

  // 结构化步骤 — 把 summary markdown 切分 (R1→主段, R2→round2 段)
  if (evidence.summary != null) {
    const steps = parseSummaryToSteps(evidence.summary);
    if (summaryEl) {
      summaryEl.classList.remove('streaming-raw'); // 2026-08-13: 完整文本到达 → 结束纯文本占位
      summaryEl.innerHTML = md(evidence.summary);
      summaryEl.hidden = steps.length > 0;
    }
    if (stepsEl) {
      stepsEl.hidden = steps.length === 0;
      stepsEl.innerHTML = steps.length === 0
        ? '<div class="rc-step"><div class="rc-step-body">暂无推理</div></div>'
        : steps.map(s => `<div class="rc-step"><div class="rc-step-label">${escapeHtml(s.label)}</div><div class="rc-step-body">${s.body}</div></div>`).join('');
    }
    // 折叠预览 (取摘要首行)
    const preview = card.querySelector('[data-preview]');
    if (preview) {
      preview.textContent = _previewOf(evidence.summary);
      _syncPreview(card);
    }
  }

  // 工具列表 (仅 R1 段)
  if (toolsEl) {
    if (Array.isArray(evidence.tools)) {
      toolsEl.innerHTML = renderToolList(evidence.tools);
      toolsEl.hidden = false;
    } else if (evidence.tools === null) {
      toolsEl.innerHTML = renderToolList([]);
      toolsEl.hidden = false;
    }
  }

  // sources
  if (Array.isArray(evidence.sources) && evidence.sources.length > 0) {
    sourcesEl.innerHTML = evidence.sources
      .map(s => `<span class="tl-source">${escapeHtml(EVIDENCE_SOURCE_LABELS[String(s)] || String(s))}</span>`)
      .join('');
  }

  // 置信度 — 头部 meta + 立场带
  const confNum = card.querySelector('.role-card-conf-num');
  const confBar = card.querySelector('.conf-bar');
  if (typeof evidence.conf === 'number') {
    if (confWrap) confWrap.hidden = false;
    if (confNum) confNum.textContent = evidence.conf.toFixed(2);
    if (confBar) confBar.style.setProperty('--c', evidence.conf);
    if (footConf) footConf.textContent = evidence.conf.toFixed(2);
  }

  // 时间戳 (后端 ts 为带时区 ISO 串 → new Date 解析并转本地时区 HH:MM:SS; 解析失败留空)
  if (evidence.ts) {
    const d = new Date(evidence.ts);
    if (!isNaN(d.getTime())) tsEl.textContent = formatTime(d, { seconds: true });
    else tsEl.textContent = '';
  }

  // meta 可见性统一 (2026-08-11 D8): 任一字段有内容即显示
  meta.hidden = !(sourcesEl.children.length || !confWrap.hidden || tsEl.textContent);

  return true;
}
/**
 * 设置角色卡的状态文字 + 颜色
 * @param {string} seat
 * @param {'waiting'|'speaking'|'done'} status
 * @param {string} [extra]  状态文字附加内容（如追问文字）
 */
export function setRoleCardState(seat, status = 'waiting', extra = '', round = 1) {
  const card = document.querySelector(`.role-card[data-seat="${CSS.escape(seat)}"][data-round="${round}"]`)
    || document.querySelector(`.role-card[data-seat="${CSS.escape(seat)}"]`);
  if (!card) return false;
  const el = card.querySelector('.role-card-status-text');
  if (!el) return false;
  el.classList.remove('is-speaking', 'is-done');
  const labelMap = {
    waiting: '等待输入',
    speaking: '深度思考中…',
    done: '已发言 ✓',
    questioning: '❓ 追问：',
  };
  el.textContent = (labelMap[status] || '等待输入') + (extra ? ` ${extra}` : '');
  if (status === 'speaking') el.classList.add('is-speaking');
  if (status === 'done') el.classList.add('is-done');
  return true;
}

/**
 * 切换某角色卡的展开/折叠状态
 * @param {string} seat
 */
export function toggleRoleCard(seatOrCard) {
  // v11: 直接操作传入的卡片元素 (R1/R2 两组卡都能独立折叠, 不再 query 第一个)
  const card = typeof seatOrCard === 'string'
    ? document.querySelector(`.role-card[data-seat="${CSS.escape(seatOrCard)}"]`)
    : seatOrCard;
  if (!card) return false;
  const expanded = card.dataset.expanded === 'true';
  card.dataset.expanded = expanded ? 'false' : 'true';
  card.classList.toggle('collapsed', expanded);
  _syncPreview(card);
  return !expanded;
}

/** 绑定整张卡片点击 → 切换展开（在 main.js 渲染后调用一次） */
export function bindRoleCardClicks(container = document) {
  container.addEventListener('click', (e) => {
    const card = e.target.closest('.role-card');
    if (!card) return;
    toggleRoleCard(card);
  });
}

/** 收拢容器内全部角色卡 (流式全部跑完 → 折叠成概览)。 */
export function collapseAllRoleCards(container = document) {
  const cards = container.querySelectorAll('.role-card');
  cards.forEach((card) => {
    card.dataset.expanded = 'false';
    card.classList.add('collapsed');
    _syncPreview(card);
  });
}

export function renderRoleNode({ role, stance, summary, sources = [], conf, ts, round = 1 }) {
  const icon = ROLE_ICONS[role] || '';
  const name = ROLE_NAMES[role] || role;
  const stanceKey = (stance || 'NEUTRAL').toLowerCase();
  const stanceStyle = {
    RECOMMEND: { bg: 'rgba(79,117,88,0.12)', color: '#4f7558', border: 'rgba(79,117,88,0.35)', mark: '▲' },
    WATCH:     { bg: 'rgba(180,129,66,0.12)', color: '#b48142', border: 'rgba(180,129,66,0.35)', mark: '●' },
    REJECT:    { bg: 'rgba(168,80,70,0.12)', color: '#a85046', border: 'rgba(168,80,70,0.35)', mark: '▼' },
    NEUTRAL:   { bg: 'rgba(108,117,125,0.10)', color: '#6b5d4d', border: 'rgba(108,117,125,0.25)', mark: '—' },
    DOWNGRADE: { bg: 'rgba(168,80,70,0.12)', color: '#a85046', border: 'rgba(168,80,70,0.35)', mark: '↓' },
    VETO:      { bg: 'rgba(168,80,70,0.12)', color: '#a85046', border: 'rgba(168,80,70,0.35)', mark: '✕' },
  }[stance] || { bg: 'rgba(108,117,125,0.10)', color: '#6b5d4d', border: 'rgba(108,117,125,0.25)', mark: '—' };
  const sourcesHtml = sources.slice(0, 4).map(s => `<span class="tl-source">${escapeHtml(s)}</span>`).join('');
  const confBar = conf != null ? `<span class="tl-confidence">置信度 <span class="conf-bar" data-c="${conf}"></span> ${conf.toFixed(2)}</span>` : '';
  const roundTag = round > 1 ? `<span class="round-tag">${round === 2 ? '2nd' : round}</span>` : '';
  return `
    <div class="tl-item ${role}">
      <div class="tl-row1">
        <span class="tl-role"><span class="role-icon ${role}">${icon}</span>${name}${roundTag}</span>
        <span class="stance ${stanceKey}" style="background:${stanceStyle.bg};color:${stanceStyle.color};border:1px solid ${stanceStyle.border}">${stanceStyle.mark} ${stance || 'neutral'}</span>
        <span class="tl-time">${ts || ''}</span>
      </div>
      <div class="tl-sum">${md(summary)}</div>
      <div class="tl-meta-row">${sourcesHtml}${confBar}</div>
    </div>`;
}

export function renderRoundDivider(round, meta) {
  const label = round === 1 ? '各席位独立研判' : round === 2 ? '回应追问 · 立场修正' : `Round ${round}`;
  const metaHtml = meta
    ? `<span class="meta">${escapeHtml(meta)}</span>`
    : (round === 1
        ? '<span class="meta">5 步推理 + 工具调用 · 4 worker 并行</span>'
        : '<span class="meta">每位 worker 1-2 步应答 + 是否修正立场</span>');
  return `
    <div class="round-divider" data-round="${round}">
      <span class="badge"><span class="round-num">ROUND ${round}</span>${escapeHtml(label)}</span>
      ${metaHtml}
    </div>`;
}

/**
 * 渲染主持人 4 问面板 (Round 1 → Round 2 桥) — 跟 07-preview 一致
 * @param {Array<{seat: string, text: string}>} questions
 * @param {string} [headMeta] 顶部右侧说明, 默认 "Round 1 → Round 2 之间"
 */
export function renderModeratorQuestions(questions = [], headMeta) {
  if (!Array.isArray(questions) || questions.length === 0) return '';
  const list = questions.map((q) => {
    const seat = q.seat || 'moderator';
    return `<div class="mod-question mq-item">
      <span class="seat-tag target ${escapeHtml(seat)}">${escapeHtml(seat)}</span>
      <div class="q-body q">${md(q.text || '')}</div>
    </div>`;
  }).join('');
  return `
    <section class="mod-questions glass in-view" aria-label="主持人追问">
      <header class="mod-questions-head mq-head">
        <span class="label">Moderator questions</span>
        <span class="meta">${escapeHtml(headMeta || 'Round 1 → Round 2 之间')}</span>
      </header>
      <div class="mod-questions-list mq-grid">${list}</div>
    </section>`;
}

// ── 流式输出: agent 正在发言 (深度思考实时反馈) ─────────────────
// 2026-08-08: 后端 run_stream 已发 agent_speaking (开始发言),
// 前端此前不渲染 → 用户干等 1 分钟无反馈。这里补上 "正在发言" 脉冲。

export function renderAgentSpeaking({ agent = '', label = '', icon = '', seat_id = '' }) {
  const role = seat_id || agent.toLowerCase().replace(/_agent$/, '').replace(/\s+/g, '_');
  const ic = icon || (ROLE_ICONS[role] || '');
  const name = label || ROLE_NAMES[role] || agent || 'Agent';
  return `
    <div class="tl-item speaking" data-seat="${escapeHtml(seat_id || role)}">
      <div class="tl-row1">
        <span class="tl-role"><span class="role-icon ${escapeHtml(role)}">${ic}</span>${escapeHtml(name)}</span>
        <span class="speaking-pulse"><span class="dot"></span><span class="dot"></span><span class="dot"></span> 深度思考中…</span>
      </div>
    </div>`;
}

/** 把 agent 发言文本追加进对应 seat 的 speaking 卡片 (流式逐字). */
export function renderAgentSpeech({ agent = '', text = '', seat_id = '' }) {
  const role = seat_id || agent.toLowerCase().replace(/_agent$/, '').replace(/\s+/g, '_');
  return `
    <div class="tl-item speech" data-seat="${escapeHtml(seat_id || role)}">
      <div class="tl-row1">
        <span class="tl-role"><span class="role-icon ${escapeHtml(role)}">${escapeHtml(agent || 'Agent')}</span>发言</span>
      </div>
      <div class="tl-sum speech-body">${md(text)}</div>
    </div>`;
}

// 工具调用日志 (v11.2): 只显示累计次数, 不逐个列工具明细 (用户报"工具调用
// 太多条, 分开显示很吵"); 次数由 main.js 的 tool_activity 聚合逻辑维护。
export function renderToolActivity({ agent, calls = [], ts }) {
  const name = ROLE_NAMES[agent] || agent || 'Agent';
  const n = Array.isArray(calls) ? calls.length : 0;
  const ic = ROLE_ICONS[agent] || '';
  return `
    <div class="tool-count-line" data-role="${agent || ''}">
      <span class="role-icon ${agent || 'unknown'}">${ic}</span>
      <span>${escapeHtml(name)} · 工具调用 <b>${n}</b> 次</span>
      ${ts ? `<span class="tl-time">${ts}</span>` : ''}
    </div>`;
}

export function renderModeratorQuestion(text, ts) {
  return `
    <div class="tl-item moderator-q">
      <div class="tl-row1">
        <span class="tl-role"><span class="role-icon moderator">${ROLE_ICONS.moderator}</span>Moderator</span>
        <span style="font-size:10.5px;background:rgba(180,129,66,0.12);color:#b48142;padding:2px 8px;border-radius:4px;font-weight:700">❓ 追问</span>
        <span class="tl-time">${ts || ''}</span>
      </div>
      <div class="tl-sum" style="font-style:italic;color:var(--ink-2)">${md(text)}</div>
    </div>`;
}

/**
 * 渲染终裁卡 → 报告总结模板 (v8.0)
 * 跟 07-real-2rounds.html 的"暂不关注"裁决卡视觉一致:
 * 头 (decision + pressure + confidence) + 5 metric 盒
 * + 投票分布 + 跨 agent 矛盾 + Moderator 推理 + 下一步建议 + disclaimer
 *
 * @param {{
 *   decision?: string, pressure?: string, confidence?: number,
 *   votes?: {recommend?: number, watch?: number, neutral?: number, reject?: number, exclude?: number},
 *   sources?: Array<{text: string, up?: boolean}>,
 *   reasoning?: string,
 *   metrics?: {sector_change?: string, width?: string, capital_inflow?: string,
 *              composite_score?: string, hard_risk?: string},
 *   contradictions?: string[],
 *   next_steps?: string,
 *   disclaimer?: string,
 *   meta?: {trade_date?: string, total_ms?: number, etf_count?: number, roundtable_status?: string}
 * }} payload
 */
export function renderVerdictCard({
  decision = 'NEUTRAL',
  pressure = 'neutral',
  confidence = 0,
  votes = {},
  sources = [],
  reasoning,
  metrics = {},
  contradictions = [],
  next_steps,
  disclaimer,
  meta = {},
} = {}) {
  const decisionKey = (decision || 'NEUTRAL').toLowerCase();
  const arrow = pressure === 'upgrade' ? '↑' : pressure === 'downgrade' ? '↓' : '→';
  const arrowClass = pressure === 'upgrade' ? 'up' : pressure === 'downgrade' ? 'down' : '';

  // ── 中文结论 headline (跟 07-preview 的 "暂不关注." 对齐) ──
  const headline = {
    recommend: '值得关注',
    watch: '保留观察',
    reject: '暂不关注',
    neutral: '数据不足，暂不下结论',
  }[decisionKey] || '暂不关注';

  // ── 投票分布 (5 档) ──
  const v = {
    recommend: votes.recommend || 0,
    watch:     votes.watch || 0,
    reject:    votes.reject || 0,
    neutral:   votes.neutral || 0,
    exclude:   votes.exclude || 0,
  };
  const totalVotes = v.recommend + v.watch + v.reject + v.neutral + v.exclude;
  const counterOrder = ['recommend', 'watch', 'reject', 'neutral', 'exclude'];
  const counterLabels = { recommend: 'RECOMMEND', watch: 'WATCH', reject: 'REJECT', neutral: 'NEUTRAL', exclude: 'EXCLUDE' };
  const voteBarsHtml = counterOrder
    .filter(k => v[k] > 0)
    .map(k => `<div class="vote-tally-bar ${k}" style="flex:${v[k]}" title="${counterLabels[k]} × ${v[k]}"></div>`)
    .join('');
  const voteCountersHtml = counterOrder
    .filter(k => v[k] > 0)
    .map(k => `<span class="vote-tally-counter ${k}"><span class="swatch"></span><span class="num">${v[k]}</span><span class="name">${counterLabels[k]}</span></span>`)
    .join('');

  // ── 跨 agent 矛盾 ──
  const contradictionsHtml = (Array.isArray(contradictions) && contradictions.length > 0)
    ? `<div class="cross-contradictions">
        <div class="head">跨 agent 矛盾识别</div>
        <ul>${contradictions.map(c => `<li>${md(c)}</li>`).join('')}</ul>
      </div>`
    : '';

  // ── 下一步建议 ──
  const nextStepsHtml = next_steps
    ? `<div class="next-steps">
        <div class="head">下一步建议</div>
        <div>${md(next_steps)}</div>
      </div>`
    : '';

  // ── 来源 + 压力 ──
  const sourcesHtml = (Array.isArray(sources) ? sources : [])
    .map(s => `<span class="src ${s.up ? 'up' : (s.down ? 'down' : '')}">${escapeHtml(s.text || s)}</span>`)
    .join('');

  // ── 推理 (callout) ──
  const reasoningHtml = reasoning
    ? `<div class="verdict-callout">
        <div class="head">Moderator 推理</div>
        <div>${md(reasoning)}</div>
      </div>`
    : '';

  // ── Disclaimer (P0-1, 不可绕过) ──
  const disclaimerText = disclaimer
    || '本结论仅为研究输出, 不构成交易建议。系统不下单, 不推荐单只标的。';

  // ── meta 行 (跟 07-preview 的 v-meta 对齐 + v9.2 设计稿加 rounds/tokens/tools/
  // data_integrity/adr) ──
  const metaItems = [];
  if (meta && meta.trade_date) metaItems.push(`交易日 <b>${escapeHtml(String(meta.trade_date))}</b>`);
  if (meta && Number(meta.total_ms) > 0) metaItems.push(`耗时 <b>${(Number(meta.total_ms) / 1000).toFixed(1)}s</b>`);
  if (meta && Number(meta.etf_count) > 0) metaItems.push(`候选 ETF <b>${Number(meta.etf_count)}</b>`);
  if (meta && Number(meta.rounds) > 0) metaItems.push(`圆桌轮次 <b>${Number(meta.rounds)}</b>`);
  if (meta && Number(meta.tokens) > 0) metaItems.push(`token <b>${Number(meta.tokens).toLocaleString()}</b>`);
  if (meta && Number(meta.tools) > 0) metaItems.push(`工具调用 <b>${Number(meta.tools)}</b>`);
  if (meta && Number(meta.data_integrity) > 0) metaItems.push(`数据完整度 <b>${Number(meta.data_integrity).toFixed(2)}</b>`);
  if (meta && meta.adr) metaItems.push(`Risk <b>${escapeHtml(String(meta.adr))}</b>`);
  const metaHtml = metaItems.length > 0
    ? `<div class="verdict-meta">${metaItems.map(s => `<span>${s}</span>`).join('')}</div>`
    : '';

  return `
    <article class="verdict-card" data-decision="${escapeHtml(decisionKey)}">
      <header class="verdict-head">
        <div class="icon-wrap"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 5H7a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2h-2"/><rect x="9" y="3" width="6" height="4" rx="1"/><path d="m9 14 2 2 4-4"/></svg></div>
        <div>
          <h3>报告总结</h3>
          <small>Moderator final · ${escapeHtml(pressure || 'neutral')}</small>
        </div>
        <div class="head-meta">
          <span class="dot">●</span>
          <span>CONF ${(confidence || 0).toFixed(2)} · PRESSURE ${escapeHtml(pressure || 'neutral').toUpperCase()}</span>
        </div>
        <span class="badge-large ${escapeHtml(decisionKey)}">${escapeHtml(decision)}</span>
      </header>
      <div class="verdict-headline ${escapeHtml(decisionKey)}">${escapeHtml(headline)}<span class="punct">.</span></div>
      ${totalVotes > 0 ? `
        <div class="vote-tally">
          <span class="label">投票</span>
          <div class="vote-bars">${voteBarsHtml}</div>
          <span class="vote-tally-counters">${voteCountersHtml}</span>
        </div>` : ''}
      ${reasoningHtml}
      ${contradictionsHtml}
      ${nextStepsHtml}
      <div class="pressure-row">
        <span class="arrow-up ${arrowClass}">${arrow}</span>
        <strong>${escapeHtml(pressure || 'neutral')}</strong>
        <span class="src-list">${sourcesHtml}</span>
      </div>
      ${metaHtml}
      <div class="verdict-disclaimer">${escapeHtml(disclaimerText)}</div>
      <div class="msg-actions verdict-actions">
        <button class="msg-action-btn" type="button"
                data-action="reflection-audit"
                data-msg-id="verdict-${Date.now()}"
                title="对这份报告做挑刺审计 — 找出无数据支撑 / 过度推断 / 数据过期 / 矛盾论据">
          <span aria-hidden="true">🔍</span> 挑刺
        </button>
      </div>
      <div class="reflection-result verdict-reflection" hidden></div>
    </article>`;
}

export function renderCallout(type, title, body, iconHtml) {
  return `
    <div class="callout ${type}">
      <span class="ico">${iconHtml || ''}</span>
      <div class="body">
        <strong>${title || ''}</strong><br>
        ${md(body)}
      </div>
    </div>`;
}

// 2026-08-12 (UI 升级): final_reply 模板改成 v8 报告总结卡 (跟 08-v8-report-summary.html
// preview 一致, 跟 verdict 卡视觉对齐)。旧字段 (summary/recommendations/risk_warnings/
// action_items) 仍兼容 — 映射到 v8 卡的 reasoning/contradictions/next_steps 字段, 由
// console.py 透传 v8 字段时优先使用新字段。
export function renderFinalReply(ev = {}) {
  // ── 字段映射: 旧 shape → v8 shape ──
  // 优先使用新 v8 字段 (decision/pressure/confidence/votes/sources/reasoning/
  // metrics/contradictions/next_steps/disclaimer), 旧字段作为 fallback.
  const legacy = {
    summary: (ev && ev.summary) || '',
    recommendations: (ev && ev.recommendations) || '',
    risk_warnings: (ev && ev.risk_warnings) || '',
    action_items: (ev && ev.action_items) || '',
  };
  const v8 = {
    decision: (ev && ev.decision) || 'NEUTRAL',
    pressure: (ev && ev.pressure) || 'neutral',
    confidence: (ev && typeof ev.confidence === 'number') ? ev.confidence : 0.5,
    votes: (ev && ev.votes) || {},
    sources: (ev && ev.sources) || [],
    reasoning: (ev && ev.reasoning) || '',
    metrics: (ev && ev.metrics) || {},
    contradictions: (ev && ev.contradictions) || [],
    next_steps: (ev && ev.next_steps) || '',
    disclaimer: (ev && ev.disclaimer) || '',
    meta: (ev && ev.meta) || {},
  };

  // 旧字段 fallback 合并 (新字段为空时填入)
  if (!v8.reasoning && legacy.summary) {
    let r = String(legacy.summary).trim();
    if (legacy.recommendations) r += `\n\n**推荐**\n${legacy.recommendations}`;
    v8.reasoning = r;
  }
  if ((!v8.contradictions || v8.contradictions.length === 0) && legacy.risk_warnings) {
    v8.contradictions = [String(legacy.risk_warnings)];
  }
  if (!v8.next_steps && legacy.action_items) {
    v8.next_steps = String(legacy.action_items);
  }

  // 委托给 v8 报告总结卡渲染 — 跟 renderVerdictCard 同模板, 视觉完全一致。
  const cardHtml = renderVerdictCard(v8);
  // 2026-08-10 (UI 重复修复): full_report 折叠为 <details>「查看完整报告」,
  // 默认收起 — verdict 卡的结构化字段 (决策/投票/矛盾/下一步) 已覆盖核心内容,
  // 完整 Moderator markdown 保留在折叠区供审计/追溯, 不再整段重复渲染。
  const fullReportRaw = (ev && ev.full_report) || '';
  // 剥离可能的 "Auditor 总结" 标题 (后端残留) + Moderator 终裁 JSON 契约块
  // (机读通道, 不进入人类可读报告)。
  const fullReport = fullReportRaw
    .replace(/^#{1,6}\s*Auditor\s*总结\s*\n*/m, '')
    .replace(/```json[\s\S]*?```/gi, '')
    .trim();
  if (!fullReport) return cardHtml;
  return `${cardHtml}
<details class="full-report-wrap">
  <summary>查看完整报告（4 Agent 立场表 · 矛盾清单 · Moderator 提问与回应）</summary>
  <article class="full-report">${md(fullReport)}</article>
</details>`;
}

// ════════════════════════════════════════════════════════════════════
// ETF 推荐卡片 + 数据表 (2026-08-08)
// AI 回答时把 etf_recommendations / 工具数据 渲染成可视化卡片,而不是塞文本。
// ════════════════════════════════════════════════════════════════════

/** 格式化 +N% / -N% 涨跌幅,正绿负红,置灰 — */
function _pct(n) {
  if (n == null || isNaN(n)) return '<span class="pct na">—</span>';
  const v = Number(n);
  const cls = v > 0 ? 'up' : v < 0 ? 'down' : 'flat';
  const sign = v > 0 ? '+' : '';
  return `<span class="pct ${cls}">${sign}${v.toFixed(2)}%</span>`;
}

/** 单只 ETF 推荐卡片 */
function _renderETFCard(item, idx) {
  const code = escapeHtml(item.code || '—');
  const name = escapeHtml(item.name || '—');
  const sector = escapeHtml(item.sector || '');
  const reason = escapeHtml(item.reason || '');
  const rank = item.rank || idx + 1;
  const changePct = item.change_pct;
  const latestPrice = item.latest_price;
  const premium = item.premium_discount;
  return `
    <article class="etf-card" data-code="${code}">
      <header class="etf-card-head">
        <span class="etf-rank">#${rank}</span>
        <div class="etf-name-block">
          <strong class="etf-name">${name}</strong>
          <code class="etf-code">${code}</code>
        </div>
        ${sector ? `<span class="etf-sector-tag">${sector}</span>` : ''}
      </header>
      ${latestPrice != null || changePct != null || premium != null ? `
      <div class="etf-card-stats">
        ${latestPrice != null ? `<div class="stat"><span class="lbl">现价</span><span class="val">${Number(latestPrice).toFixed(3)}</span></div>` : ''}
        ${changePct != null ? `<div class="stat"><span class="lbl">涨跌幅</span>${_pct(changePct)}</div>` : ''}
        ${premium != null ? `<div class="stat"><span class="lbl">溢价率</span><span class="val ${premium > 0.01 ? 'warn' : ''}">${(Number(premium) * 100).toFixed(2)}%</span></div>` : ''}
      </div>` : ''}
      ${reason ? `<p class="etf-reason">${reason}</p>` : ''}
    </article>`;
}

/** 渲染整组 ETF 推荐卡片 (grid) */
export function renderETFCards(items = [], warnings = []) {
  if (!Array.isArray(items) || items.length === 0) return '';
  const cards = items
    .filter(it => it && (it.code || it.name))
    .map((it, i) => _renderETFCard(it, i))
    .join('');
  const warningHtml = (warnings || []).length
    ? `<div class="etf-warn-banner">⚠ ${escapeHtml(warnings.join('; '))}</div>`
    : '';
  return `
    <article class="etf-recommendations">
      <header class="etf-recommendations-head">
        <span class="ico">📊</span>
        <span>ETF 推荐 (${items.length})</span>
      </header>
      ${warningHtml}
      <div class="etf-grid">${cards}</div>
    </article>`;
}

/** 渲染数据表 (sector rotation / capital flow / sector rank) */
export function renderDataTable({ title, icon, columns, rows, footer }) {
  if (!Array.isArray(rows) || rows.length === 0) return '';
  const head = columns
    .map(c => `<th class="dt-col-${escapeHtml(c.key)}">${escapeHtml(c.label)}</th>`)
    .join('');
  const body = rows
    .map(row => {
      const tds = columns
        .map(c => {
          let v = row[c.key];
          // 数值格式化
          if (c.format === 'pct') v = _pct(v).replace(/<\/?span[^>]*>/g, '');
          else if (c.format === 'money') v = v != null ? `${(Number(v) / 1e8).toFixed(2)} 亿` : '—';
          else if (c.format === 'num') v = v != null ? Number(v).toLocaleString('zh-CN') : '—';
          else if (c.format === 'float') v = v != null ? Number(v).toFixed(2) : '—';
          else v = v != null ? escapeHtml(String(v)) : '—';
          const cls = c.format === 'pct' ? 'dt-num' : '';
          // 涨跌幅列染色
          let styled = v;
          if (c.format === 'pct' && v != null) {
            const n = Number(v.replace('%', ''));
            const colorCls = n > 0 ? 'up' : n < 0 ? 'down' : 'flat';
            styled = `<span class="pct ${colorCls}">${v}</span>`;
          }
          return `<td class="${cls}">${styled}</td>`;
        })
        .join('');
      return `<tr>${tds}</tr>`;
    })
    .join('');
  const footerHtml = footer
    ? `<tfoot><tr><td colspan="${columns.length}" class="dt-footer">${escapeHtml(footer)}</td></tr></tfoot>`
    : '';
  return `
    <article class="data-table-card">
      <header class="dt-head">
        <span class="ico">${icon || '📈'}</span>
        <span>${escapeHtml(title)}</span>
      </header>
      <table class="dt-table">
        <thead><tr>${head}</tr></thead>
        <tbody>${body}</tbody>
        ${footerHtml}
      </table>
    </article>`;
}

// ════════════════════════════════════════════════════════════════════
// 流式打字机 + 深度思考折叠区 (2026-08-11)
// 消费 SSE: agent_token (正文增量, 打字机) / agent_thought (推理过程)。
// 原则: 增量一律纯文本追加 (textContent, 不做 md 重渲染 — 性能);
//       完整文本 (agent_speak) 才用 md() 一次性渲染替换。
// ════════════════════════════════════════════════════════════════════

function _cssEsc(s) {
  if (window.CSS && window.CSS.escape) return window.CSS.escape(String(s));
  return String(s).replace(/["\\]/g, '\\$&');
}

/** 深度思考折叠区 HTML (首次创建 / delta=false 整体替换用). */
export function renderThoughtBlock({ agent = '', seat_id = '', text = '' }) {
  return `
    <details class="thought-block" data-seat="${escapeHtml(seat_id)}">
      <summary>🧠 深度思考</summary>
      <div class="thought-body">${escapeHtml(text)}</div>
    </details>`;
}

/** 向已存在的 thought-body 追加纯文本增量 (不重跑 md, 性能). 找不到返回 null. */
export function appendThoughtText(seat_id, text) {
  const body = document.querySelector(`.thought-block[data-seat="${_cssEsc(seat_id)}"] .thought-body`);
  if (!body) return null;
  body.appendChild(document.createTextNode(text == null ? '' : String(text)));
  return body;
}

/** 向 seat 的 speech-body 追加正文 token 增量 (打字机, 纯文本). 找不到返回 null. */
export function appendTokenToSeat(seat_id, text) {
  const body = document.querySelector(`.tl-item.speech[data-seat="${_cssEsc(seat_id)}"] .speech-body`);
  if (!body) return null;
  body.appendChild(document.createTextNode(text == null ? '' : String(text)));
  return body;
}

/**
 * 查找或创建 seat 的发言卡片 (.tl-item.speech[data-seat]), 复用 renderAgentSpeech 的
 * 结构, 返回 speech-body 元素. container 为可选挂载根 (未传则自动探测).
 */
export function getOrCreateSpeechCard(seat_id, agent = '', label = '', icon = '', container = null) {
  const seat = String(seat_id || '');
  const existing = document.querySelector(`.tl-item.speech[data-seat="${_cssEsc(seat)}"]`);
  if (existing) return existing.querySelector('.speech-body');
  const role = seat || agent.toLowerCase().replace(/_agent$/, '').replace(/\s+/g, '_');
  const name = label || agent || role || 'Agent';
  const ic = icon || (ROLE_ICONS[role] || '');
  const roleHtml = ic
    ? `<span class="role-icon ${_cssEsc(role)}">${ic}</span>${escapeHtml(name)}`
    : `<span class="role-icon ${_cssEsc(role)}">●</span>${escapeHtml(name)}`;
  const el = document.createElement('div');
  el.className = 'tl-item speech';
  el.dataset.seat = seat;
  el.innerHTML = `
    <div class="tl-row1">
      <span class="tl-role">${roleHtml}发言</span>
    </div>
    <div class="tl-sum speech-body speech-streaming"></div>`;
  const body = el.querySelector('.speech-body');
  // 插到该 seat 的 speaking/thought 卡片之后; 无锚点时追加到容器末尾
  const root = container || document.querySelector('[data-conversation-id]') || document.getElementById('chatScroll');
  if (root) {
    const q = _cssEsc(seat);
    const anchors = root.querySelectorAll(`.tl-item.speaking[data-seat="${q}"], .thought-block[data-seat="${q}"], .tl-item.speech[data-seat="${q}"]`);
    const anchor = anchors[anchors.length - 1];
    if (anchor && anchor.parentNode) anchor.parentNode.insertBefore(el, anchor.nextSibling);
    else root.appendChild(el);
  }
  return body;
}

/** agent_speak 完整文本到达: 用 md() 一次性渲染替换打字机内容 (防重复/半截). */
export function renderFinalSpeech(seat_id, text) {
  const body = document.querySelector(`.tl-item.speech[data-seat="${_cssEsc(seat_id)}"] .speech-body`);
  if (!body) return null;
  body.classList.remove('speech-streaming');
  body.innerHTML = md(text);
  return body;
}
