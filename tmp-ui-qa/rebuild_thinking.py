"""skills: 行级重建 thinking_template (修复 esc 错误 + 加灵活性)."""
from pathlib import Path

BASE = Path("src/advanced_trading_agent/roundtable/skills")

NL = chr(92) + "n"  # 字面量反斜杠 n

# 每个 skill 的 thinking_template 新内容 (用显式 NL 拼接)
NEW_TEMPLATES = {
    "market.py": (
        '"## 资金面分析 (Market Agent 专属)"' + NL + '"' + NL
        '        "分析维度 (顺序为建议, 数据允许时可扩展/合并, 不必固定 5 步):"' + NL + '"' + NL
        '        "情绪: 板块情绪档位 + 分位数 0-100, 参考 tier1.sentiment"' + NL + '"' + NL
        '        "资金: 主力净流入 + 北向净流入, 主动 vs 被动拆解"' + NL + '"' + NL
        '        "轮动: 板块连续领涨天数 (1/3/5 日) + 累计涨跌幅, "' + NL
        '        "对比沪深 300 同期表现"' + NL + '"' + NL
        '        "涨跌停: 板块涨停 / 跌停家数, 梯队结构 (首板 / 二板 / 三板+)"' + NL + '"' + NL
        '        "评分: 综合 0-10, INCLUDE (≥7) / WATCH (5-6) / EXCLUDE (≤4)"' + NL + '"' + NL
        '        "维度缺失 → 明说「数据不足」; 发现资金背离/情绪极端等额外信号 → 追加分析。"' + NL + '"' + NL
        '        "分析完成后, 按 report_template 输出报告。'
    ),
    "event.py": (
        '"## 事件链分析 (Event Agent 专属)"' + NL + '"' + NL
        '        "分析维度 (顺序为建议, 数据允许时可扩展/合并, 不必固定 5 步):"' + NL + '"' + NL
        '        "实体映射: 事件主体 → 上市公司/板块, 用 search_news/web_search 验证, "' + NL
        '        "chain_quality 候选"' + NL + '"' + NL
        '        "收入暴露: 目标公司业务占比 % (年报/季报优先, 公告次之, 估算最后), "' + NL
        '        "数据来源 + 时效"' + NL + '"' + NL
        '        "传导长度: 跳数 (1 跳 = direct, 2 跳 = direct, ≥3 跳 = indirect)"' + NL + '"' + NL
        '        "已定价: 板块近 5 日涨跌幅 + 龙头股表现, "' + NL
        '        "判定 pricing_status (未定价 / 部分定价 / 过度定价)"' + NL + '"' + NL
        '        "证伪条件: 列 2-3 个具体可观测信号 "' + NL
        '        "(如\'装机量 < 预期 20%\' / \'公司公告否认业务关联\')"' + NL + '"' + NL
        '        "维度缺失 → 明说「数据不足」; 发现链上证据/时效信号等额外信息 → 追加分析。"' + NL + '"' + NL
        '        "分析完成后, 按 report_template 输出报告。'
    ),
    "analysis.py": (
        '"## 因子链分析 (Analysis Agent 专属)"' + NL + '"' + NL
        '        "分析维度 (顺序为建议, 数据允许时可扩展/合并, 不必固定 5 步):"' + NL + '"' + NL
        '        "动量: 1M / 3M / 6M 动量因子分 0-10, "' + NL
        '        "对比沪深 300 同期相对强弱"' + NL + '"' + NL
        '        "估值: PE 分位 + PB 分位 + 历史区间 (近 5 年), "' + NL
        '        "高/低位标记"' + NL + '"' + NL
        '        "拥挤度: 拥挤度分 ∈ {low, medium, high, extreme}, "' + NL
        '        "触发原因"' + NL + '"' + NL
        '        "数据质量: 数据完整度 (%), 缺失字段说明, "' + NL
        '        "data_quality ∈ {ok, partial, poor}"' + NL + '"' + NL
        '        "综合: 因子综合分 0-10 = 动量*0.3 + 估值*0.3 + 拥挤(反向)*0.4, "' + NL
        '        "权重分配理由, 最终立场"' + NL + '"' + NL
        '        "维度缺失 → 明说「数据不足」; 发现动量/估值异常等额外信号 → 追加分析。"' + NL + '"' + NL
        '        "分析完成后, 按 report_template 输出报告。'
    ),
    "risk.py": (
        '"## 风控分析 (Risk Agent 专属)"' + NL + '"' + NL
        '        "分析维度 (顺序为建议, 数据允许时可扩展/合并, 不必固定 3 步):"' + NL + '"' + NL
        '        "流动性: 板块成交额 (亿) + ETF 流动性, "' + NL
        '        "判断是否充足 (≥10亿 ok, 5-10亿 borderline, <5亿 downgrade)"' + NL + '"' + NL
        '        "估值分位: PE/PB 分位, ≥95% 标\'估值过热\', "' + NL
        '        "必须标数据源 + 时效"' + NL + '"' + NL
        '        "政策反向: 是否识别到反向风险 (监管/合规/退市预警), "' + NL
        '        "如有 → 风险等级 high/medium/low"' + NL + '"' + NL
        '        "维度缺失 → 明说「数据不足」; 发现额外风险信号 (折价异常/流动性骤降等) → 追加分析。"' + NL + '"' + NL
        '        "分析完成后, 按 report_template 输出报告。'
    ),
}

for fname, new_block in NEW_TEMPLATES.items():
    p = BASE / fname
    lines = p.read_text(encoding="utf-8").split("\n")
    start = next(i for i, l in enumerate(lines) if "thinking_template=(" in l)
    end = None
    for i in range(start, len(lines)):
        if lines[i].strip() == "),":
            end = i
            break
    assert end is not None, f"{fname}: no end"
    header = lines[start].split("(")[0] + "("
    body = new_block.replace(NL, "\n")  # NL 占位符 → 真实 \n 转义序列? NO — 这里要写 \n 转义
    # body 里 NL 已替换为真实换行前的占位; 直接写:
    new_lines = [header, "    " + new_block + ","]
    lines[start : end + 1] = new_lines
    p.write_text("\n".join(lines), encoding="utf-8")
    print(f"{fname} thinking rebuilt")
