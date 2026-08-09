"""修复 roundtable_engine.py 的输出排版常量块 (替换损坏的多行字符串)."""
from pathlib import Path

p = Path("src/advanced_trading_agent/roundtable/roundtable_engine.py")
lines = p.read_text(encoding="utf-8").split("\n")

NL = chr(92) + "n"  # 字面量反斜杠 n

# 找到 _OUTPUT_FORMAT_STYLE 定义块的起止
start = next(i for i, l in enumerate(lines) if l.strip().startswith("_OUTPUT_FORMAT_STYLE ="))
end = None
for i in range(start, len(lines)):
    if lines[i].strip() == ")":
        end = i
        break
assert end is not None, "OUTPUT block terminator not found"

out_block = [
    "_OUTPUT_FORMAT_STYLE = (",
    '    "- 用 Markdown 排版: 每个分析维度用 **## 语义化小标题** (如 ## 情绪面 / ## 资金面), "',
    '    "不要用 Step 1/2/3 机械编号' + NL + '",',
    '    "- 标题下先给一句结论, 再列 2-4 条要点 (每条独立一行, 用 - 开头)' + NL + '",',
    '    "- 关键数字一律加粗: **主力净流入 +2.3 亿** / **分位 72**; ETF 代码写全 (如 513090.SH)' + NL + '",',
    '    "- 段与段之间空一行, 每段不超过 3 句; 禁止一坨长文本连着写' + NL + '",',
    '    "- 结尾单独一段给立场: 「立场: **WATCH**」' + NL + '",',
    '    "- 数据缺失就明写「数据不足」, 不要用占位数字"',
    ")",
]
lines[start : end + 1] = out_block

# Moderator 常量
m_start = next(i for i, l in enumerate(lines) if l.strip().startswith("_MODERATOR_FORMAT_STYLE ="))
m_end = None
for i in range(m_start, len(lines)):
    if lines[i].strip() == ")":
        m_end = i
        break
assert m_end is not None, "MODERATOR block terminator not found"

m_block = [
    "_MODERATOR_FORMAT_STYLE = (",
    '    "- 整合报告时用 ## 小标题分节 (依据 / 核心矛盾 / 综合判定 / 下一步)' + NL + '",',
    '    "- 关键数字加粗, ETF 代码写全; 每节 2-3 句, 节与节之间空一行' + NL + '",',
    '    "- 最终裁定必须输出 ModeratorOutput JSON (见 schema), 不得用 Markdown 代替"',
    ")",
]
lines[m_start : m_end + 1] = m_block

p.write_text("\n".join(lines), encoding="utf-8")
print("constants rewritten with explicit escapes")
