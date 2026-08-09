"""skill 输出格式去机械 Step 编号: 语义化小标题 + 加粗 + 版本 bump (不动思考/决策逻辑)."""
from pathlib import Path

BASE = Path("src/advanced_trading_agent/roundtable/skills")

def patch(fname, version_old, version_new, reps, tag):
    p = BASE / fname
    text = p.read_text(encoding="utf-8")
    for old, new in reps:
        assert old in text, f"{tag}: NOT FOUND: {old[:50]!r}"
        text = text.replace(old, new, 1)
    # version bump
    assert f'version="{version_old}"' in text, f"{tag}: version anchor"
    text = text.replace(f'version="{version_old}"', f'version="{version_new}"', 1)
    p.write_text(text, encoding="utf-8")
    print(f"{fname} updated -> {version_new}")

# ── market ──
patch("market.py", "1.4.0", "1.5.0", [
    ('"Markdown 报告 5 步结构:\\n"',
     '"Markdown 报告 (5 个分析维度, 用语义化小标题, 不用 Step 编号):\\n"'),
    ('"## Step 1 (情绪): <档位 + 分位 0-100>\\n"', '"## 情绪面: <档位 + 分位 0-100>\\n"'),
    ('"## Step 2 (资金): <主力净流入 + 北向资金>\\n"', '"## 资金面: <主力净流入 + 北向资金>\\n"'),
    ('"## Step 3 (轮动): <板块连续领涨天数 + 累计涨跌幅>\\n"', '"## 轮动: <板块连续领涨天数 + 累计涨跌幅>\\n"'),
    ('"## Step 4 (涨跌停): <涨停只数 + 跌停只数 + 梯队结构>\\n"', '"## 涨跌停: <涨停只数 + 跌停只数 + 梯队结构>\\n"'),
    ('"## Step 5 (评分): <板块热度 0-10 + 立场 INCLUDE/EXCLUDE/WATCH>"',
     '"## 评分: <板块热度 0-10 + 立场 INCLUDE/EXCLUDE/WATCH>\\n"关键数字加粗; 排版细节见「输出排版要求」。'),
    ('"- Step 1: 档位 (冰点/低迷/正常/温热/高潮) + 分位 (0-100)\\n"',
     '"- 情绪面: 档位 (冰点/低迷/正常/温热/高潮) + 分位 (0-100)\\n"'),
    ('"- Step 2: 主力净流入 (亿) + 北向净流入 (亿), 主动/被动拆解\\n"',
     '"- 资金面: 主力净流入 (亿) + 北向净流入 (亿), 主动/被动拆解\\n"'),
    ('"- Step 3: 板块连续领涨天数 + 累计涨跌幅 (%) + 对比基准\\n"',
     '"- 轮动: 板块连续领涨天数 + 累计涨跌幅 (%) + 对比基准\\n"'),
    ('"- Step 4: 涨停家数 + 跌停家数 + 梯队结构\\n"',
     '"- 涨跌停: 涨停家数 + 跌停家数 + 梯队结构\\n"'),
    ('"- Step 5: 综合评分 0-10 + 立场 (INCLUDE/WATCH/EXCLUDE)\\n"',
     '"- 评分: 综合评分 0-10 + 立场 (INCLUDE/WATCH/EXCLUDE)\\n"'),
], "market")

