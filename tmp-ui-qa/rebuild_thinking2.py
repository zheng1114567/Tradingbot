"""skills: 行级重建 thinking_template — 每行一个字符串字面量, 行尾 \\n 转义."""
from pathlib import Path

BASE = Path("src/advanced_trading_agent/roundtable/skills")
NL = chr(92) + "n"

# 每段 = 一个字符串字面量的内容; 段尾自动加 \n 转义 (最后一段不加)
TEMPLATES = {
    "market.py": [
        "## 资金面分析 (Market Agent 专属)",
        "分析维度 (顺序为建议, 数据允许时可扩展/合并, 不必固定 5 步):",
        "情绪: 板块情绪档位 + 分位数 0-100, 参考 tier1.sentiment",
        "资金: 主力净流入 + 北向净流入, 主动 vs 被动拆解",
        "轮动: 板块连续领涨天数 (1/3/5 日) + 累计涨跌幅, 对比沪深 300 同期表现",
        "涨跌停: 板块涨停 / 跌停家数, 梯队结构 (首板 / 二板 / 三板+)",
        "评分: 综合 0-10, INCLUDE (≥7) / WATCH (5-6) / EXCLUDE (≤4)",
        "维度缺失 → 明说「数据不足」; 发现资金背离/情绪极端等额外信号 → 追加分析。",
        "分析完成后, 按 report_template 输出报告。",
    ],
    "event.py": [
        "## 事件链分析 (Event Agent 专属)",
        "分析维度 (顺序为建议, 数据允许时可扩展/合并, 不必固定 5 步):",
        "实体映射: 事件主体 → 上市公司/板块, 用 search_news/web_search 验证, chain_quality 候选",
        "收入暴露: 目标公司业务占比 % (年报/季报优先, 公告次之, 估算最后), 数据来源 + 时效",
        "传导长度: 跳数 (1 跳 = direct, 2 跳 = direct, ≥3 跳 = indirect)",
        "已定价: 板块近 5 日涨跌幅 + 龙头股表现, 判定 pricing_status (未定价 / 部分定价 / 过度定价)",
        "证伪条件: 列 2-3 个具体可观测信号 (如'装机量 < 预期 20%' / '公司公告否认业务关联')",
        "维度缺失 → 明说「数据不足」; 发现链上证据/时效信号等额外信息 → 追加分析。",
        "分析完成后, 按 report_template 输出报告。",
    ],
    "analysis.py": [
        "## 因子链分析 (Analysis Agent 专属)",
        "分析维度 (顺序为建议, 数据允许时可扩展/合并, 不必固定 5 步):",
        "动量: 1M / 3M / 6M 动量因子分 0-10, 对比沪深 300 同期相对强弱",
        "估值: PE 分位 + PB 分位 + 历史区间 (近 5 年), 高/低位标记",
        "拥挤度: 拥挤度分 ∈ {low, medium, high, extreme}, 触发原因",
        "数据质量: 数据完整度 (%), 缺失字段说明, data_quality ∈ {ok, partial, poor}",
        "综合: 因子综合分 0-10 = 动量*0.3 + 估值*0.3 + 拥挤(反向)*0.4, 权重分配理由, 最终立场",
        "维度缺失 → 明说「数据不足」; 发现动量/估值异常等额外信号 → 追加分析。",
        "分析完成后, 按 report_template 输出报告。",
    ],
    "risk.py": [
        "## 风控分析 (Risk Agent 专属)",
        "分析维度 (顺序为建议, 数据允许时可扩展/合并, 不必固定 3 步):",
        "流动性: 板块成交额 (亿) + ETF 流动性, 判断是否充足 (≥10亿 ok, 5-10亿 borderline, <5亿 downgrade)",
        "估值分位: PE/PB 分位, ≥95% 标'估值过热', 必须标数据源 + 时效",
        "政策反向: 是否识别到反向风险 (监管/合规/退市预警), 如有 → 风险等级 high/medium/low",
        "维度缺失 → 明说「数据不足」; 发现额外风险信号 (折价异常/流动性骤降等) → 追加分析。",
        "分析完成后, 按 report_template 输出报告。",
    ],
}

for fname, segments in TEMPLATES.items():
    p = BASE / fname
    lines = p.read_text(encoding="utf-8").split("\n")
    start = next(i for i, l in enumerate(lines) if "thinking_template=(" in l)
    end = None
    for i in range(start, len(lines)):
        if lines[i].strip() == "),":
            end = i
            break
    assert end is not None, f"{fname}: no end"

    indent = lines[start][: len(lines[start]) - len(lines[start].lstrip())]
    body = ["    " + '"' + seg + NL + '"' for seg in segments[:-1]]
    body.append("    " + '"' + segments[-1] + '"')
    new_lines = [indent + "thinking_template=("] + body + ["    ),"]
    lines[start : end + 1] = new_lines
    p.write_text("\n".join(lines), encoding="utf-8")
    print(f"{fname} thinking rebuilt")
