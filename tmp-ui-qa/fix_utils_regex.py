"""Fix the broken multi-line regex literal in utils.js (v9.0 table feature)."""
from pathlib import Path

p = Path("src/advanced_trading_agent/web/static/utils.js")
lines = p.read_text(encoding="utf-8").split("\n")

# 定位 "  // 7) 表格" 块
start = next(i for i, l in enumerate(lines) if "// 7)" in l)
end = None
for i in range(start, min(start + 12, len(lines))):
    if lines[i].strip() == "});":
        end = i
        break
assert end is not None, "table block not found"

# 目标: 单行正则 (JS 正则字面量不能跨行)
fixed_lines = [
    "  // 7) 表格",
    "  s = s.replace(/(\\|[^\\n]*\\|)\\n\\|(?:[-:\\s]+\\|)+\\n([\\s\\S]*?)(?=\\n\\n|$)/g, (_, headerLine, bodyBlock) => {",
    "    const html = _renderTable(`${headerLine}\\n${bodyBlock.replace(/^[\\s\\S]*?\\n\\|/, '|')}`);",
    "    if (!html) return _;",
    "    return `\\n${html}\\n`;",
    "  });",
]
lines[start : end + 1] = fixed_lines
p.write_text("\n".join(lines), encoding="utf-8")
print(f"rewrote lines {start+1}..{end+1}")
