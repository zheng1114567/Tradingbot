// src/advanced_trading_agent/web/static/timeline.js
// Deep thinking timeline + VERDICT climax card + final reply callouts.

import { md, escapeHtml } from './utils.js';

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

// 工具调用日志 (2026-08-08): 可折叠, 只显示工具名 + 成功/失败, 不展开参数。
export function renderToolActivity({ agent, calls = [], ts }) {
  const name = ROLE_NAMES[agent] || agent || 'Agent';
  const items = calls
    .map(c => {
      const ok = c.ok !== false;
      return `<li class="tool-item ${ok ? 'ok' : 'err'}"><span class="tool-mark">${ok ? '✓' : '✕'}</span>${escapeHtml(c.tool || '?')}</li>`;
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
          ${votes.recommend ? `<div class="vote-bar recommend" style="flex:${votes.recommend}">${votes.recommend}</div>` : ''}
          ${votes.watch ? `<div class="vote-bar watch" style="flex:${votes.watch}">${votes.watch}</div>` : ''}
          ${votes.neutral ? `<div class="vote-bar neutral" style="flex:${votes.neutral}">${votes.neutral}</div>` : ''}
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
    <article class="final-reply">
      <header class="final-head">
        <span class="icon-wrap">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8v.5z"/></svg>
        </span>
        <span>钱盾 · 助手回复</span>
      </header>
      ${callouts.join('')}
    </article>`;
}
