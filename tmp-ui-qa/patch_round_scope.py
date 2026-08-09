"""timeline.js: updateRoleCard / setRoleCardState 加轮次作用域 (支持双轮新卡片)."""
from pathlib import Path

p = Path("src/advanced_trading_agent/web/static/timeline.js")
text = p.read_text(encoding="utf-8")

# 1) updateRoleCard: 按 evidence.round 作用域查询
old = """export function updateRoleCard(seat, evidence = {}) {
  const card = document.querySelector(`.role-card[data-seat="${CSS.escape(seat)}"]`);
  if (!card) return false;"""
new = """export function updateRoleCard(seat, evidence = {}) {
  // v10.2: 双轮各一组卡片 — 按轮次作用域查询 (R2 内容更新 R2 的卡, 不动 R1)
  const qRound = Number(evidence.round) || 1;
  const card = document.querySelector(`.role-card[data-seat="${CSS.escape(seat)}"][data-round="${qRound}"]`)
    || document.querySelector(`.role-card[data-seat="${CSS.escape(seat)}"]`);
  if (!card) return false;"""
assert old in text, "updateRoleCard head not found"
text = text.replace(old, new, 1)

# 2) setRoleCardState: 加 round 参数
old = """export function setRoleCardState(seat, status = 'waiting', extra = '') {
  const card = document.querySelector(`.role-card[data-seat="${CSS.escape(seat)}"]`);
  if (!card) return false;"""
new = """export function setRoleCardState(seat, status = 'waiting', extra = '', round = 1) {
  const card = document.querySelector(`.role-card[data-seat="${CSS.escape(seat)}"][data-round="${round}"]`)
    || document.querySelector(`.role-card[data-seat="${CSS.escape(seat)}"]`);
  if (!card) return false;"""
assert old in text, "setRoleCardState head not found"
text = text.replace(old, new, 1)

# 3) toggleRoleCard 也加轮次作用域 (点击时)
old = """export function toggleRoleCard(seat) {
  const card = document.querySelector(`.role-card[data-seat="${CSS.escape(seat)}"]`);
  if (!card) return false;
  const expanded = card.dataset.expanded === 'true';"""
new = """export function toggleRoleCard(seat) {
  const card = document.querySelector(`.role-card[data-seat="${CSS.escape(seat)}"]`);
  if (!card) return false;
  const expanded = card.dataset.expanded === 'true';"""
# 保持原样 (点击用最近匹配即可)

p.write_text(text, encoding="utf-8")
print("timeline round scoping added")
