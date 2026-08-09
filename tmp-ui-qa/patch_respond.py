"""skills: respond_template 改成报告+表格输出."""
from pathlib import Path

BASE = Path("src/advanced_trading_agent/roundtable/skills")
NL = chr(92) + "n"

def patch(fname, role):
    p = BASE / fname
    lines = p.read_text(encoding="utf-8").split("\n")
    start = next(i for i, l in enumerate(lines) if "respond_template=(" in l)
    end = None
    for i in range(start, len(lines)):
        if lines[i].strip() == "),":
            end = i
            break
    assert end is not None, f"{fname}"
    body = [
        f'"## {role} 第二轮回应 (输出一份简短报告, 不是步骤清单)"' + NL + '"',
        '"对 Moderator 的提问, 按「输出排版要求」输出一份简短回应报告:"' + NL + '"',
        '"- 先 1 句结论 (是否修正立场)"' + NL + '"',
        '"- 用 1 张 Markdown 表格回应提问点: | 提问点 | 你的数据/依据 | 是否修正 |"' + NL + '"',
        '"- 结尾: 立场: **WATCH/EXCLUDE/... 不变或修正**"' + NL + '"',
        '"回应必须基于具体数字, 禁止"我感觉/可能吧"等模糊措辞; 数据缺失明说「数据不足」。',
    ]
    lines[start : end + 1] = ["    respond_template=("] + ["        " + b for b in body] + ["    ),"]
    p.write_text("\n".join(lines), encoding="utf-8")
    print(f"{fname} respond updated")

patch("market.py", "Market Agent")
patch("event.py", "Event Agent")
patch("analysis.py", "Analysis Agent")
patch("risk.py", "Risk Agent")
print("done")
