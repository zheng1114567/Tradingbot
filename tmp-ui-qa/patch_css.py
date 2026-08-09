"""app-refined.css v10.1: 角色卡横排堆叠 / 预览行 / ROUND2 段 / 报告卡瘦身 / 追问可读性 / chip 统一."""
from pathlib import Path

p = Path("src/advanced_trading_agent/web/static/app-refined.css")
text = p.read_text(encoding="utf-8")

def rep(old, new, tag):
    assert old in text, f"NOT FOUND: {tag}"
    return text.replace(old, new, 1)

# ── 1. 角色卡网格: 5 列 → 纵向堆叠 (横排全宽) ──
old = """.role-cards {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 14px;
  align-items: start; /* 展开某张卡时不拉伸其他折叠卡 */
}"""
new = """.role-cards {
  display: flex;
  flex-direction: column;
  gap: 12px;
}"""
text = rep(old, new, "role-cards grid")

# ── 2. 角色卡: 全宽横排 ──
old = """.role-card {
  display: flex;
  flex-direction: column;
  min-width: 0;
  background: var(--bg-1);
  border: 1px solid var(--line);
  border-top: 3px solid var(--ink-3);
  border-radius: var(--radius);
  overflow: hidden;
  cursor: pointer;
  transition: border-color 0.15s ease, box-shadow 0.15s ease, transform 0.15s ease;
}"""
new = """.role-card {
  display: flex;
  flex-direction: column;
  width: 100%;
  min-width: 0;
  background: var(--bg-1);
  border: 1px solid var(--line);
  border-left: 3px solid var(--ink-3);
  border-radius: var(--radius);
  overflow: hidden;
  cursor: pointer;
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}
.role-card:hover { border-color: var(--line-strong); box-shadow: var(--shadow-sm); }"""
text = rep(old, new, "role-card")

# ── 3. 座位色: border-top → border-left ──
old = """.role-card[data-seat="market"] { border-top-color: var(--seat-market); }
.role-card[data-seat="event"] { border-top-color: var(--seat-event); }
.role-card[data-seat="analysis"] { border-top-color: var(--seat-analysis); }
.role-card[data-seat="risk"] { border-top-color: var(--seat-risk); }
.role-card[data-seat="moderator"] { border-top-color: var(--seat-moderator); }"""
new = """.role-card[data-seat="market"] { border-left-color: var(--seat-market); }
.role-card[data-seat="event"] { border-left-color: var(--seat-event); }
.role-card[data-seat="analysis"] { border-left-color: var(--seat-analysis); }
.role-card[data-seat="risk"] { border-left-color: var(--seat-risk); }
.role-card[data-seat="moderator"] { border-left-color: var(--seat-moderator); }"""
text = rep(old, new, "seat colors")

# ── 4. 折叠预览行 ──
old = """.stance {
  display: inline-flex; align-items: center; gap: 3px;
  font-size: 9.5px; font-weight: 700; letter-spacing: 0.02em;
  padding: 1px 7px; border-radius: 999px;
  white-space: nowrap;
}"""
new = """.stance {
  display: inline-flex; align-items: center; gap: 3px;
  font-size: 9.5px; font-weight: 700; letter-spacing: 0.02em;
  padding: 1px 7px; border-radius: 999px;
  white-space: nowrap;
}
.role-card-preview {
  flex: 1; min-width: 0;
  font-size: 12px; color: var(--ink-2);
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  text-align: right;
}"""
text = rep(old, new, "stance + preview")

# ── 5. ROUND 2 段样式 ──
old = """.rc-tools { margin-top: 8px; }"""
new = """.rc-tools { margin-top: 8px; }
.rc-round2 {
  margin-top: 10px;
  border-top: 1px dashed var(--line-strong);
  padding-top: 10px;
}
.rc-round2-label {
  display: inline-flex; align-items: center; gap: 6px;
  font-size: 11px; font-weight: 700; letter-spacing: 0.04em;
  text-transform: uppercase; color: var(--seat-moderator);
  background: var(--green-soft);
  border-radius: 5px; padding: 2px 8px;
  margin-bottom: 8px;
}
.rc-round2-label::before { content: "↳"; }"""
text = rep(old, new, "rc-round2")

