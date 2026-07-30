# Advanced Trading Agent 改造方案

状态：Draft  
基线：2026-07-30 当前工作区（包含未提交改动）  
目标：从本机研究原型升级为可审计的多智能体 paper-trading 系统；在全部生产门禁通过前，不接真实券商。

## 1. Problem Statement

当前系统已经具备数据采集、结构化分析、LangGraph 编排、AutoGen Agent、确定性风控、回测和 Web Console，但核心能力没有形成一致闭环：

- 单票入口的 AutoGen 调用参数错误且被静默吞掉，Web 把顺序报告包装成席位发言。
- LangGraph Round 2 只检测矛盾，不执行质询、复议、收敛或主持裁定。
- 热点圆桌的 Moderator 位于 Risk 之前，Risk block 不能否决推荐。
- ETF 圆桌存在 Schema 漂移，真实构造链不可运行。
- 订单入口不强制关联系统决策和人工审批，且信任客户端行情。
- 负数订单能够增加现金或持仓；文件账本没有事务和跨进程一致性。
- 回测、组合回测和 paper broker 使用不同成交与成本规则。
- Point-in-time、缓存 readiness、部署、鉴权、CI 和可观测性未达到生产要求。

## 2. Target State

目标决策链：

```text
DataSnapshot(as_of, manifest, quality)
  -> First-pass specialist reports
  -> ContradictionDetector
  -> RoundtableRuntime
       specialists -> Risk -> Moderator
       directed questions / rebuttals / convergence
  -> Deterministic DecisionPolicy
  -> ProposedDecision
  -> Risk validation against proposed position
  -> HumanApproval
  -> ApprovedDecision (single use)
  -> OrderExecution using trusted MarketSnapshot
  -> Transactional Ledger
```

系统必须明确区分：

- `completed`：真实圆桌完成并生成可验证 transcript。
- `degraded`：部分席位、模型或数据失败，只允许 WATCH/REJECT。
- `failed`：圆桌没有形成有效结果，不得伪装成 AutoGen 成功。
- `deterministic_fallback`：规则结果，只能明确标为非圆桌输出。

## 3. Architectural Decisions

### 3.1 Decision modules

- `RoundtableRuntime` 是唯一圆桌运行 module。它隐藏 AutoGen 事件循环、超时、角色上下文、轮次、终止、错误和 transcript。
- `RoundtableDefinition` 只描述 roster、角色 prompt、允许工具、证据范围和 decoder。
- `DecisionPolicy` 是确定性裁定上限：任何 LLM/Moderator 只能降级，不能越过风险、数据质量或证据规则升级。
- Risk 必须在所有 specialist 之后、Moderator 之前发言；硬风控继续由代码执行。
- 最终仓位产生后再次执行 position/impact 风控，禁止用默认 10% 替代真实建议仓位。

### 3.2 Execution and ledger

- `ExecutionMatcher` 是成交、成本、涨跌停、停牌、流动性和 ETF 溢折价的唯一事实源。
- `PaperBroker` 只负责账户记账，不复制成交规则。
- 下单只接受服务器端生成、人工批准、尚未消费且未过期的 `ApprovedDecision`。
- 行情快照只能由服务器数据 adapter 产生；HTTP 请求不得覆盖成交量、成交额、停牌或涨跌停状态。
- 建立 `LedgerRepository` seam：SQLite adapter 用于本机和测试；公网多 worker 部署前增加 PostgreSQL adapter。JSON/JSONL 只保留导出和审计归档用途。

### 3.3 Data integrity

- `WorkflowInput.from_data_run()` 是 DataAgent 到决策链的唯一转换入口。
- 所有新闻、财务、因子和价格记录必须带 `event_at/available_at/collected_at/source`。
- `available_at` 缺失默认不可用于回测或历史决策；只有明确标记的实时行情例外。
- `LocalMarketCache` 统一 refresh、read、manifest、checksum 和 readiness 语义。

### 3.4 Production posture

- 在 Phase 0-4 完成前，产品固定为 `research` 或 `paper` mode，禁止 live broker adapter。
- `ATA_ENV=production` 时缺少认证、数据库、密钥或 readiness 条件必须启动失败。
- 不把单一共享 Bearer token 视为最终多用户鉴权，但可作为第一阶段封闭部署方案。

## 4. Implementation Plan

每个提交必须独立可回滚，并在提交结束时通过该提交影响范围内的测试。

### Phase 0 - 安全止血与可信基线（阻塞其他所有阶段）

#### Commit 0.1 - 移除明文密钥并建立 secret scanning

