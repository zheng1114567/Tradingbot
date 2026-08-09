"""skills: thinking_template 加灵活性 (维度建议 + 可扩展 + 最后输出报告)."""
from pathlib import Path

BASE = Path("src/advanced_trading_agent/roundtable/skills")
NL = chr(92) + "n"

def patch(fname, reps, tag):
    p = BASE / fname
    text = p.read_text(encoding="utf-8")
    for old, new in reps:
        assert old in text, f"{tag}: NOT FOUND: {old[:60]!r}"
        text = text.replace(old, new, 1)
    p.write_text(text, encoding="utf-8")
    print(f"{fname} updated")

def esc(s):
    """把文本里的真实换行变成 \\n 转义."""
    return s.replace("\n", NL)

# market
patch("market.py", [
    (
        esc('"## 资金面 5 步分析 (Market Agent 专属)\\n"'),
        esc('"## 资金面分析 (Market Agent 专属)\\n"\n'
            '        "分析维度 (顺序为建议, 数据允许时可扩展/合并, 不必固定 5 步):\\n"'),
    ),
    (
        esc('"评分: 综合 0-10, INCLUDE (≥7) / WATCH (5-6) / EXCLUDE (≤4)"'),
        esc('"评分: 综合 0-10, INCLUDE (≥7) / WATCH (5-6) / EXCLUDE (≤4)\\n"\n'
            '        "维度缺失 → 明说「数据不足」; 发现资金背离/情绪极端等额外信号 → 追加分析。\\n"\n'
            '        "分析完成后, 按 report_template 输出报告。'),
    ),
], "market")

# event
patch("event.py", [
    (
        esc('"## 事件链 5 步分析 (Event Agent 专属)\\n"'),
        esc('"## 事件链分析 (Event Agent 专属)\\n"\n'
            '        "分析维度 (顺序为建议, 数据允许时可扩展/合并, 不必固定 5 步):\\n"'),
    ),
    (
        esc('"证伪条件: 列 2-3 个具体可观测信号 "'),
        esc('"证伪条件: 列 2-3 个具体可观测信号 "\n'
            '        "维度缺失 → 明说「数据不足」; 发现链上证据/时效信号等额外信息 → 追加分析。\\n"\n'
            '        "分析完成后, 按 report_template 输出报告。'),
    ),
], "event")

# analysis
patch("analysis.py", [
    (
        esc('"## 因子链 5 步分析 (Analysis Agent 专属)\\n"'),
        esc('"## 因子链分析 (Analysis Agent 专属)\\n"\n'
            '        "分析维度 (顺序为建议, 数据允许时可扩展/合并, 不必固定 5 步):\\n"'),
    ),
    (
        esc('"综合: 因子综合分 0-10 = 动量*0.3 + 估值*0.3 + 拥挤(反向)*0.4, "'),
        esc('"综合: 因子综合分 0-10 = 动量*0.3 + 估值*0.3 + 拥挤(反向)*0.4, "\n'
            '        "维度缺失 → 明说「数据不足」; 发现动量/估值异常等额外信号 → 追加分析。\\n"\n'
            '        "分析完成后, 按 report_template 输出报告。'),
    ),
], "analysis")

# risk
patch("risk.py", [
    (
        esc('"## 风控 3 步分析 (Risk Agent 专属)\\n"'),
        esc('"## 风控分析 (Risk Agent 专属)\\n"\n'
            '        "分析维度 (顺序为建议, 数据允许时可扩展/合并, 不必固定 3 步):\\n"'),
    ),
    (
        esc('"如有 → 风险等级 high/medium/low"'),
        esc('"如有 → 风险等级 high/medium/low\\n"\n'
            '        "维度缺失 → 明说「数据不足」; 发现额外风险信号 (折价异常/流动性骤降等) → 追加分析。\\n"\n'
            '        "分析完成后, 按 report_template 输出报告。'),
    ),
], "risk")

print("thinking templates flexed")