# ── 6. 报告卡瘦身 ──
old = """.verdict-card {
  background: var(--bg-1);
  border: 1px solid var(--line-strong);
  border-top: 3px solid var(--brand);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow);
  padding: 22px 24px 18px;
  margin-bottom: 22px;
}"""
new = """.verdict-card {
  background: var(--bg-1);
  border: 1px solid var(--line-strong);
  border-left: 3px solid var(--brand);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow);
  padding: 16px 20px 14px;
  margin-bottom: 20px;
}"""
text = rep(old, new, "verdict card")

old = """.verdict-head {
  display: flex; align-items: center; gap: 12px;
  padding-bottom: 14px;
  border-bottom: 1px solid var(--line-soft);
  flex-wrap: wrap;
}
.verdict-head .icon-wrap {
  width: 38px; height: 38px; flex: none;
  display: grid; place-items: center;
  font-size: 17px;
  background: linear-gradient(135deg, var(--brand-bright), var(--brand));
  color: #fff; border-radius: 10px;
}
.verdict-head h3 { font-size: 16px; margin: 0; }
.verdict-head small { font-size: 11.5px; color: var(--ink-2); }"""
new = """.verdict-head {
  display: flex; align-items: center; gap: 10px;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--line-soft);
  flex-wrap: wrap;
}
.verdict-head .icon-wrap {
  width: 32px; height: 32px; flex: none;
  display: grid; place-items: center;
  font-size: 14px;
  background: linear-gradient(135deg, var(--brand-bright), var(--brand));
  color: #fff; border-radius: 9px;
}
.verdict-head h3 { font-size: 15px; margin: 0; }
.verdict-head small { font-size: 11px; color: var(--ink-2); }"""
text = rep(old, new, "verdict head")

old = """.verdict-headline {
  font-size: 30px; font-weight: 800; line-height: 1.2;
  margin: 16px 0 14px;
  color: var(--ink-0);
}"""
new = """.verdict-headline {
  font-size: 21px; font-weight: 800; line-height: 1.25;
  margin: 12px 0 10px;
  color: var(--ink-0);
}"""
text = rep(old, new, "verdict headline")

old = """.verdict-metrics {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 10px;
  margin-bottom: 16px;
}"""
new = """.verdict-metrics {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 8px;
  margin-bottom: 12px;
}"""
text = rep(old, new, "verdict metrics grid")

old = """.verdict-metric {
  display: flex; flex-direction: column; gap: 3px;
  padding: 10px 12px;
  background: var(--bg-2);
  border: 1px solid var(--line-soft);
  border-radius: var(--radius-sm);
}
.verdict-metric .lbl { font-size: 10.5px; color: var(--ink-2); }
.verdict-metric .val { font-size: 17px; font-weight: 700; font-family: var(--font-mono); color: var(--ink-0); }"""
new = """.verdict-metric {
  display: flex; flex-direction: column; gap: 2px;
  padding: 8px 10px;
  background: var(--bg-2);
  border: 1px solid var(--line-soft);
  border-radius: var(--radius-sm);
}
.verdict-metric .lbl { font-size: 10px; color: var(--ink-2); }
.verdict-metric .val { font-size: 15px; font-weight: 700; font-family: var(--font-mono); color: var(--ink-0); }"""
text = rep(old, new, "verdict metric cell")

old = """.verdict-callout {
  margin-bottom: 12px;
  background: var(--bg-2);
  border: 1px solid var(--line-soft);
  border-left: 3px solid var(--brand);
  border-radius: var(--radius-sm);
  padding: 12px 16px;
}"""
new = """.verdict-callout {
  margin-bottom: 10px;
  background: var(--bg-2);
  border: 1px solid var(--line-soft);
  border-left: 3px solid var(--brand);
  border-radius: var(--radius-sm);
  padding: 10px 14px;
}"""
text = rep(old, new, "verdict callout")

old = """.cross-contradictions {
  margin-bottom: 12px;
  background: var(--red-soft);
  border: 1px solid rgba(158, 79, 74, 0.15);
  border-radius: var(--radius-sm);
  padding: 12px 16px;
}"""
new = """.cross-contradictions {
  margin-bottom: 10px;
  background: var(--red-soft);
  border: 1px solid rgba(158, 79, 74, 0.15);
  border-radius: var(--radius-sm);
  padding: 10px 14px;
}"""
text = rep(old, new, "cross-contradictions")