- 吊销并轮换已落盘的 LLM 密钥，这是提交外的强制运维动作。
- E2E 脚本只从环境变量读取密钥，缺失时显式 skip/退出。
- 增加 secret scan 配置和 CI 检查，禁止 `sk-*` 等凭据进入工作区提交。
- 验收：仓库扫描无真实密钥；旧密钥调用失败；新密钥不出现在日志和 HTTP body。

#### Commit 0.2 - 为 OrderIntent 建立严格输入不变量

- 使用结构化请求模型验证 finite、严格正数、`shares/notional` 二选一、side、price field、证券代码和最小交易单位。
- 在 `ExecutionMatcher` interface 再做一次领域校验，防止非 HTTP 调用绕过。
- 增加负数、零、NaN、Infinity、同时填写 shares/notional、碎股和超大订单测试。
- 验收：任何非法订单都不会进入 broker，更不会改变现金或持仓。

#### Commit 0.3 - 关闭未经审批的订单入口

- `/api/orders` 暂时只允许查询；提交默认返回 locked，直到 approved-decision 流程完成。
- 删除缺行情时注入可交易成交量/成交额的逻辑。
- 明确响应码和审计事件 `execution_locked`。
- 验收：客户端不能通过构造 payload 改变账户。

#### Commit 0.4 - 生产鉴权 fail closed

- 新增明确环境模式；production 缺少认证配置直接启动失败。
- 本机判断基于 socket peer，不使用可控 Host。
- 仅在配置可信代理时读取 `X-Forwarded-For`。
- 对订单、缓存刷新、圆桌和账户写接口分别限流。
- 验收：伪造 Host/XFF 不能绕过鉴权或限流。

#### Commit 0.5 - 隔离测试数据和修复账户测试红线

- 明确区分“未传 persistence path”和“显式禁用持久化”。
- 全部账户测试使用临时目录或内存 repository，不访问默认账户。
- 清理测试产生的 memory/account 临时文件。
- 验收：账户测试可重复并行运行，不改变开发账户。

#### Commit 0.6 - 建立最低 CI 门禁

- 增加 Python 3.11/3.12 测试、Ruff、secret scan、依赖检查和构建 wheel。
- 给 live E2E、slow、network 测试增加 marker，默认测试严格离线。
- 先修复所有 `F821`、重复字典键和运行时错误，再逐步收紧 style。
- 验收：默认 CI 在固定时间内结束；不能用 timeout 代替失败结果。

### Phase 1 - 稳定领域契约

#### Commit 1.1 - 引入 WorkflowInput 和 DataSnapshot

- 定义 ticker、trade date、as-of、tier data、manifest、quality、errors 的稳定类型。
- 将 DataAgentRun 转换逻辑集中到 `from_data_run()`。
- 保留旧 dict 入口作为一个版本周期的 adapter，并记录弃用告警。
- 验收：pipeline、CLI、Web 对同一 DataAgentRun 构造完全相同的 workflow input。

#### Commit 1.2 - 集中初始化 AgentState

- 用单一 factory 初始化 state，消除调用者维护几十个默认字段。
- 对 `round2_state`、risk checks、approval 和 audit 设置明确初始状态。
- 验收：新增 state 字段只需修改一个 module；旧序列化结果保持兼容。

#### Commit 1.3 - 定义 DecisionEnvelope

- 区分 `ProposedDecision`、`RiskValidatedDecision`、`ApprovedDecision`。
- 每次状态转换记录 decision ID、父 ID、输入 manifest、模型、规则版本和时间。
- 禁止直接修改上一阶段对象。
- 验收：缺失风险验证或审批的 decision 无法进入执行 interface。

#### Commit 1.4 - 修正风险执行顺序

- Risk 1/2 保持前置；先产生 proposed position，再运行 impact/position Risk 3。
- System Agent 只负责解释已计算的确定性上限，不覆盖 Risk 3。
- 不再把 soft risk 写回并覆盖原始 `risk_check_3` 事实。
- 验收：5% 与 10% 建议仓位得到各自风控结果；WATCH/REJECT 不做虚假的建仓冲击检查。

### Phase 2 - 实现可验证的真实圆桌

#### Commit 2.1 - 建立 RoundtableTranscript Schema

- 定义 session、round、turn、role、call ID、input turn IDs、evidence IDs、stance、rebuttals、directed questions、token usage、latency 和 status。
- 定义 termination reason：converged、risk_veto、max_rounds、timeout、failed。
- 验收：任何 UI 席位发言都能追溯到一个真实 Agent call；规则 fallback 没有伪造 call ID。

#### Commit 2.2 - 深化 RoundtableRuntime

