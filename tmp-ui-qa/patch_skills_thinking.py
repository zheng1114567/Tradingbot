"""skills: thinking_template / report_template 去 Step 编号 (语义化标签, 维度与顺序不变)."""
from pathlib import Path

BASE = Path("src/advanced_trading_agent/roundtable/skills")

def patch(fname, reps, tag):
    p = BASE / fname
    text = p.read_text(encoding="utf-8")
    for old, new in reps:
        assert old in text, f"{tag}: NOT FOUND: {old[:60]!r}"
        text = text.replace(old, new, 1)
    p.write_text(text, encoding="utf-8")
    print(f"{fname} updated")

# ── market ──
patch("market.py", [
    ('"## 资金面 5 步 (Market Agent 专属)\\n"', '"## 资金面分析 (Market Agent 专属)\\n"'),
    ('"Step 1 (情绪): 板块情绪档位 + 分位数 0-100, 参考 tier1.sentiment\\n"',
     '"情绪: 板块情绪档位 + 分位数 0-100, 参考 tier1.sentiment\\n"'),
    ('"Step 2 (资金): 主力净流入 + 北向净流入, 主动 vs 被动拆解\\n"',
     '"资金: 主力净流入 + 北向净流入, 主动 vs 被动拆解\\n"'),
    ('"Step 3 (轮动): 板块连续领涨天数 (1/3/5 日) + 累计涨跌幅, "',
     '"轮动: 板块连续领涨天数 (1/3/5 日) + 累计涨跌幅, "'),
    ('"Step 4 (涨跌停): 板块涨停 / 跌停家数, 梯队结构 (首板 / 二板 / 三板+)\\n"',
     '"涨跌停: 板块涨停 / 跌停家数, 梯队结构 (首板 / 二板 / 三板+)\\n"'),
    ('"Step 5 (评分): 综合 0-10, INCLUDE (≥7) / WATCH (5-6) / EXCLUDE (≤4)"',
     '"评分: 综合 0-10, INCLUDE (≥7) / WATCH (5-6) / EXCLUDE (≤4)"'),
    ('"按 thinking_template \'资金面 5 步\' 顺序输出, 每步必须有具体数字:\\n"',
     '"按 thinking_template 分析维度顺序输出, 每个维度必须有具体数字:\\n"'),
], "market")

# ── event ──
patch("event.py", [
    ('"## 事件链 5 步 (Event Agent 专属)\\n"', '"## 事件链分析 (Event Agent 专属)\\n"'),
    ('"Step 1 (实体映射): 事件主体 → 上市公司/板块, 用 search_news/web_search 验证, "',
     '"实体映射: 事件主体 → 上市公司/板块, 用 search_news/web_search 验证, "'),
    ('"Step 2 (收入暴露): 目标公司业务占比 % (年报/季报优先, 公告次之, 估算最后), "',
     '"收入暴露: 目标公司业务占比 % (年报/季报优先, 公告次之, 估算最后), "'),
    ('"Step 3 (传导长度): 跳数 (1 跳 = direct, 2 跳 = direct, ≥3 跳 = indirect), "',
     '"传导长度: 跳数 (1 跳 = direct, 2 跳 = direct, ≥3 跳 = indirect), "'),
    ('"Step 4 (已定价): 板块近 5 日涨跌幅 + 龙头股表现, "',
     '"已定价: 板块近 5 日涨跌幅 + 龙头股表现, "'),
    ('"Step 5 (证伪条件): 列 2-3 个具体可观测信号 "',
     '"证伪条件: 列 2-3 个具体可观测信号 "'),
    ('"按 thinking_template \'事件链 5 步\' 顺序输出:\\n"',
     '"按 thinking_template 分析维度顺序输出:\\n"'),
], "event")

# ── analysis ──
patch("analysis.py", [
    ('"## 因子链 5 步 (Analysis Agent 专属)\\n"', '"## 因子链分析 (Analysis Agent 专属)\\n"'),
    ('"Step 1 (动量): 1M / 3M / 6M 动量因子分 0-10, "',
     '"动量: 1M / 3M / 6M 动量因子分 0-10, "'),
    ('"Step 2 (估值): PE 分位 + PB 分位 + 历史区间 (近 5 年), "',
     '"估值: PE 分位 + PB 分位 + 历史区间 (近 5 年), "'),
    ('"Step 3 (拥挤): 拥挤度分 ∈ {low, medium, high, extreme}, "',
     '"拥挤度: 拥挤度分 ∈ {low, medium, high, extreme}, "'),
    ('"Step 4 (数据质量): 数据完整度 (%), 缺失字段说明, "',
     '"数据质量: 数据完整度 (%), 缺失字段说明, "'),
    ('"Step 5 (综合): 因子综合分 0-10 = 动量*0.3 + 估值*0.3 + 拥挤(反向)*0.4, "',
     '"综合: 因子综合分 0-10 = 动量*0.3 + 估值*0.3 + 拥挤(反向)*0.4, "'),
    ('"按 thinking_template \'因子链 5 步\' 顺序输出:\\n"',
     '"按 thinking_template 分析维度顺序输出:\\n"'),
], "analysis")

# ── risk ──
patch("risk.py", [
    ('"Step 1 (流动性): 板块成交额 (亿) + ETF 流动性, "',
     '"流动性: 板块成交额 (亿) + ETF 流动性, "'),
    ('"Step 2 (估值分位): PE/PB 分位, ≥95% 标\'估值过热\', "',
     '"估值分位: PE/PB 分位, ≥95% 标\'估值过热\', "'),
    ('"Step 3 (政策反向): 是否识别到反向风险 (监管/合规/退市预警), "',
     '"政策反向: 是否识别到反向风险 (监管/合规/退市预警), "'),
    ('"按 thinking_template \'风控 3 步\' 顺序输出:\\n"',
     '"按 thinking_template 分析维度顺序输出:\\n"'),
], "risk")

print("skills thinking/report templates updated")
