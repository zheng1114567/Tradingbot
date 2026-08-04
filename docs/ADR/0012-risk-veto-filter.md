# ADR-0012: Risk Agent veto 必须在过滤层生效, 不依赖 LLM 自查

| 字段     | 值                                            |
| -------- | ---------------------------------------------- |
| 状态     | Accepted                                       |
| 日期     | 2026-08-04                                     |
| 影响范围 | `roundtable.market_hotspot_autogen`, `web.console`, `web.static.console` |
| 关联     | §3.1 硬风控不可覆盖; ADR-0008 §决策 5 pre_moderator_veto; ADR-0011 NEUTRAL 强制路径 |

## 1. 背景

2026-08-04 22:55 圆桌 (交易日 2026-08-04, Top 板块 J66 货币金融服务 评分 0.2)
里, Market / Analysis / Risk 三席全部 `stance=block`,
**但前端"市场热点 + ETF 推荐"卡片仍展示 2 只 ETF (513190.SH + 159851.SZ) 作为推荐**。
`risk_veto` warning 落进了 `result.warnings`, 但最终 `etf_recommendations` 列表未变。

复现脚本 (已删, 修复后无意义):

```python
msgs = [{"source": "Risk_Agent",
         "content": '...\n{"agent": "Risk", "stance": "block", '
                    '"reasons": ["513190 折溢价偏高", "159851 流动性不足"]}...'}]
rt._collect_risk_blocked_etfs(msgs, pool)  # ⇒ 返回 []
```

## 2. 根因

`_collect_risk_blocked_etfs` 的实现:

```python
pool_codes = {item["code"] for item in etf_pool}  # {"513190.SH", "159851.SZ"}
for msg in raw_messages:
    if source != "Risk" or stance != "block":
        continue
    for code in re.findall(r"\d{6}", content):  # 抓 "513190" / "159851"
        if code in pool_codes:                  # 永远 False!
            blocked.add(code)
```

`pool_codes` 存的是 canonical 形式 `513190.SH`, 但 Risk Agent 自由文本里
通常只写 `513190`。两边的 code 表示不统一, 集合查找失败, 过滤层静默失效。

这是一个**硬风控旁路**:
- prompt 鼓励 LLM 用 6 位数讨论 (见 §约束 4)
- 池子里存的是带后缀的标准形式 (见 `etf_pool` schema)
- 中间的过滤层自己默默不生效
- 审计 trail 里只剩 `risk_veto: []` 这种空 warning, 没有人会注意到

## 3. 决策

Risk Agent veto 的过滤在 **LLM 输出落到 `etf_recommendations` 之前**
(`MarketHotspotAutogenRoundtable._parse_output`), 不依赖 LLM 自查 / 重新评估 /
显式输出"我 block 了"。

### 3.1 双索引 `pool_codes`

```python
pool_codes       = {"513190.SH", "159851.SZ"}            # canonical
pool_bare_codes  = {"513190", "159851"}                  # 无后缀
```

匹配时同时支持:

- 6 位数裸号 (`513190`) → 反查 canonical 加进 `blocked`
- `513190.SH` 全名 → 直接加进 `blocked`

输出统一为 canonical 形式, 与下游 `etf_pool` 对齐, 避免调用方再 `endswith` 一次。

### 3.2 过滤不依赖 ETF 名称 / 行业 / 评分

只通过 **6 位数 / 9 位数带后缀** 两种形式识别 ETF。个股 (600519, 000001 等)
即使被 Risk 提到, 只要不在 `pool_codes` 里, 就不会进 `blocked`。
这避免了"个股一字之差误伤 ETF 池"的边角案例 (已有回归测试)。

### 3.3 stance 必须是 `block`

`caution` / `support` 都不视为 veto。`stance` 从 `Risk` 消息尾部的 JSON 块
(`_stance_from_json_block`) 解析, 解析失败视为无 veto (降级, 不阻断)。

## 4. 守约验证

- §3.1 硬风控不可覆盖: 修复落在 **过滤层** (Python set membership), 不动 prompt, 不让 LLM 重新评估 — 满足"LLM 不得覆写硬风控判定"
- §3.5 工具白名单: `_collect_risk_blocked_etfs` 不调用 LLM, 不调外部工具, 是纯确定性函数 — 满足"调未注册工具 = 拒答"反义
- ADR-0008 规则 16: pre_moderator_veto 要求显式列出 veto — 现在过滤层补齐后, 下游能稳定列出"被 Risk 全部 block"
- ADR-0011 规则 18-20: NEUTRAL 强制路径独立, 不受本次修复影响

## 5. 测试覆盖

`tests/test_market_hotspot_autogen.py` 加 4 个回归 case:

| Case                              | 验证点                                       |
| --------------------------------- | -------------------------------------------- |
| `drops_picks_bare_code_format`    | Risk 文本只写 `513190` 也必须命中池, 端到端 `etf_recommendations == []` |
| `accepts_full_code_format`        | Risk 文本写 `513190.SH` 也命中               |
| `ignores_non_block_stance`        | `stance=caution` 提及 6 位数也不算 veto       |
| `ignores_codes_not_in_pool`       | 池外 6 位数 (个股 600519 等) 不会误伤 ETF    |

## 6. 反思 — 为什么没人提早发现

- **测试盲区**: `_collect_risk_blocked_etfs` 之前 0 回归测试; `all_candidates_risk_blocked` 也是新增 warning, 没有断言。
- **Code review 没看穿**: `if code in pool_codes` 看起来很自然, 没人注意到正则输出和池子 schema 不一致。
- **UI 没暴露**: 之前 `etf_recommendation` 卡片对"全部 veto"和"正常推荐"用同一种 `items: [...]` 渲染, 用户分不清"推荐的 0 只"和"过滤掉的 0 只"。

后续动作:
1. `risk_veto: True` 标志加进 `etf_recommendation` / `verdict` 事件, UI 走红色 banner 路径
2. `metadata.final_decisions_applied` 真实反映"是否有推荐被采纳"
3. 任何"过滤类"安全逻辑 (veto / 限流 / 黑白名单) 加单测时**必须**含 1 个端到端 happy-path + 1 个 boundary (格式不一致 / 大小写 / 全角半角)

## 7. 变更清单

- `src/advanced_trading_agent/roundtable/market_hotspot_autogen.py`
  - `_collect_risk_blocked_etfs`: 双索引 + 双格式匹配
- `src/advanced_trading_agent/web/console.py`
  - `_run_market_hotspot_roundtable`: 加 `time.monotonic()` 计时, `metadata.timings` 真实填充
  - `metadata.final_decisions_applied` / `roundtable_status` / `termination_reason` / `risk_veto` 全部写入
  - `etf_recommendation` 事件加 `risk_veto` 标志
- `src/advanced_trading_agent/web/static/console.js`
  - `verdict` 事件: 强制清空 `activeSpeaker='圆桌已结束'`, 关闭所有 `is-typing/is-active` seat
  - `verdict` 事件: risk_veto 时插红色 banner + warn 分支的 status / summary / run step
  - `etf_recommendation` 事件: risk_veto 时 `setLiveStatus` / `appendSystemTurn` 走 warn 文案
- `src/advanced_trading_agent/web/static/app.css`
  - `.verdict-banner.risk-veto` 样式 (复用 `--red-soft`)
- `tests/test_market_hotspot_autogen.py`
  - 4 个回归 case (上面 §5)
- `CHANGELOG.md` 同步
