# ADR-0019: 圆桌失败直接报错 (fallback → raise)

- **状态**：已接受
- **日期**：2026-08-06
- **决策者**：pi + 用户

## 上下文

[ADR-0018](./0018-roundtable-plan-execute.md) § 2.6 规定 "GraphFlow 失败 → 带
`error_code` 的 fallback result（不抛异常）"。当前实现中
`base_autogen_roundtable.py::_run_autogen_roundtable` 有 4 个 fallback 返回点，
任何 LLM / GraphFlow 失败都静默返回 `RoundtableStatus.FAILED` 的 result：

1. `_build_graph_flow` 抛异常 → `graphflow_build_error`
2. `_collect_team_messages` 返回 graph_error → `timeout_*` / `autogen_stream_error`
3. Moderator 未收敛（无 final JSON）→ `moderator_final_json_missing`
4. `_parse_output` 抛异常 → `moderator_parse_error`

痛点：用户在前端只看到一条 "failed" 状态与自由文本 `error` 字段，LLM 故障、
GraphFlow 拓扑错误、Moderator 未收敛这几类**本质不同的失败**被折叠成同一种
"降级"信号，用户无法明确感知"圆桌没有完成"，错误被静默吞掉。

用户决策（2026-08-06）：LLM / 圆桌失败一律**直接报错**，不静默降级——用户必须
看到明确错误，而不是一个假装成功的失败结果。

## 决策

`_run_autogen_roundtable` 内 4 个 fallback 返回点全部改为抛
`RoundtableRunError`（新异常类，继承 `RuntimeError`，携带结构化
`error_code` + `reason` + `raw_messages` 审计快照）：

```python
class RoundtableRunError(RuntimeError):
    def __init__(self, reason, *, error_code, raw_messages=None):
        ...
```

- GraphFlow 构建失败 → `error_code="graphflow_build_error"`（`raise ... from exc` 保留链）
- 流超时 / 流异常 → `error_code` 取自 graph_error 前缀（`timeout_Ns` / `autogen_stream_error`）
- Moderator 未收敛 → `error_code="moderator_final_json_missing"`
- 解析失败 → `_parse_output_or_fallback` 改名 `_parse_output_or_raise`，
  `error_code="moderator_parse_error"`

**同一语义同步覆盖所有入口**：
- `run_stream`（console SSE 主路径使用的流式变体）内同 4 个失败点同样改为
  抛 `RoundtableRunError`（保留已 yield 的 `status` 事件，不再返回 fallback result）
- `etf_watchlist_autogen.py` 覆写的 `_run_autogen_roundtable`（build/stream 失败）
  同样改为抛 `RoundtableRunError`；其调用方
  `roundtable/etf_watchlist_runner.py::run_watchlist_roundtable` 已有
  `except Exception → RuntimeError` 兜底，无需改动

调用方（web console SSE 流）通过现有 `_drive()` 的 `except BaseException`
兜底捕获 `RoundtableRunError` 并转 SSE `error` 事件推给前端；不再产生
假装成功的 result。

`_build_fallback_result` 方法与 `RoundtableStatus.DETERMINISTIC_FALLBACK` 枚举
**保留**（供确定性降级路径 / 子类覆写使用），但主路径不再调用，加注释说明。

同步修订 ADR-0018 § 2.6 的 "fallback result" 描述为 ADR-0019 语义。

## 替代方案

### A. 保留 fallback result，仅前端增强错误展示
否决：不改变"失败被静默折叠"的根因。前端再怎么渲染，用户依然拿不到
"圆桌根本没跑完"这个明确信号；`error_code` 依赖调用方逐处检查，漏一处就
静默。

### B. 抛通用 `Exception`
否决：丢失结构化 `error_code` / `raw_messages` 审计信息，调用方只能靠
`str(exc)` 猜原因，无法分支处理（如区分超时与未收敛）。

### C. 一半 raise 一半 fallback（按错误类型）
否决：规则不统一，调用方仍然要同时处理异常与 fallback result 两条路径，
复杂度不降反升；"哪些错误可以降级"边界会随迭代漂移。

## 影响

- **正面**：失败路径单一（一律 raise），调用方捕获逻辑唯一；用户看到明确
  错误事件，不再误以为失败是正常结果；审计快照（raw_messages）随异常携带，
  调试不丢上下文。
- **负面**：任何 LLM 抖动都会变成用户可见错误（研究辅助系统可接受）；
  已部署的调用方如果没捕获 `RoundtableRunError` 会冒泡 500——本仓库
  console `_drive()` 已有 `except BaseException` 兜底转 SSE error，
  `etf_watchlist_runner` 已有 `except Exception → RuntimeError` 兜底，均无需改。
- **中和**：回滚成本低——恢复 4 个 `_build_fallback_result` 返回点即可；
  `_build_fallback_result` 本身保留，无删除。
- **需要同步更新的文件**：`harness/AGENT_CONTEXT.md` § 7.4 圆桌 fallback 描述、
  ADR-0018 § 2.6、`CHANGELOG.md`（用户可见变化）。
- **测试策略**：`tests/test_roundtable_fallback.py` 全部失败路径用例改为
  `pytest.raises(RoundtableRunError)` + 断言 `error_code`；新增 3 例覆盖
  build 失败 / 超时 / 未收敛直接抛错。
- **监控指标**：web 日志中 `RoundtableRunError` 出现次数（应当能被用户一眼
  看到并反馈）；不再有 `status=failed` 的"成功"返回。
