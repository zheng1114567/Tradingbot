"""roundtable_engine.py: 注入共享输出排版要求常量 + 组装段."""
from pathlib import Path

p = Path("src/advanced_trading_agent/roundtable/roundtable_engine.py")
text = p.read_text(encoding="utf-8")

# 1) 模块级常量
old = "logger = logging.getLogger(__name__)\n"
new = """logger = logging.getLogger(__name__)


# ── 输出排版要求 (v1.7.0, 2026-08-12): 让 agent 输出更清晰可读 ─────────
# 参与者在 _compose_system_message 的「你要输出」之后注入; Moderator 用专属版。
_OUTPUT_FORMAT_STYLE = (
    "- 用 Markdown 排版: 每个分析维度用 **## 语义化小标题** (如 ## 情绪面 / ## 资金面), "
    "不要用 Step 1/2/3 机械编号\n"
    "- 标题下先给一句结论, 再列 2-4 条要点 (每条独立一行, 用 - 开头)\n"
    "- 关键数字一律加粗: **主力净流入 +2.3 亿** / **分位 72**; ETF 代码写全 (如 513090.SH)\n"
    "- 段与段之间空一行, 每段不超过 3 句; 禁止一坨长文本连着写\n"
    "- 结尾单独一段给立场: 「立场: **WATCH**」\n"
    "- 数据缺失就明写「数据不足」, 不要用占位数字"
)

_MODERATOR_FORMAT_STYLE = (
    "- 整合报告时用 ## 小标题分节 (依据 / 核心矛盾 / 综合判定 / 下一步)\n"
    "- 关键数字加粗, ETF 代码写全; 每节 2-3 句, 节与节之间空一行\n"
    "- 最终裁定必须输出 ModeratorOutput JSON (见 schema), 不得用 Markdown 代替"
)
"""
assert old in text, "logger anchor"
text = text.replace(old, new, 1)

# 2) 组装注入
old = (
    '            "## 你要输出",\n'
    '            skill.output_contract,\n'
    '            "",\n'
    '            "## 硬边界（违反必拒答）",'
)
new = (
    '            "## 你要输出",\n'
    '            skill.output_contract,\n'
    '            "",\n'
    '            "## 输出排版要求 (必守, 影响可读性)",\n'
    '            _MODERATOR_FORMAT_STYLE if is_moderator else _OUTPUT_FORMAT_STYLE,\n'
    '            "",\n'
    '            "## 硬边界（违反必拒答）",'
)
assert old in text, "compose anchor"
text = text.replace(old, new, 1)

p.write_text(text, encoding="utf-8")
print("roundtable_engine.py updated")
