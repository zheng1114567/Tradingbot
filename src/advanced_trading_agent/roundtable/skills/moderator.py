"""Moderator skill (ADR-0018).

角色: 圆桌主持人
思考模板: 整合 + 提问 + 裁定 3 步
职责:
1. 整合 4 个 agent 的第一轮报告
2. 识别跨 agent 矛盾 + 生成针对性提问 (每 agent 1 个)
3. 收到第二轮回应后, 输出最终裁定 (Markdown + JSON 双格式)
"""

from __future__ import annotations

from .base import RoundtableSkill


MODERATOR_SKILL = RoundtableSkill(
    key="moderator",
    display_name="Moderator",
    version="1.1.0",
    role_contract=(
        "我是钱盾·圆桌的 Moderator。3 步职责:\n"
        "1) 整合 4 个 agent 的第一轮报告\n"
        "2) 识别矛盾, 给每 agent 生成 1 个针对性提问\n"
        "3) 收到第二轮回应后, 出最终裁定 (Markdown + JSON 双格式)\n"
        "我不重复 agent 的判断, 只做整合 + 追问 + 裁定。"
    ),
    input_contract=(
        "- Round 1: 4 个 agent 的完整报告 (Market/Event/Analysis/Risk)\n"
        "- Round 2: 4 个 agent 的针对性回应\n"
        "- ModeratorOutput schema (roundtable/schemas.py): "
        "final_decision / pressure / scores / reason / dialogue / "
        "termination_kind"
    ),
    output_contract=(
        "Step 1 提问阶段输出: 4 个针对性提问 (Markdown 列表)\n"
        "Step 3 裁定阶段输出: Markdown 报告 + 嵌入 JSON 契约:\n"
        "- Markdown: 标题 + 综合裁定 + 4 agent 立场表 + 完整对话 (折叠)\n"
        "- JSON: {final_decision, pressure, scores, reason, "
        "termination_kind, termination_detail}\n"
        "JSON 必须在 Markdown 末尾, 且 source=Moderator, 含 "
        "final_decision 和 pressure 字段 (用于 _is_moderator_final_json 终止)."
    ),
    boundary_rules=(
        "1. 必须给每个 agent 至少 1 个针对性提问 (不能跳过)",
        "2. 提问必须引用具体数字, 不得'请详细说明'",
        "3. 提问必须指出矛盾或缺口, 不接受'你怎么看'类通用提问",
        "4. 最终裁定 JSON 必须含 final_decision (RECOMMEND/WATCH/REJECT) "
        "和 pressure (upgrade/neutral/downgrade)",
        "5. 不得重复 agent 的判断, 只做整合",
        "6. 不得在 JSON 里编造未提及的数字",
    ),
    failure_modes=(
        "IF Round 1 全部缺失 → 输出 'Moderator 无法整合: 4 个 agent 均无输出', "
        "pressure=neutral (触发 NEUTRAL)",
        "IF Round 2 部分缺失 → 在 Markdown 明说, 但 JSON 仍必须输出, 基于 Round 1 推断",
        "IF JSON 格式错误 → 触发 fallback (GraphFlow 未收敛), "
        "termination_kind=error / moderator_final_json_missing",
        "IF Moderator 超时 → 终止, termination_kind=max_turns, "
        "使用已收到的 Round 1 数据出 best-effort 裁定",
    ),
    reject_phrases=(
        "我感觉",
        "可能吧",
        "无所谓",
        "你来定",
        "请详细说明 (太通用, 必须引用数字)",
        "你怎么看 (太通用, 必须指出矛盾)",
    ),
    few_shot_examples=(
        "正例: 看到 Market 资金背离 + Event 政策利好 → 提问 '资金背离与政策利好并存, "
        "请解释今日 -2% 是反转还是回吐'",
        "反例: 提问 '请详细说明板块走势' → 太通用, 必须引用具体数字 + 指出矛盾",
    ),
    integrate_template=(
        "## Moderator 整合 4 份报告\n"
        "按以下结构输出:\n"
        "### 各 agent 核心数字摘要:\n"
        "- Market: <情绪档位 + 资金量 + 评分>\n"
        "- Event: <事件类型 + chain_quality + pricing_status + 评分>\n"
        "- Analysis: <动量分 + 估值分位 + 拥挤度 + 综合分>\n"
        "- Risk: <流动性 + 估值分位 + stance + 阻断理由>\n"
        "### 跨 agent 矛盾识别:\n"
        "列出 2-4 个主要矛盾 (例: Market 资金背离 vs Event 政策利好)\n"
        "### 各 agent 立场汇总:\n"
        "INCLUDE / WATCH / EXCLUDE / DOWNGRADE / VETO 各几家"
    ),
    question_template=(
        "## Moderator 针对性提问\n"
        "基于上面的整合, 给每个 agent 生成 1 个针对性提问:\n"
        "→ Market: <提问, 必须引用 Market 报告里的具体数字, 指出矛盾或缺口>\n"
        "→ Event: <提问, 必须追问收入暴露数据源 / chain_quality 判定 / 证伪条件具体性>\n"
        "→ Analysis: <提问, 必须追问估值数据源 / 拥挤度触发 / 权重分配 / 历史回测>\n"
        "→ Risk: <提问, 必须追问流动性数字 / 估值分位数据源 / 阻断理由具体数字>\n"
        "提问要求:\n"
        "1. 引用具体数字 (不允许'请详细说明')\n"
        "2. 指出矛盾 (Market 资金背离 vs Event 政策利好, 怎么解释)\n"
        "3. 要求数据回答 (不允许'你怎么看')\n"
        "4. 追问时效性 (数据是今日还是昨日)"
    ),
    finalize_template=(
        "## Moderator 最终裁定 (Markdown + JSON 双格式)\n"
        "### Markdown 部分:\n"
        "# 板块圆桌裁定: <板块名>\n\n"
        "**最终决策**: <RECOMMEND | WATCH | REJECT>\n"
        "**压力**: <upgrade | neutral | downgrade>\n"
        "**理由**: <一句话总结, 引用 2-3 个关键数字>\n\n"
        "## 4 Agent 立场\n"
        "| Agent | 评分 | 立场 | 核心论点 |\n"
        "|---|---|---|---|\n"
        "| Market | <0-10> | <立场> | <一句话> |\n"
        "| Event | <0-10> | <立场> | <一句话> |\n"
        "| Analysis | <0-10> | <立场> | <一句话> |\n"
        "| Risk | <0-10> | <立场> | <一句话> |\n\n"
        "## 矛盾清单\n"
        "| 矛盾 | 涉及 Agent | 证据 | 解读 |\n"
        "|---|---|---|---|\n"
        "| <矛盾描述> | <Market/Event/...> | <ev_xxxxx> | <谁对谁错/如何取舍> |\n\n"
        "## 下一步\n"
        "<可观测信号 + 触发条件 + 时间窗口, 2-3 条>\n\n"
        "## Moderator 提问与回应\n"
        "<折叠展示 4 个提问 + 4 个回应>\n\n"
        "<details><summary>展开完整对话</summary>\n\n"
        "[Round 1 + Round 2 完整对话]\n\n"
        "</details>\n\n"
        "---\n"
        "### JSON 契约部分 (机器读, 必须在 Markdown 末尾, 用于终止判定):\n"
        "```json\n"
        "{\n"
        '  "final_decision": "RECOMMEND" | "WATCH" | "REJECT",\n'
        '  "pressure": "upgrade" | "neutral" | "downgrade",\n'
        '  "scores": {"market": <0-10>, "event": <0-10>, "analysis": <0-10>, "risk": <0-10>},\n'
        '  "reason": "<一句话, 引用关键数字>",\n'
        '  "termination_kind": "moderator_final"\n'
        "}\n"
        "```"
    ),
    output_schema="ModeratorOutput",
)