- 将 model client、group chat、stream、timeout、错误映射和 transcript 集中到一个 module。
- `timeout_seconds` 必须真实约束运行；断开 SSE 时取消任务。
- failure/degraded 不再使用成功状态。
- 验收：三个最小 definition 共用同一 runtime；异常和超时均产生显式失败状态。

#### Commit 2.3 - 单票 tracer-bullet 真圆桌

- 只先迁移单票路径，roster 固定为 Market、Event、Analysis、Backtest、Risk、Moderator。
- 每席获得受限证据视图，并能引用前序 turn；禁止靠模型常识补行情。
- 把圆桌放到最终决策之前，删除事后 merge 路径。
- 验收：recording fake model 驱动真实 runtime，断言独立调用次数、跨席输入和 transcript；结果实际影响最终决策。

#### Commit 2.4 - 实现冲突驱动的 Round 2

- ContradictionDetector 输出 conflict IDs 和涉及席位。
- Moderator 为每个未解决 conflict 生成下一轮定向问题。
- 只有涉及席位进入复议；输出 `responds_to`、`evidence_ids` 和 stance change。
- 连续两轮无立场变化或 conflicts 清零时终止。
- 验收：至少覆盖“冲突解决”“未解决降级”“Risk veto”“最大轮数”四条路径。

#### Commit 2.5 - 接入条件专家席位

- Policy、HotMoney、Unlock 只在结构化信号满足条件且有 evidence 时加入。
- 数据不足不创建席位，避免无证据发言；原因进入 transcript。
- 验收：相同输入得到确定性 roster；缺 evidence 不调用 specialist 模型。

#### Commit 2.6 - 修复并迁移 ETF/热点圆桌

- ETF 使用真实 Schema 字段并迁移到统一 runtime。
- 热点改为 specialists -> Risk -> Moderator，Risk block 必须确定性排除候选。
- 禁止候选为空时用模型常识生成 ETF；改为 degraded/no-candidate。
- 验收：真实 candidate -> agents -> transcript -> decision 集成测试通过。

#### Commit 2.7 - 实时 SSE transcript

- Web 直接消费 runtime event stream，不再会后回放报告。
- 前端只把带 Agent call/turn ID 的消息显示为圆桌发言。
- 明确展示 degraded、failed、fallback 和 termination reason。
- 验收：慢模型测试可逐 turn 收到 SSE；客户端断开后后台模型任务被取消。

### Phase 3 - 统一执行与事务账本

#### Commit 3.1 - 统一回测成交规则

- BacktestEngine 和 PortfolioBacktest 所有入场/离场通过 `ExecutionMatcher`。
- 删除固定 22bps 和重复涨跌停/流动性逻辑。
- 验收：相同 intent/snapshot 在单票回测、组合回测、paper broker 得到相同成交与成本。

#### Commit 3.2 - 建立 LedgerRepository 与 SQLite adapter

- 事务保存账户、持仓、订单、fill 和 decision linkage。
- 增加版本号、唯一 idempotency key 和原子提交。
- JSON/JSONL 迁移为只读导入与审计导出。
- 验收：写盘失败整体回滚；重复请求只产生一个订单；损坏数据库令 readiness 失败。

#### Commit 3.3 - 建立可信 MarketSnapshot adapter

- 下单时按 decision 的 ticker/trade date 从服务器缓存读取快照。
- 校验新鲜度、source、manifest、停牌、涨跌停、成交额和 ETF 溢折价。
- 验收：客户端不能覆盖快照；过期或缺失快照 fail closed。

#### Commit 3.4 - 建立一次性 ApprovedDecision 执行

- 审批记录必须包含 reviewer、时间、允许仓位、过期时间和 decision hash。
- 订单事务内校验并消费 approval，防止重放和超仓。
- 验收：未审批、过期、已消费、篡改或仓位超限全部拒绝。

#### Commit 3.5 - PostgreSQL adapter 与并发测试

- 生产 adapter 使用数据库事务和行版本控制。
- 多 worker 同时下单、审批和 mark-to-market 不丢更新。
- 验收：并发测试和故障注入通过后才允许多 worker。

### Phase 4 - Point-in-time 与缓存一致性

#### Commit 4.1 - 接通 available-at 校验

- 采集层为所有历史数据记录可用时间和供应商版本。
- WorkflowInput 和 BacktestDatasetBuilder 在读取时执行统一 PIT policy。
- 缺少 available-at 默认拒绝进入历史分析。
- 验收：构造未来公告、晚发布财报和回填新闻时均被排除。

#### Commit 4.2 - 建立 LocalMarketCache module

