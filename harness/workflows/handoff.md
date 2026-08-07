# 子 agent 交接 · Handoff 工作流

> 适用：主会话（coordinator）把工作交给 5 人团队（scout / architect / implementer /
> verifier / reviewer）时的委派与交接约定。
> 对应规约：[AGENTS.md § 12 Sub-agent 工作流](../../AGENTS.md)。
> 角色 prompt：`~/.pi/agent/agents/*.md`（全局，5 个角色 + `_shared.md` 共享价值观）。
> **必读**：[`harness/AGENT_CONTEXT.md`](../AGENT_CONTEXT.md)（5 分钟项目快照）

## 1. 委派梯子（挑最低档）

| 场景 | 派谁 | 不派 |
|------|------|------|
| 单点查询（一个 grep/read 能答） | 自己 | 任何 agent |
| 宽搜索 / 摸底 | `scout` | — |
| 多文件设计 / 触发 ADR | `architect`（复杂先 `scout`） | 直接 implementer |
| 小改动（typo / 1-2 行 / 纯 doc） | `implementer` 直派 | architect |
| 跑测试 / 复现 bug / 确认修复 | `verifier` | reviewer |
| 静态审查（PR 前 / 实现后） | `reviewer`（两轴：Spec + Quality） | verifier |
| 多文件实现 | scout → architect → implementer → verifier → reviewer 全链 | 跳步 |

## 2. 任务书要素（写给陌生人）

- 工作目录（绝对路径）
- 必读清单（`harness/AGENT_CONTEXT.md` 必列，其余只列本任务相关文件）
- 要做的事（步骤化 + 每步验收）
- 不要做（角色红线，如 reviewer 不改代码、implementer 不 push）
- 要求"输出严格按你 system prompt 里的 Output Schema"
- 有前置依赖时给足上下文（`{previous}` 只传压缩摘要，别传原始报告）

## 3. 交接链（每个下游消费上游的 schema）

```
scout ──报告──▶ architect ──plan──▶ implementer ──handoff──▶ verifier ──verdict──▶ reviewer
```

- **缺字段 = 交接失败**：下游收不到 required 字段就 STOP 反馈，不要"脑补续写"。
- **implementer → verifier**：verifier 不信任 implementer 的自证，必须重跑。
- **verifier → reviewer**：reviewer 静态审查时以 verifier 的动态结果作事实基础。
- **失败升级**：子 agent 失败 → 编排者带全上下文重派一次 → 再失败升级到人。

## 4. 成本纪律

- 链式很贵（每步一个新进程，`{previous}` 会累积）——中小改动默认
  implementer + 自证（需要时加 reviewer）；全链留给真正多文件的活。
- 每个 agent 结束必须报 `~Xk in / ~Yk out`，编排者记账并在收尾时给用户看总成本。
- 并行写作 agent 必须文件集互斥；并行结果逐份按 Output Schema 校验。

## 5. 不该用子 agent

- 生产实时决策（走 LangGraph + `risk/hard_risk.py`）
- 硬风控代码生成（走 ADR 流程）
- 数据采集 / 实时账户撮合（走 `data_agent/` / `account/` + `execution/`）

> 核心原则：子 agent 只做研究和工程实现，不参与生产决策路径。

## 6. 派单前自检（checklist）

- [ ] 任务书含：工作目录 / 必读清单 / 步骤化任务 / 不要做 / 要求按 Output Schema 输出
- [ ] 必读清单第一项是 `harness/AGENT_CONTEXT.md`
- [ ] 挑了最低委派档（能自己做的不派；小改动直派 implementer）
- [ ] 并行写作的 agent 文件集互斥
- [ ] 提醒了 agent 按仓库规约激活 venv（Windows）
- [ ] 收结果时要求引用实际命令输出，缺证据打回一次
- [ ] 记账每个 agent 的 `~Xk in / ~Yk out`，收尾给用户看总成本
