"""utils.js: md() 加 ETF 代码内联 chip (步骤 12.5)."""
from pathlib import Path

p = Path("src/advanced_trading_agent/web/static/utils.js")
text = p.read_text(encoding="utf-8")

anchor = "  // 13) 还原代码块"
assert anchor in text, "step 13 anchor not found"
inject = (
    "\n  // 12.5) ETF 代码内联高亮 (513090.SH → chip; 在代码块还原前, 避免误伤 <pre>)\n"
    "  s = s.replace(/\\b(\\d{6}\\.(?:SZ|SH))\\b/g, '<span class=\"etf-code-chip\">$1</span>');\n"
)
text = text.replace(anchor, inject + anchor, 1)
p.write_text(text, encoding="utf-8")
print("md etf chip added")