- 统一 refresh/read/readiness/manifest/checksum。
- build-cache CLI 只构造 refresh plan，不直接写底层文件。
- 删除与 local_cache 重复的 BaoStock 和 parquet 编排。
- 验收：所有入口对同一缓存得到相同 readiness 结果。

#### Commit 4.3 - 数据新鲜度驱动决策上限

- 将缺失、partial、stale、corrupt 映射为确定性的 WATCH/REJECT 上限。
- System Agent 只解释限制，不得升级。
- 验收：数据降级测试不依赖 LLM 输出仍能得到稳定结论。

#### Commit 4.4 - 回测数据集与策略验证门禁

- 固定 universe、基准、交易日历、成本版本和数据 manifest。
- 补充 IC/ICIR、滚动窗口、样本外、换手、容量和 survivorship-bias 报告。
- 验收：无法复现或样本不足的策略不能进入推荐 rubric。

### Phase 5 - 生产化与封闭试运行

#### Commit 5.1 - 可复现构建

- 补齐 Web 依赖，重新生成跨平台 lock。
- 增加容器构建、非 root 用户、只读根文件系统和显式数据卷。
- 验收：从空环境仅使用 lock 可启动并运行 smoke tests。

#### Commit 5.2 - Liveness、readiness 和 metrics

- Liveness 只检查进程；readiness 检查数据库、缓存新鲜度、账本写入和必要配置。
- 添加请求延迟、LLM 成本/错误、数据源降级、SSE、订单拒绝和 ledger commit 指标。
- 验收：依赖故障能令 readiness 失败并触发告警。

#### Commit 5.3 - 后台任务与并发模型

- 缓存刷新和长分析进入受控任务队列。
- 修复线程直接写 asyncio.Queue；支持超时、取消、single-flight 和任务状态查询。
- 验收：并发请求不阻塞 event loop，断线和关闭可回收任务。

#### Commit 5.4 - 备份恢复与审计

- 定义数据库备份、恢复点、订单审计保留、日志脱敏和密钥轮换流程。
- 演练账户恢复、重复消息、部分依赖故障和回滚。
- 验收：恢复后账户、持仓、订单与 approval linkage 对账一致。

#### Commit 5.5 - 封闭 paper-trading soak test

- 连续运行至少 20 个交易日，只执行 paper orders。
- 记录数据可用率、圆桌失败率、决策稳定性、延迟、成本、拒单和账本差异。
- 验收：零账本差异、零审批绕过、零伪成功圆桌，SLO 达标后再评估下一阶段。

## 5. Testing Decisions

测试只穿过 module interface 验证外部行为，不依赖私有字段或预制最终消息来证明运行成功。

必须新增的测试层：

- 领域属性测试：订单数值、仓位、现金、成本和风险不变量。
- Roundtable recording-client 集成测试：真实 Agent 调用、跨席上下文、复议、收敛、超时和 veto。
- Workflow contract 测试：DataSnapshot 到 DecisionEnvelope 的状态转换。
- PIT 回归测试：未来数据、缺失 available-at、缓存回填和交易日边界。
- Repository 并发/故障注入测试：幂等、回滚、损坏、重启和多 worker。
- Web 安全测试：认证、可信代理、限流、审批重放、快照伪造和 SSE 取消。
- 少量带真实供应商/LLM 的定时 E2E；凭据只来自 CI secret，结果不作为默认单元测试前提。

阶段门禁：

```text
Phase 0: offline unit tests + ruff runtime errors + secret scan 全绿
Phase 1: workflow contract 全绿
Phase 2: real roundtable integration 全绿，禁止伪 success
Phase 3: ledger fault/concurrency tests 全绿
Phase 4: PIT and reproducible backtest tests 全绿
Phase 5: build/readiness/recovery/soak gates 全绿
```

## 6. Out of Scope

- 在本方案完成前接入真实券商或自动实盘下单。
- 高频、逐笔或微秒级撮合。
- 同时重写全部前端视觉样式。
- 为追求“多智能体”而增加无独立证据、无独立工具的席位。
- 机械拆分所有大文件或把四类分析 Agent 合并成 callback-heavy 通用 runner。
- 在 paper-trading 可靠性未验证前优化策略收益。

## 7. Delivery Order

依赖关系：

```text
Phase 0 -> Phase 1 -> Phase 2
                |       |
                v       v
              Phase 3 <-+
                |
                v
              Phase 4 -> Phase 5
```

建议第一轮实施只领取 Commit 0.1-0.6。安全基线未通过前，不并行开发订单执行和圆桌 UI，以免在不可信基础上继续扩展行为面。
