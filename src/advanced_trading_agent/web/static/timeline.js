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

// 2026-08-11 (D8): 证据来源友好名 — ev_xxx ID 命中则显示中文, 其余保持原样
// (保留证据可追溯性, 不做过滤删除)。
const EVIDENCE_SOURCE_LABELS = {
  ev_roundtable_dialogue: '圆桌对话记录',
};

// ── think-card 5 角色卡 (2026-08-08) ─────────────────────────────────

const STANCE_STYLES_RC = {
  RECOMMEND: { bg: 'var(--green-soft)', color: 'var(--green)', mark: '▲', label: 'RECOMMEND' },
  WATCH:     { bg: 'var(--amber-soft)', color: 'var(--amber)', mark: '●', label: 'WATCH' },
  REJECT:    { bg: 'var(--red-soft)',   color: 'var(--red)',   mark: '▼', label: 'REJECT' },
  NEUTRAL:   { bg: 'var(--bg-3)',       color: 'var(--ink-2)', mark: '—', label: 'NEUTRAL' },
  DOWNGRADE: { bg: 'var(--red-soft)',   color: 'var(--red)',   mark: '↓', label: 'DOWNGRADE' },
  VETO:      { bg: 'var(--red-soft)',   color: 'var(--red)',   mark: '✕', label: 'VETO' },
};

/**
 * 渲染 5 张角色卡（默认全部折叠）
 * @param {{role: string, stance?: string}[]} agents
 */
