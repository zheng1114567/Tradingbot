# 前后端对齐与代码冗杂清理计划

## Context

项目经过多轮迭代，积累了以下问题：
1. **前端死文件**：旧版 `base.legacy.html` (48KB) + `console.legacy.js` (260KB) 完全无引用，共 308KB 死代码
2. **Stub 空壳节点**：LangGraph workflow 中 4 个 Agent 节点 (Market/Event/Analysis/Backtest) 只打印警告返回空结果，真正分析已由圆桌接管
3. **DEPRECATED 代码堆积**：`TradingSystem` 类、`pipeline.py`、`cli_helpers.py` 等已标记废弃但未清理
4. **console.py 过于臃肿**：5303 行单文件包含所有端点，维护成本高
5. **重复函数定义**：`backtest_tools.py` 和 `analysis_tools.py` 存在类方法和模块级函数两套实现

目标：清理死代码、消除冗杂、拆分大文件，使项目结构清晰可维护。

---

## Task 1: 删除前端死文件与幽灵缓存

**范围**：
- 删除 `src/advanced_trading_agent/web/templates/base.legacy.html`
- 删除 `src/advanced_trading_agent/web/static/console.legacy.js`
- 清理 `src/advanced_trading_agent/agents/__pycache__/` 中的幽灵 `.pyc` 文件（`market_agent`、`event_agent`、`analysis_agent`、`backtest_agent`）
- 确认 `base.html` 中无任何对 legacy 文件的引用

**验证**：`grep -r "legacy" web/` 无残留引用

---

## Task 2: 清理 workflow stub 节点与废弃代码

**范围**：
- `graph/workflow.py`：
  - 删除 `_stub_deprecated_agent()` 函数及 4 个 stub 节点实例化
  - 删除 `TradingSystem` 类（~170 行）
  - 删除 `create_workflow()` 中对 stub 节点的 `add_node` / `add_edge` / `add_conditional_edges` 调用
  - 确保图编译仍然正确（节点和边的一致性）
- `graph/conditional.py`：
  - 删除 `after_risk_check_2()` 函数（定义但从未被调用）
  - 删除被注释掉的 `after_round1` 函数

**验证**：`create_workflow()` 可正常调用，无报错

---

## Task 3: 清理 DEPRECATED 模块与重复定义

**范围**：
- `main.py`：清理 deprecated re-export 逻辑，保留最小 re-export 或直接标记为纯入口
- `pipeline.py`：基于已废弃的 `TradingSystem`，整个文件标记废弃或删除（需检查是否有外部调用）
- `core/cli_helpers.py` + `data_agent/cli.py`：仅供 deprecated `main.py` 使用，评估后清理
- `tool_nodes/backtest_tools.py`：合并 `BacktestTools.run_backtest()` 和模块级 `@tool run_backtest()` 为单一实现
- `tool_nodes/analysis_tools.py`：合并 `AnalysisTools.check_crowding()` 和模块级 `@tool check_crowding()` 为单一实现
- `data_agent/collector.py`：清理 `check_crowding_stub()` 硬编码返回
- `data_agent/raw_collection.py`：清理 `RawDataCollector = RawDataAdopter` 别名
- `roundtable/sector_qa.py`：清理退化的 `answer_sector_question_with_roundtable()` 包装

**验证**：所有被清理代码的引用方已更新或删除

---

## Task 4: 拆分 console.py 为多个 Router 模块

**范围**：将 `web/console.py` (5303 行) 按功能域拆分为独立 router：

| 新文件 | 端点 | 预估行数 |
|--------|------|---------|
| `web/routers/portfolio.py` | `/api/v1/portfolio/*` (5 个端点) | ~300 |
| `web/routers/risk.py` | `/api/v1/risk/*` (2 个端点) | ~150 |
| `web/routers/data.py` | `/api/v1/data/*` (2 个端点) | ~200 |
| `web/routers/simulator.py` | `/api/v1/simulator/*` (1 个端点) | ~100 |
| `web/routers/scan.py` | `/api/v1/scan/*` (1 个端点) | ~200 |
| `web/routers/system.py` | `/api/v1/system/*` + `/healthz` + `/readyz` | ~200 |
| `web/console.py` | 保留 roundtable 端点 + app 创建 + 中间件 | ~1500 |

**模式**：与已有的 `web/routers/memory.py` 保持一致
**注意**：
- 保留 Legacy 301 重定向（跟随对应 router 或统一放在 console.py）
- Pydantic 请求模型跟随对应 router 迁移
- 确保 `app.include_router()` 正确注册

**验证**：所有 API 端点路由匹配不变

---

## Task 5: 验证与回归测试

**范围**：
- 运行 `ruff check .` 静态检查
- 运行 `ruff format --check .` 格式检查
- 运行 `pytest -m "not live and not network and not e2e and not slow" --tb=short` 默认测试集
- 启动 web 服务器验证所有路由正常加载
- 检查无 import 错误

---

## 依赖关系

```
Task 1 (前端死文件) ──────────────────────┐
Task 2 (stub 节点)   ──────────────────────┤
Task 3 (deprecated)  ──────────────────────┼──> Task 5 (验证)
Task 4 (console拆分) ──────────────────────┘
```

Task 1-4 相互独立可并行，Task 5 依赖全部完成。

## 关键文件

- `src/advanced_trading_agent/web/console.py` — 主拆分目标
- `src/advanced_trading_agent/web/routers/memory.py` — 已有 router 模式参考
- `src/advanced_trading_agent/graph/workflow.py` — stub 节点清理
- `src/advanced_trading_agent/graph/conditional.py` — 死函数清理
- `src/advanced_trading_agent/main.py` — deprecated 清理
- `src/advanced_trading_agent/pipeline.py` — deprecated 清理
- `src/advanced_trading_agent/tool_nodes/backtest_tools.py` — 重复定义合并
- `src/advanced_trading_agent/tool_nodes/analysis_tools.py` — 重复定义合并
