"""timeline.js: updateRoleCard 去掉 rc-round2 段逻辑 — 双轮各一组卡, round 只选卡, 内容进主 summary/steps."""
from pathlib import Path

p = Path("src/advanced_trading_agent/web/static/timeline.js")
text = p.read_text(encoding="utf-8")

old = """  // v10: ROUND 2 内容写进独立段 (.rc-round2), 保留 R1 分析可读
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
  const footConf = card.querySelector('.rc-foot-conf');"""
new = """  // v10.2: 双轮各一组卡 — round 只用于选卡, 内容一律进该卡主 summary/steps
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
  const footConf = card.querySelector('.rc-foot-conf');"""
assert old in text, "updateRoleCard body not found"
text = text.replace(old, new, 1)

# 去掉 r2Box 相关行
old2 = """    // 折叠预览 (取 R1 摘要首行)
    const preview = card.querySelector('[data-preview]');
    if (preview) {
      preview.textContent = _previewOf(evidence.summary);
      _syncPreview(card);
    }
    if (r2Box && isRound2) r2Box.hidden = false;
  }"""
new2 = """    // 折叠预览 (取摘要首行)
    const preview = card.querySelector('[data-preview]');
    if (preview) {
      preview.textContent = _previewOf(evidence.summary);
      _syncPreview(card);
    }
  }"""
assert old2 in text, "r2Box ref not found"
text = text.replace(old2, new2, 1)

p.write_text(text, encoding="utf-8")
print("updateRoleCard rc-round2 logic removed")