old = """.next-steps {
  margin-bottom: 12px;
  background: var(--amber-soft);
  border: 1px solid rgba(184, 144, 72, 0.18);
  border-radius: var(--radius-sm);
  padding: 12px 16px;
}"""
new = """.next-steps {
  margin-bottom: 10px;
  background: var(--amber-soft);
  border: 1px solid rgba(184, 144, 72, 0.18);
  border-radius: var(--radius-sm);
  padding: 10px 14px;
}"""
text = rep(old, new, "next-steps")

# ── 7. 追问可读性 ──
old = """.mq-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; padding: 14px 18px 16px; }
.mq-item {
  display: flex; align-items: flex-start; gap: 10px;
  padding: 10px 12px;
  background: var(--bg-2);
  border: 1px solid var(--line-soft);
  border-radius: var(--radius-sm);
}"""
new = """.mq-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; padding: 14px 18px 16px; }
.mq-item {
  display: flex; align-items: flex-start; gap: 10px;
  padding: 12px 14px;
  background: var(--bg-2);
  border: 1px solid var(--line-soft);
  border-radius: var(--radius-sm);
}"""
text = rep(old, new, "mq-item")

old = """.q-body { font-size: 12.5px; color: var(--ink-1); }"""
new = """.q-body { font-size: 13px; color: var(--ink-1); line-height: 1.65; }"""
text = rep(old, new, "q-body")

# ── 8. ETF 空卡兜底 ──
old = """.etf-card-stats { display: flex; gap: 14px; margin: 8px 0 4px; }"""
new = """.etf-card-stats { display: flex; gap: 14px; margin: 8px 0 4px; }
.etf-card-stats:empty { display: none; }"""
text = rep(old, new, "etf stats")

# ── 9. 侧栏历史 markdown 可读性 ──
old = """.sb-detail-a { font-size: 12.5px; color: var(--ink-1); }
.sb-detail-a.markdown-body p:last-child { margin-bottom: 0; }"""
new = """.sb-detail-a { font-size: 12.5px; color: var(--ink-1); line-height: 1.7; }
.sb-detail-a.markdown-body p:last-child { margin-bottom: 0; }
.sb-detail-a h1, .sb-detail-a h2, .sb-detail-a h3, .sb-detail-a h4 { font-size: 13px; margin: 0.6em 0 0.3em; }
.sb-detail-a hr { border: 0; border-top: 1px dashed var(--line-strong); margin: 10px 0; }"""
text = rep(old, new, "sb-detail-a")

# ── 10. Provider chip 统一 ──
old = """.provider-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(96px, 1fr)); gap: 8px; }
.provider-chip {
  padding: 8px 6px;
  font-size: 12px; font-weight: 600; text-align: center;
  color: var(--ink-1);
  background: var(--bg-2);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  cursor: pointer;
  transition: all 0.12s ease;
}
.provider-chip:hover { border-color: var(--line-strong); }
.provider-chip.active {
  color: var(--brand); border-color: var(--brand);
  background: var(--brand-soft-2);
}"""
new = """.provider-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(110px, 1fr)); gap: 8px; }
.provider-chip {
  display: flex; align-items: center; justify-content: center; gap: 6px;
  padding: 8px 10px;
  font-size: 12.5px; font-weight: 600;
  color: var(--ink-1);
  background: var(--bg-2);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  cursor: pointer;
  transition: all 0.12s ease;
}
.provider-chip:hover { border-color: var(--line-strong); }
.provider-chip.active {
  color: var(--brand); border-color: var(--brand);
  background: var(--brand-soft-2);
}
.provider-chip .logo {
  width: 20px; height: 20px; flex: none;
  display: grid; place-items: center;
  font-size: 10px; font-weight: 700;
  color: var(--brand);
  background: var(--brand-soft-2);
  border-radius: 6px;
}
.provider-chip .provider-name { white-space: nowrap; }
.provider-chip .check {
  width: 15px; height: 15px; flex: none;
  display: grid; place-items: center;
  font-size: 9px; font-weight: 700;
  color: #fff; background: var(--brand);
  border-radius: 50%;
}"""
text = rep(old, new, "provider chip")

p.write_text(text, encoding="utf-8")
print("app-refined.css updated")
