"""roundtable_engine.py: 重建输出排版常量 — 报告结构 + 末尾 Markdown 总结表 + 禁 Step 编号."""
from pathlib import Path

p = Path("src/advanced_trading_agent/roundtable/roundtable_engine.py")
lines = p.read_text(encoding="utf-8").split("\n")
NL = chr(92) + "n"

def find_block(name):
    start = next(i for i, l in enumerate(lines) if l.strip().startswith(name + " ="))
    end = None
    for i in range(start, len(lines)):
        if lines[i].strip() == ")":
            end = i
            break
    assert end is not None, name
    return start, end

OUTPUT = [
    "- 输出必须是一份**完整报告**, 不是步骤编号清单: 开篇 1 句结论 → ## 语义小标题分节 → 结尾单独一段立场",
    "- 禁止输出 Step 1/2/3、STEP N 等编号, 小标题用语义词 (如 ## 情绪面 / ## 资金面)",
    "- 报告末尾附一张 Markdown 总结表 (| 维度 | 数值/判断 | 依据 |) 组织关键点, 方便快速扫读",
    "- 每个小节: 先 1 句结论, 再 2-4 条要点 (每条独立一行, 用 - 开头)",
    "- 关键数字一律加粗 (**主力净流入 +2.3 亿**), ETF 代码写全 (如 513090.SH)",
    "- 段与段之间空一行, 每段不超过 3 句; 禁止一坨长文本连着写",
    "- 数据缺失就明写「数据不足」, 不要用占位数字",
]
MODERATOR = [
    "- 整合报告时用 ## 小标题分节 (依据 / 核心矛盾 / 综合判定 / 下一步)",
    "- 关键数字加粗, ETF 代码写全; 每节 2-3 句, 节与节之间空一行",
    "- 最终裁定必须输出 ModeratorOutput JSON (见 schema), 不得用 Markdown 代替",
]

def build(name, segments):
    s, e = find_block(name)
    body = ["    " + '"' + seg + NL + '"' for seg in segments[:-1]]
    body.append("    " + '"' + segments[-1] + '"')
    lines[s : e + 1] = [name + " = ("] + body + ["    )"]

build("_OUTPUT_FORMAT_STYLE", OUTPUT)
build("_MODERATOR_FORMAT_STYLE", MODERATOR)
p.write_text("\n".join(lines), encoding="utf-8")
print("engine format constants rebuilt with report+table")