# ── event ──
patch("event.py", "1.6.0", "1.7.0", [
    ('"Markdown 报告 5 步结构:\\n"',
     '"Markdown 报告 (5 个分析维度, 用语义化小标题, 不用 Step 编号):\\n"'),
    ('"## Step 1 (实体映射): <政策主体 → 上市公司 / 板块, chain_quality 候选>\\n"',
     '"## 实体映射: <政策主体 → 上市公司 / 板块, chain_quality 候选>\\n"'),
    ('"## Step 2 (收入暴露): <目标公司业务占比 %, 数据来源 + 时效>\\n"',
     '"## 收入暴露: <目标公司业务占比 %, 数据来源 + 时效>\\n"'),
    ('"## Step 3 (传导长度): <跳数 + chain_quality ∈ {direct, indirect, weak}>\\n"',
     '"## 传导长度: <跳数 + chain_quality ∈ {direct, indirect, weak}>\\n"'),
    ('"## Step 4 (已定价): <pricing_status ∈ {未定价, 部分定价, 过度定价}>\\n"',
     '"## 已定价: <pricing_status ∈ {未定价, 部分定价, 过度定价}>\\n"'),
    ('"## Step 5 (证伪条件): <2-3 个具体可观测证伪信号>\\n"',
     '"## 证伪条件: <2-3 个具体可观测证伪信号>\\n"'),
    ('"最终: event_score 0-10 + 立场 (INCLUDE/WATCH/EXCLUDE)"',
     '"最终: event_score 0-10 + 立场 (INCLUDE/WATCH/EXCLUDE) 加粗; 排版细节见「输出排版要求」。'),
    ('"- Step 1: 事件主体 + 映射目标 + chain_quality 候选\\n"',
     '"- 实体映射: 事件主体 + 映射目标 + chain_quality 候选\\n"'),
    ('"- Step 2: 收入占比 % + 数据源 + 时效\\n"',
     '"- 收入暴露: 收入占比 % + 数据源 + 时效\\n"'),
    ('"- Step 3: 跳数 + 最终 chain_quality\\n"',
     '"- 传导长度: 跳数 + 最终 chain_quality\\n"'),
    ('"- Step 4: 近 5 日涨跌幅 + 龙头股表现 + pricing_status\\n"',
     '"- 已定价: 近 5 日涨跌幅 + 龙头股表现 + pricing_status\\n"'),
    ('"- Step 5: 2-3 个可观测证伪信号\\n"',
     '"- 证伪条件: 2-3 个可观测证伪信号\\n"'),
], "event")

# ── analysis ──
patch("analysis.py", "1.5.0", "1.6.0", [
    ('"Markdown 报告 5 步结构:\\n"',
     '"Markdown 报告 (5 个分析维度, 用语义化小标题, 不用 Step 编号):\\n"'),
    ('"## Step 1 (动量): <1M / 3M / 6M 动量因子分 0-10>\\n"',
     '"## 动量: <1M / 3M / 6M 动量因子分 0-10>\\n"'),
    ('"## Step 2 (估值): <PE 分位 + PB 分位 + 历史区间>\\n"',
     '"## 估值: <PE 分位 + PB 分位 + 历史区间>\\n"'),
    ('"## Step 3 (拥挤): <拥挤度分 ∈ {low, medium, high, extreme} + 触发原因>\\n"',
     '"## 拥挤度: <拥挤度分 ∈ {low, medium, high, extreme} + 触发原因>\\n"'),
    ('"## Step 4 (数据质量): <数据完整度 + 缺失字段说明>\\n"',
     '"## 数据质量: <数据完整度 + 缺失字段说明>\\n"'),
    ('"## Step 5 (综合): <因子综合分 0-10 + 权重分配理由 + 立场>"',
     '"## 综合: <因子综合分 0-10 + 权重分配理由 + 立场>\\n"关键数字加粗; 排版细节见「输出排版要求」。'),
], "analysis")

# ── risk ──
patch("risk.py", "1.6.0", "1.7.0", [
    ('"Markdown 报告 3 步结构:\\n"',
     '"Markdown 报告 (3 个分析维度, 用语义化小标题, 不用 Step 编号):\\n"'),
    ('"## Step 1 (流动性): <板块成交额 (亿) + ETF 流动性评估 + 是否充足>\\n"',
     '"## 流动性: <板块成交额 (亿) + ETF 流动性评估 + 是否充足>\\n"'),
    ('"## Step 2 (估值分位): <PE/PB 分位 + 高/低位标记 + 数据时效>\\n"',
     '"## 估值分位: <PE/PB 分位 + 高/低位标记 + 数据时效>\\n"'),
    ('"## Step 3 (政策反向): <是否识别到反向风险 + 风险等级>\\n"',
     '"## 政策反向: <是否识别到反向风险 + 风险等级>\\n"'),
    ('"## 最终 stance: <neutral / downgrade / veto> + 阻断理由"',
     '"## 最终 stance: <neutral / downgrade / veto> + 阻断理由 加粗; 排版细节见「输出排版要求」。'),
    ('"- Step 1: 板块成交额 + ETF 流动性评估 (充足/borderline/不足)\\n"',
     '"- 流动性: 板块成交额 + ETF 流动性评估 (充足/borderline/不足)\\n"'),
    ('"- Step 2: PE/PB 分位 + 数据源 + 时效 + 高/低位\\n"',
     '"- 估值分位: PE/PB 分位 + 数据源 + 时效 + 高/低位\\n"'),
    ('"- Step 3: 政策反向风险 + 风险等级 (如识别到)\\n"',
     '"- 政策反向: 政策反向风险 + 风险等级 (如识别到)\\n"'),
], "risk")

print("all skills patched")
