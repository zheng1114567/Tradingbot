# ADR-0005: 引入 Tushare Pro 作为 A 股数据源

- **状态**：已接受
- **日期**：2026-07-31
- **决策者**：Mavis（与项目负责人协作）

## 上下文

### 当前问题
项目 `data_vendors` 已接入 7 个数据源（akshare / mootdx / baostock / eastmoney / sina / cls / efinance），覆盖了行情、新闻、板块、资金流向。但仍存在以下空白：

1. **A 股复权因子缺失**。akshare 的复权靠 `adjust="qfq"` 在拉取时计算，**没有独立可查的复权因子表**。baostock 提供 `query_history_k_data_plus` + `adjustflag="2"`（后复权），但同样不暴露复权因子。对于回测（即使本项目是盘后观察池，圆桌研判仍需复权视角看长期走势），复权因子是公认必要的中间量。
2. **A 股财务三表标准化不足**。当前 `fundamental_data` 链只有 `local_cache,baostock`，baostock 的财务表字段命名不统一、利润表/资产负债表的列名在不同年份会变。Tushare 的 `fina_indicator` / `income` / `balancesheet` 是行业事实标准。
3. **ETF 基础信息薄弱**。akshare 的 `fund_etf_spot_em` 给的是行情快照，**没有 ETF 元数据**（基金管理人、托管人、跟踪指数、上市日期等）。Tushare 的 `fund_basic(market="E")` 是完整的场内 ETF 名录。

### 受影响模块
- `src/advanced_trading_agent/data_agent/collector.py` — 新增 4 个 vendor 实现
- `src/advanced_trading_agent/data_agent/vendor_router.py` — `DataVendor` 枚举加 `TUSHARE`
- `src/advanced_trading_agent/data_agent/vendor_throttle.py` — 加 tushare 节流配置
- `src/advanced_trading_agent/config.py` — `data_vendors` 链加 tushare
- `pyproject.toml` — 新增 `tushare` extra
- `.env.example` — 新增 `TUSHARE_TOKEN`

### 涉及的规约
- [AGENTS.md § 3.2 数据处理可复现](../../AGENTS.md) — Tushare 直连 + LocalCache 写穿，与现有 akshare/baostock 模式一致
- [AGENTS.md § 3.5 工具白名单](../../AGENTS.md) — 通过 `register_vendor_impl` 注册，未注册工具仍然 拒答
- [AGENTS.md § 3.6 配置分层](../../AGENTS.md) — Token 走 env，不入代码

### 量化指标
- **延迟**：Tushare 官网日线接口文档 P50 < 200ms，免费档 200 req/min
- **覆盖**：免费档覆盖 `daily` / `adj_factor` / `fund_basic` / `fund_daily` / `fina_indicator` / `stock_basic` 等
- **成本**：注册即送 100 积分；复权因子需更高积分（按需开通），其余免费档够用

## 决策

**我们将 Tushare Pro 作为 A 股 / ETF 的补充数据源接进 `data_agent/vendor_router.py`，按 akshare/baostock 同款模式实现，不走 MCP 协议。**

具体动作：
1. 在 `DataVendor` 枚举加 `TUSHARE = "tushare"`
2. 在 `collector.py` 实现 4 个函数：`get_daily_tushare` / `get_etf_universe_tushare` / `get_etf_daily_tushare` / `get_financial_tushare`
3. `_tushare_pro()` 用 process-singleton 缓存 `pro_api` 实例（避免重复解析 token）
4. `get_daily_tushare` 默认应用**前复权**（qfq），与 akshare 的 `adjust="qfq"` 默认行为一致；ETFs 走 `fund_daily`，**不**做复权（ETF 不拆份额）
5. `get_financial_tushare` 用 `fina_indicator(ts_code, limit=8)` 拉最近 8 个报告期
6. Tushare 的 `vol` 字段单位是**手（lots）**，归一化时 `× 100` 换算为 shares，与 akshare 的 `volume` 字段对齐
7. `vendor_throttle.py` 加 tushare 默认节流：`min_interval=0.4s`（≈ 150 req/min，留出免费档 200 req/min 的 buffer）、jitter `(0.1, 0.3)`
8. `config.py` 的 `data_vendors` 链：
   - `market_data`: `local_cache,akshare,mootdx,baostock,tushare`
   - `fundamental_data`: `local_cache,baostock,tushare`
   - `etf_data`: `local_cache,akshare,sina,eastmoney,tushare`