export function renderRoleCards(agents = []) {
  // 2026-08-08: 后端 conversation_started 的 agents 可能为空数组 —
  // 兜底渲染 5 张标准角色卡, 保证卡片始终存在 (流式输出 + 最终折叠都需要它)。
  const list = (Array.isArray(agents) && agents.length > 0)
    ? agents
    : [{ role: 'market' }, { role: 'event' }, { role: 'analysis' }, { role: 'risk' }, { role: 'moderator' }];
  const cards = list.map((a) => {
    const seat = a.role || '';
    const icon = ROLE_ICONS[seat] || '';
    const name = ROLE_NAMES[seat] || seat || 'Agent';
    const stance = (a.stance || 'NEUTRAL').toUpperCase();
    const s = STANCE_STYLES_RC[stance] || STANCE_STYLES_RC.NEUTRAL;
    const round = a.round || 1;
    return `
      <article class="role-card" data-seat="${escapeHtml(seat)}" data-expanded="false">
        <div class="role-card-head">
          <span class="role-icon ${escapeHtml(seat)}">${icon}</span>
          <span class="role-card-name">${escapeHtml(name)}</span>
          <span class="stance ${stance.toLowerCase()}" style="background:${s.bg};color:${s.color}">${s.mark} ${s.label}</span>
          <span class="role-card-state">
            <span class="round-tag">${round === 1 ? '1st' : (round === 2 ? '2nd' : round)}</span>
            <span class="role-card-status-text">等待输入</span>
            <span class="role-card-chevron">▸</span>
          </span>
        </div>
        <div class="role-card-body">
          <div class="role-card-summary"></div>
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
  }).join('');
  return `<div class="role-cards">${cards}</div>`;
}

/**
 * 局部更新某角色卡的完整报告（不重渲染整个 card，保持折叠态）
 * @param {string} seat
 * @param {{stance?: string, summary?: string, sources?: string[], conf?: number, ts?: string, round?: number}} evidence
 */
export function updateRoleCard(seat, evidence = {}) {
  const card = document.querySelector(`.role-card[data-seat="${CSS.escape(seat)}"]`);
  if (!card) return false;

  const meta = card.querySelector('.role-card-meta');
  const sourcesEl = card.querySelector('.role-card-sources');
  const confWrap = card.querySelector('.role-card-confidence');
  const tsEl = card.querySelector('.role-card-ts');

  // 立场
  if (evidence.stance) {
    const stanceEl = card.querySelector('.stance');
    const key = evidence.stance.toUpperCase();
    const s = STANCE_STYLES_RC[key] || STANCE_STYLES_RC.NEUTRAL;
    stanceEl.className = `stance ${key.toLowerCase()}`;
    stanceEl.style.background = s.bg;
    stanceEl.style.color = s.color;
    stanceEl.textContent = `${s.mark} ${s.label}`;
  }

  // Round
  if (evidence.round) {
    const tag = card.querySelector('.round-tag');
    tag.textContent = evidence.round === 1 ? '1st' : (evidence.round === 2 ? '2nd' : evidence.round);
  }

  // 完整报告
  const summaryEl = card.querySelector('.role-card-summary');
  if (evidence.summary != null) {
    summaryEl.innerHTML = md(evidence.summary);
  }

  // sources
  if (Array.isArray(evidence.sources) && evidence.sources.length > 0) {
    sourcesEl.innerHTML = evidence.sources
      .map(s => `<span class="tl-source">${escapeHtml(EVIDENCE_SOURCE_LABELS[String(s)] || String(s))}</span>`)
      .join('');
  }

  // 置信度
  const confNum = card.querySelector('.role-card-conf-num');
  const confBar = card.querySelector('.conf-bar');
  if (typeof evidence.conf === 'number') {
    confWrap.hidden = false;
    confNum.textContent = evidence.conf.toFixed(2);
    confBar.style.setProperty('--c', evidence.conf);
  }

  // 时间戳 (后端 ts 为带时区 ISO 串 → new Date 解析并转本地时区 HH:MM:SS; 解析失败留空)
  if (evidence.ts) {
    const d = new Date(evidence.ts);
    if (!isNaN(d.getTime())) tsEl.textContent = formatTime(d, { seconds: true });
    else tsEl.textContent = '';
  }

  // meta 可见性统一 (2026-08-11 D8): 任一字段有内容即显示 — 修复"只有 ts 时
  // meta 仍 hidden"/纯空壳 div 的分支遗漏。须在全部字段分支之后计算。
  meta.hidden = !(sourcesEl.children.length || !confWrap.hidden || tsEl.textContent);

  return true;
}

/**
 * 设置角色卡的状态文字 + 颜色
 * @param {string} seat
 * @param {'waiting'|'speaking'|'done'} status
 * @param {string} [extra]  状态文字附加内容（如追问文字）
 */
export function setRoleCardState(seat, status = 'waiting', extra = '') {
  const card = document.querySelector(`.role-card[data-seat="${CSS.escape(seat)}"]`);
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
export function toggleRoleCard(seat) {
  const card = document.querySelector(`.role-card[data-seat="${CSS.escape(seat)}"]`);
  if (!card) return false;
  const expanded = card.dataset.expanded === 'true';
  card.dataset.expanded = expanded ? 'false' : 'true';
  return !expanded;
}

/** 绑定整张卡片点击 → 切换展开（在 main.js 渲染后调用一次） */
export function bindRoleCardClicks(container = document) {
  container.addEventListener('click', (e) => {
    const card = e.target.closest('.role-card');
    if (!card) return;
    toggleRoleCard(card.dataset.seat);
  });
}

/** 收拢容器内全部角色卡 (流式全部跑完 → 折叠成概览)。 */
export function collapseAllRoleCards(container = document) {
  const cards = container.querySelectorAll('.role-card');
  cards.forEach((card) => { card.dataset.expanded = 'false'; });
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

export function renderRoundDivider(round) {
  const label = round === 1 ? '独立报告' : round === 2 ? 'Moderator 追问' : `Round ${round}`;
  return `<div class="round-divider" data-round="${round}"><span class="badge">ROUND ${round} · ${label}</span></div>`;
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

// 工具调用日志 (2026-08-08): 可折叠, 只显示工具名 + 状态 (发起/成功/失败),
// 不展开参数。status: 'call' (LLM 发起 function call) | 'ok' | 'error'。
export function renderToolActivity({ agent, calls = [], ts }) {
  const name = ROLE_NAMES[agent] || agent || 'Agent';
  const items = calls
    .map(c => {
      const st = c.status || (c.ok === false ? 'error' : 'ok');
      const mark = st === 'ok' ? '✓' : st === 'error' ? '✕' : '⚡';
      const label = st === 'ok' ? '成功' : st === 'error' ? '失败' : '发起';
      return `<li class="tool-item ${st}"><span class="tool-mark">${mark}</span>${escapeHtml(c.tool || '?')}<span class="tool-status">${label}</span></li>`;
    })
    .join('');
  return `
    <details class="tool-activity" data-role="${agent || ''}">
      <summary>
        <span class="tl-role"><span class="role-icon ${agent || 'unknown'}">${ROLE_ICONS[agent] || ''}</span>${name}</span>
        <span class="tool-count">工具调用 ${calls.length} 次</span>
        <span class="tl-time">${ts || ''}</span>
      </summary>
      <ul class="tool-list">${items || '<li class="tool-item">—</li>'}</ul>
    </details>`;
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

export function renderVerdictCard({ decision, pressure, confidence, votes = {}, sources = [], reasoning }) {
  const arrow = pressure === 'upgrade' ? '↑' : pressure === 'downgrade' ? '↓' : '→';
  const arrowColor = pressure === 'upgrade' ? 'var(--green)' : pressure === 'downgrade' ? 'var(--red)' : 'var(--ink-2)';
  const sourcesHtml = sources.map(s =>
    `<span class="src ${s.up ? 'up' : 'down'}">${escapeHtml(s.text)}</span>`
  ).join('');
  const total = (votes.recommend || 0) + (votes.watch || 0) + (votes.neutral || 0);
  const tallies = total > 0 ? `${votes.recommend || 0} REC · ${votes.watch || 0} WAT · ${votes.neutral || 0} NEU` : '';
  return `
    <article class="verdict-card">
      <header class="verdict-head">
        <div class="icon-wrap">🎯</div>
        <div>
          <h3 style="margin-bottom:2px">圆桌裁定</h3>
          <div style="font-size:11px;color:var(--ink-3);font-family:ui-monospace,monospace">Moderator final</div>
        </div>
        <span class="badge-large">▲ ${decision}</span>
      </header>
      <div class="vote-tally">
        <span class="label">投票</span>
        <div class="vote-bars">
          ${votes.recommend ? `<div class="vote-tally-bar recommend" style="flex:${votes.recommend}">${votes.recommend}</div>` : ''}
          ${votes.watch ? `<div class="vote-tally-bar watch" style="flex:${votes.watch}">${votes.watch}</div>` : ''}
          ${votes.neutral ? `<div class="vote-tally-bar neutral" style="flex:${votes.neutral}">${votes.neutral}</div>` : ''}
        </div>
        <span style="font-family:ui-monospace,monospace;font-size:11px;color:var(--ink-2);font-variant-numeric:tabular-nums">${tallies}</span>
      </div>
      <div class="verdict-row">
        <span class="lbl">置信度</span>
        <div class="gauge"><div class="fill" style="width:${(confidence || 0) * 100}%"></div></div>
        <span class="val">${(confidence || 0).toFixed(2)}</span>
      </div>
      <div class="verdict-callout">
        <div class="head">Moderator 推理</div>
        <div>${md(reasoning)}</div>
      </div>
      <div class="pressure-row">
        <span class="arrow-up" style="color:${arrowColor}">${arrow}</span>
        <strong style="color:var(--ink-1)">${pressure || 'neutral'}</strong>
        <span class="src-list">${sourcesHtml}</span>
      </div>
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

export function renderFinalReply({ summary, recommendations, risk_warnings, action_items }) {
  const callouts = [];
  if (summary) callouts.push(renderCallout('point', '关键观点', summary,
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2l3 7h7l-5.5 4.5L18 22l-6-4.5L6 22l1.5-8.5L2 9h7z"/></svg>'));
  if (risk_warnings) callouts.push(renderCallout('warn', '风险提示', risk_warnings,
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M10.3 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.7 3.86a2 2 0 0 0-3.4 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12" y2="17.01"/></svg>'));
  if (action_items) callouts.push(renderCallout('action', '行动建议', action_items,
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg>'));
  return `
    <article class="final-reply assistant-message">
      <header class="final-head">
        <span class="icon-wrap">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8v.5z"/></svg>
        </span>
        <span>钱盾 · 助手回复</span>
      </header>
      ${callouts.join('')}
    </article>`;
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
      <div class="etf-card-stats">
        ${latestPrice != null ? `<div class="stat"><span class="lbl">现价</span><span class="val">${Number(latestPrice).toFixed(3)}</span></div>` : ''}
        ${changePct != null ? `<div class="stat"><span class="lbl">涨跌幅</span>${_pct(changePct)}</div>` : ''}
        ${premium != null ? `<div class="stat"><span class="lbl">溢价率</span><span class="val ${premium > 0.01 ? 'warn' : ''}">${(Number(premium) * 100).toFixed(2)}%</span></div>` : ''}
      </div>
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
    : `<span class="role-icon ${_cssEsc(role)}">${escapeHtml(name)}</span>`;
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
