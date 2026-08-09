"""timeline.js: parseSummaryToSteps 去 STEP 前缀 + 支持语义化标题分节."""
from pathlib import Path

p = Path("src/advanced_trading_agent/web/static/timeline.js")
text = p.read_text(encoding="utf-8")

old_start = "  const matchStepLine = (line) => {"
old_end = "  };"
si = text.find(old_start)
ei = text.find(old_end, si)
assert si != -1 and ei != -1, "matchStepLine block not found"
ei += len(old_end)

new_block = '''  const matchStepLine = (line) => {
    const clean = normalizeMarkerLine(line);
    // 1) 显式 "STEP N (label): rest" / "STEP N · label" — 只取语义标签, 不加 STEP 前缀
    let m = clean.match(/^(?:#{1,4}\\s*)?(?:\\*\\*)?\\s*STEP\\s*\\d+\\s*(?:[\\(（]([^\\)）\\n]+)[\\)）])?\\s*(?:(?:[:：·\\.]|[\\-–—])\\s*(.*?))?\\s*(?:\\*\\*)?\\s*$/i);
    if (m) {
      const parenLabel = (m[1] || '').trim();
      const rest = (m[2] || '').replace(/\\*+$/, '').trim();
      if (parenLabel) return { label: parenLabel, firstBody: rest };
      if (!rest) return { label: '推理', firstBody: '' };
      const labelBody = rest.match(/^([^:：]{1,18})\\s*[:：]\\s*(.+)$/);
      if (labelBody) return { label: labelBody[1].trim(), firstBody: labelBody[2].trim() };
      const isBodyLike = rest.length > 18 || /[，,；;。]|→|=|>|<|%|\\[ev_/i.test(rest);
      return isBodyLike ? { label: '推理', firstBody: rest } : { label: rest, firstBody: '' };
    }
    // 2) 编号标题 "### 1. 流动性" → 流动性
    m = clean.match(/^#{1,4}\\s*(\\d+)[\\.、]\\s*(.+?)\\s*$/);
    if (m) return { label: m[2].trim(), firstBody: '' };
    // 3) 语义化标题 "## 流动性" / "## 情绪面" (v10.1: 报告用语义小标题分节)
    m = clean.match(/^#{1,4}\\s+([^#\\n]{1,24}?)\\s*$/);
    if (m) return { label: m[1].trim(), firstBody: '' };
    return null;
  };'''

text = text[:si] + new_block + text[ei:]

# 标签不再加 STEP 前缀
old_label = "      label: `STEP ${s.num} · ${s.label}`,\n      body: body ? md(body) : '',"
new_label = "      label: s.label,\n      body: body ? md(body) : '',"
assert old_label in text, "label line not found"
text = text.replace(old_label, new_label, 1)

p.write_text(text, encoding="utf-8")
print("parseSummaryToSteps updated")
