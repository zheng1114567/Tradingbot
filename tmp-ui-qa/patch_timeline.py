"""timeline.js 改造: updateRoleCard (R1/R2 分段 + 预览) / toggle / collapse / 工具卡 / 轮次标签 / ETF 空卡."""
from pathlib import Path

p = Path("src/advanced_trading_agent/web/static/timeline.js")
text = p.read_text(encoding="utf-8")

# ── 1. updateRoleCard 整体替换 ──
start = text.find("export function updateRoleCard")
end = text.find("\n}\n", start)
assert start != -1 and end != -1, "updateRoleCard not found"
end = end + 3  # 包含闭合 }

new_update = '''export function updateRoleCard(seat, evidence = {}) {
  const card = document.querySelector(`.role-card[data-seat="${CSS.escape(seat)}"]`);
  if (!card) return false;

  // v10: ROUND 2 内容写进独立段 (.rc-round2), 保留 R1 分析可读
  const round = Number(evidence.round) || Number(card.dataset.round) || 1;
  const isRound2 = round >= 2;
  card.dataset.round = String(round);

  const meta = card.querySelector('.role-card-meta');
  const sourcesEl = card.querySelector('.role-card-sources');
  const confWrap = card.querySelector('.role-card-confidence');
  const tsEl = card.querySelector('.role-card-ts');
  // 目标段: R2 写 .rc-round2-*, 否则写主段
  const summaryEl = card.querySelector(isRound2 ? '.rc-round2-summary' : '.role-card-summary');
  const stepsEl = card.querySelector(isRound2 ? '.rc-round2-steps' : '.rc-steps');
  const r2Box = card.querySelector('.rc-round2');
  const toolsEl = isRound2 ? null : card.querySelector('.rc-tools');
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
      summaryEl.innerHTML = md(evidence.summary);
      summaryEl.hidden = steps.length > 0;
    }
    if (stepsEl) {
      stepsEl.hidden = steps.length === 0;
      stepsEl.innerHTML = steps.length === 0
        ? '<div class="rc-step"><div class="rc-step-body">暂无推理</div></div>'
        : steps.map(s => `<div class="rc-step"><div class="rc-step-label">${escapeHtml(s.label)}</div><div class="rc-step-body">${s.body}</div></div>`).join('');
    }
    // 折叠预览 (取 R1 摘要首行)
    const preview = card.querySelector('[data-preview]');
    if (preview) {
      preview.textContent = _previewOf(evidence.summary);
      _syncPreview(card);
    }
    if (r2Box && isRound2) r2Box.hidden = false;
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
}'''

text = text[:start] + new_update + text[end:]

# ── 2. toggleRoleCard: 预览同步 ──
old_toggle = '''export function toggleRoleCard(seat) {
  const card = document.querySelector(`.role-card[data-seat="${CSS.escape(seat)}"]`);
  if (!card) return false;
  const expanded = card.dataset.expanded === 'true';
  card.dataset.expanded = expanded ? 'false' : 'true';
  card.classList.toggle('collapsed', expanded);
  return !expanded;
}'''
new_toggle = '''export function toggleRoleCard(seat) {
  const card = document.querySelector(`.role-card[data-seat="${CSS.escape(seat)}"]`);
  if (!card) return false;
  const expanded = card.dataset.expanded === 'true';
  card.dataset.expanded = expanded ? 'false' : 'true';
  card.classList.toggle('collapsed', expanded);
  _syncPreview(card);
  return !expanded;
}'''
assert old_toggle in text, "toggleRoleCard not found"
text = text.replace(old_toggle, new_toggle)

# ── 3. collapseAllRoleCards: 预览同步 ──
old_collapse = '''export function collapseAllRoleCards(container = document) {
  const cards = container.querySelectorAll('.role-card');
  cards.forEach((card) => {
    card.dataset.expanded = 'false';
    card.classList.add('collapsed');
  });
}'''
new_collapse = '''export function collapseAllRoleCards(container = document) {
  const cards = container.querySelectorAll('.role-card');
  cards.forEach((card) => {
    card.dataset.expanded = 'false';
    card.classList.add('collapsed');
    _syncPreview(card);
  });
}'''
assert old_collapse in text, "collapseAllRoleCards not found"
text = text.replace(old_collapse, new_collapse)

# ── 4. renderRoundDivider: 轮次标签 ──
old_label = "const label = round === 1 ? '独立报告' : round === 2 ? '回应追问 + 修正' : `Round ${round}`;"
new_label = "const label = round === 1 ? '各席位独立研判' : round === 2 ? '回应追问 · 立场修正' : `Round ${round}`;"
assert old_label in text, "round divider label not found"
text = text.replace(old_label, new_label)

# ── 5. renderToolActivity: 默认展开 ──
old_details = '<details class="tool-activity" data-role="${agent || \'\'}">'
new_details = '<details class="tool-activity" data-role="${agent || \'\'}" open>'
assert old_details in text, "tool-activity details not found"
text = text.replace(old_details, new_details)

p.write_text(text, encoding="utf-8")
print("timeline.js updated")
