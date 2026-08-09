"""skills: respond_template 去掉尾逗号 → 相邻字符串拼接 (单 str)."""
from pathlib import Path

BASE = Path("src/advanced_trading_agent/roundtable/skills")

for fname in ["market.py", "event.py", "analysis.py", "risk.py"]:
    p = BASE / fname
    lines = p.read_text(encoding="utf-8").split("\n")
    start = next(i for i, l in enumerate(lines) if "respond_template=(" in l)
    end = None
    for i in range(start, len(lines)):
        if lines[i].strip() == "),":
            end = i
            break
    assert end is not None, fname
    # 去掉块内每行的尾逗号 (除了最后一行的闭合)
    fixed = []
    for i in range(start + 1, end):
        l = lines[i]
        if l.rstrip().endswith('",'):
            l = l.rstrip()[:-1]  # 去掉末尾逗号
        fixed.append(l)
    lines[start + 1 : end] = fixed
    p.write_text("\n".join(lines), encoding="utf-8")
    print(f"{fname} fixed")