9. `pyproject.toml` 的 `[project.optional-dependencies]` 新增 `tushare = ["tushare>=1.4.0"]`，并加入 `data` extra
10. `.env.example` 加 `TUSHARE_TOKEN=` 配置项及说明

### 替代方案

**A. 走 MCP 协议（被否决）**
调研发现 `buuzzy/tushare_MCP` 提供完整的 Tushare MCP 包装，但否决原因：
- 项目 [AGENTS.md § 3.2](../../AGENTS.md) 明确：DataAgent 6 阶段顺序固定，采集/清洗/因子必须确定性执行，LLM 只在 tier1/tier2 已就绪后才介入。MCP 是为 LLM agent 调用工具设计，与本项目 6 阶段流水线架构不匹配
- MCP 包装层（JSON-RPC + 进程间通信）对批量历史数据回补场景比直连慢 2-5 倍
- 项目已经依赖 LocalCache 写穿，多一层 MCP 反而把"工具白名单"和"vendor 路由"两套机制叠加

**B. 把 Tushare 加到 AKShare MCP（被否决）**
ttjslbz001/akshare_mcp_server 已有 AKShare MCP 实现，但项目已经在用 akshare 直连；MCP 包装是冗余层。

**C. 完全替换 akshare/basostock（被否决）**
Tushare 免费档积分制，部分 API 限速更严；多数据源降级链是项目核心竞争力之一，不应替换。

### 影响

**正面：**
- 补齐 A 股复权因子短板，**回测/长期分析**更准
- 财务三表字段标准化，圆桌研判里的"基本面分析"质量提升
- ETF 基础信息完整化（基金管理人/托管人/投资类型），板块研判可叠加 ETF 主题属性

**负面：**
- 引入外部依赖 `tushare` 包（pip 安装风险：Tushare 偶尔会改 API 签名，1.4.x 较稳定）
- Token 配置门槛：用户必须去 tushare.pro 注册拿 token，未配置时降级链自动兜底到 akshare/baostock
- 调用频率约束：免费档 200 req/min，盘后全市场扫描（~5400 只票）需 27 分钟；只扫 ETF 观察池（~300 只）1.5 分钟，可接受

**中和 / 回滚成本：**
- `vendor_router` 已有完整降级链，tushare 永远不在线时，akshare/baostock 仍能工作，**回滚成本 = 删 4 个 register_vendor_impl 行 + 4 个函数定义**
- 通过 `_get_tushare_token()` 抛 `VendorNotConfiguredError` 的设计，未配置 token 时等同于不存在

**需要同步更新的文件：**
- `CHANGELOG.md` — Unreleased 加 Added 条目
- `pyproject.toml` — 已更新
- `.env.example` — 已更新
- `docs/API.md`（待写）— 后续可补 vendor 配置说明

**需要同步更新的 Agent spec：** 无（仅数据层变动，Agent 行为未变）

**测试策略：**
- `tests/test_tushare_collectors.py` 覆盖：mock `_get_tushare`、mock `call_with_vendor_guard`、验证 qfq 计算、vol→volume 单位换算、ETF 不复权、vendor registry 注册、`.env.example` 包含 `TUSHARE_TOKEN`
- 不写 live / network 标记的测试（与项目其他 collector 测试风格一致）

**监控指标：**
- Tushare 在降级链中的命中率（`route_trace` 里 `"vendor": "tushare"` 占比）
- Tushare 频率限制触发次数（通过 `vendor_throttle._STATE` 暴露的 cooldown 时间）
- `adj_factor` API 拉取成功率（圆桌研判使用复权价时）
