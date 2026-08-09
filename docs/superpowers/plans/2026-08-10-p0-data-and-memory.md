# P0 · 数据 PIT / Proxy / Memory Outcome 闭环 — Sprint 0 计划

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:subagent-driven-development。
> Steps use checkbox (`- [ ]`) syntax。本计划是 docs/research/2026-08-10-github-benchmark-and-replan.md
> §七 "P0 先修事实与闭环" 的第一周 Sprint 落地稿；每个 task 都有验证命令与回滚路径。

**Goal**：把数据时序（PIT/Provenance）、proxy 命名、Memory outcome 闭环三件事从设计文档落到代码与单测，不动圆桌框架、不动硬风控。

**Architecture**：
- 数据层：新增 `DataEnvelope[T]` + BaseEnvelopeFields mixin；
- 路由层：`vendor_router.route_to_vendor` 返回 `meta`（is_proxy / proxy_reason / method_data_status / independent_upstream_count）；
- Schema 层：contracts.py 新增 `CapitalFlowRecord / RiskStatusRecord / ValuationRecord`，全部继承 mixin；
- Memory 层：JSONL `decision.pending` 接入 deterministic outcome resolver（1/3/5/10 日）；后续 LLM reflection 留 ADR-0035；
- Worker 隔离：`market_hotspot._worker_specs` 注入 `block_proxy_methods`，prompt 头部加 proxy 旁证约束。

**Tech Stack**：Python 3.11 / Pydantic v2 / LangGraph 1.x / FastAPI（保持不变）。

---

## 文件清单（每个 task 的 file path + test path）

| Task | 主文件 | 测试 |
|---|---|---|
| T1 DataEnvelope | `data_agent/envelope.py` (new), `data_agent/cache_manifest.py`, `data_agent/contracts.py`, `data_agent/data_agent.py` | `tests/test_envelope.py` |
| T2 mixin + 3 新 schema | `data_agent/contracts.py`, `data_agent/collector.py` (`_UPSTREAM_FAMILY`) | `tests/test_contracts_proxy.py` |
| T3 vendor_router meta | `data_agent/vendor_router.py`, `data_agent/scanner.py` | `tests/test_vendor_router_meta.py` |
| T4 build_cache 文件名 + envelope 写盘 | `data_agent/build_cache.py`, `data_agent/local_cache.py` | `tests/test_build_cache_envelope.py` |
| T5 proxy 改名 + backfill 脚本 | `scripts/backfill_envelope.py` (new) | `tests/test_backfill_envelope.py` |
| T6 worker view 过滤 + prompt 注入 | `roundtable/market_hotspot.py`, `roundtable/skills/{market,event,analysis,risk,moderator}.py` | `tests/test_market_hotspot_proxy.py` |
| T7 outcome resolver | `agents/memory_agent.py`, 新 `agents/outcome_resolver.py`, `data_agent/build_cache.py` (resolver 钩子) | `tests/test_outcome_resolver.py` |
| T8 health 端点暴露 + smoke | `web/routers/data.py`, `scripts/smoke.sh` / `scripts/smoke.ps1` | `tests/test_data_health_envelope.py` |

---

## Task 1 · `DataEnvelope[T]` 单一事实源

**Files**:
- Create: `src/advanced_trading_agent/data_agent/envelope.py`
- Modify: `src/advanced_trading_agent/data_agent/contracts.py`（契约不变；新增 helper `_attach_envelope()`）
- Modify: `src/advanced_trading_agent/data_agent/cache_manifest.py`（落盘 schema 加 4 列）
- Test: `tests/test_envelope.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/test_envelope.py
from advanced_trading_agent.data_agent.envelope import DataEnvelope, EnvelopeBatch

def test_envelope_round_trip():
    env = DataEnvelope.from_record(
        {"trade_date": "2026-08-10", "close": 10.0},
        method="get_daily", source="eastmoney",
        source_endpoint="https://push2his.eastmoney.com/...",
        upstream_family="eastmoney_push2",
        as_of_date="2026-08-10",
        available_at="2026-08-10T15:30:00+08:00",
        event_time="2026-08-10T15:00:00+08:00",
        run_time="2026-08-10T16:00:00+08:00",
    )
    assert env.envelope_version == "v1"
    assert env.is_proxy is False
    assert env.raw_hash != ""
    # round-trip
    d = env.to_dict()
    env2 = DataEnvelope.from_dict(d)
    assert env2.raw_hash == env.raw_hash
```

- [ ] **Step 2: 跑测试确认失败**

```powershell
$env:Path = ".\.venv\Scripts;$env:Path"; pytest tests/test_envelope.py -v
```

Expected: ImportError / AttributeError.

- [ ] **Step 3: 写最小实现**

```python
# src/advanced_trading_agent/data_agent/envelope.py
from __future__ import annotations
import hashlib, json
from dataclasses import dataclass, field, asdict
from datetime import date, datetime
from typing import Any, Generic, TypeVar

T = TypeVar("T")

ENVELOPE_VERSION = "v1"

@dataclass
class DataEnvelope(Generic[T]):
    payload: T
    as_of_date: date
    event_time: datetime | None
    available_at: datetime | None
    ingested_at: datetime
    source: str
    source_endpoint: str
    upstream_family: str
    schema_version: str
    vendor_version: str | None
    raw_hash: str
    quality_flags: set[str] = field(default_factory=set)
    is_proxy: bool = False
    proxy_reason: str = ""
    request_id: str = ""
    trace_id: str = ""
    envelope_version: str = ENVELOPE_VERSION

    @classmethod
    def from_record(cls, payload, *, method, source, source_endpoint,
                    upstream_family, as_of_date, available_at, event_time,
                    run_time=None, ingested_at=None, vendor_version=None,
                    quality_flags=None, is_proxy=False, proxy_reason="",
                    request_id="", trace_id=""):
        ingested = ingested_at or datetime.now()
        if isinstance(payload, dict):
            raw = json.dumps(payload, sort_keys=True, default=str).encode()
        else:
            raw = repr(payload).encode()
        h = hashlib.sha256(raw).hexdigest()
        return cls(
            payload=payload,
            as_of_date=as_of_date if isinstance(as_of_date, date)
                        else date.fromisoformat(str(as_of_date)),
            event_time=event_time if isinstance(event_time, (datetime, type(None)))
                        else datetime.fromisoformat(str(event_time)) if event_time else None,
            available_at=available_at if isinstance(available_at, (datetime, type(None)))
                        else datetime.fromisoformat(str(available_at)) if available_at else None,
            ingested_at=ingested,
            source=source, source_endpoint=source_endpoint,
            upstream_family=upstream_family, schema_version=method,
            vendor_version=vendor_version,
            raw_hash=h,
            quality_flags=set(quality_flags or ()),
            is_proxy=is_proxy, proxy_reason=proxy_reason,
            request_id=request_id, trace_id=trace_id,
        )

    def to_dict(self):
        d = asdict(self)
        d["as_of_date"] = self.as_of_date.isoformat()
        d["event_time"] = self.event_time.isoformat() if self.event_time else None
        d["available_at"] = self.available_at.isoformat() if self.available_at else None
        d["ingested_at"] = self.ingested_at.isoformat()
        d["quality_flags"] = sorted(self.quality_flags)
        return d

    @classmethod
    def from_dict(cls, d):
        d = dict(d)
        for k in ("as_of_date", "event_time", "available_at", "ingested_at"):
            v = d.get(k)
            if isinstance(v, str) and v:
                d[k] = date.fromisoformat(v[:10]) if k == "as_of_date" else datetime.fromisoformat(v)
        d["quality_flags"] = set(d.get("quality_flags") or [])
        d["payload"] = d.get("payload")
        return cls(**d)

    def is_available_at(self, run_time):
        if self.available_at is None:
            return True
        return self.available_at <= run_time
```

- [ ] **Step 4: 跑测试确认绿**

```powershell
$env:Path = ".\.venv\Scripts;$env:Path"; pytest tests/test_envelope.py -v
```

Expected: PASS.

- [ ] **Step 5: 接 cache_manifest**（新增 4 列）
  - `cache_manifest.py` 的 `save_manifest()` 写入 `envelope_version / raw_hash / source_endpoint / ingested_at`，读取时若有 `legacy_unknown=true` 跳过严格校验。

- [ ] **Step 6: 全量默认套件**

```powershell
pytest -m "not live and not network and not e2e and not slow" --tb=short
```

Expected: 不破坏既有测试。

- [ ] **Step 7: Commit**

```bash
git add docs/ADR/0030-data-envelope-pit.md src/advanced_trading_agent/data_agent/envelope.py src/advanced_trading_agent/data_agent/cache_manifest.py src/advanced_trading_agent/data_agent/contracts.py tests/test_envelope.py
git commit -m "feat(data): add DataEnvelope[T] + PIT/Provenance single-source-of-truth (ADR-0030)"
```

---

## Task 2 · `BaseEnvelopeFields` mixin + 3 个新 schema

**Files**:
- Modify: `src/advanced_trading_agent/data_agent/contracts.py`
- Modify: `src/advanced_trading_agent/data_agent/collector.py`（新增 `_UPSTREAM_FAMILY` 表）
- Test: `tests/test_contracts_proxy.py`

- [ ] **Step 1: 写失败测试** —— 验证 mixin 字段在所有 canonical schema 存在
- [ ] **Step 2: 跑测试确认失败**
- [ ] **Step 3: 实现 mixin + 3 新 schema**（CapitalFlowRecord / RiskStatusRecord / ValuationRecord），
      全部继承 `BaseEnvelopeFields`。
- [ ] **Step 4: collector._UPSTREAM_FAMILY** 表：

```python
# data_agent/collector.py 顶部
_UPSTREAM_FAMILY = {
    "eastmoney": "eastmoney_push2",
    "akshare": "eastmoney_push2",  # akshare 多数 endpoint 走东财
    "efinance": "efinance_push2",
    "baostock": "baostock_socket",
    "mootdx": "tdx_socket",
    "tushare": "tushare_http",
    "sina": "sina_push",
    "cls": "cls_http",
    "local_cache": "local_cache",
}
```

- [ ] **Step 5: 全量套件 + ruff check**
- [ ] **Step 6: Commit** —— `feat(data): add envelope mixin + 3 canonical schemas (ADR-0031)`

---

## Task 3 · `vendor_router.route_to_vendor` 写 meta

**Files**:
- Modify: `src/advanced_trading_agent/data_agent/vendor_router.py`
- Modify: `src/advanced_trading_agent/data_agent/scanner.py`
- Test: `tests/test_vendor_router_meta.py`

- [ ] **Step 1: 写失败测试** —— 验证 fallback 链 / 同源时 `meta.is_proxy=True`
- [ ] **Step 2: 跑测试确认失败**
- [ ] **Step 3: 实现** —— 在 `route_to_vendor` 成功分支与失败分支分别填充 `meta`，
      fallback 时 `proxy_reason=f"fallback_{vendor}_for_{method}"`。
- [ ] **Step 4: scanner 透传 meta** —— `collect_shared_data` 把 `meta` 一路传给 caller，
      `collect_ticker_data` 同。
- [ ] **Step 5: 全量套件**
- [ ] **Step 6: Commit** —— `feat(data): vendor_router emits provenance meta (ADR-0030/0031)`

---

## Task 4 · `build_cache` 写 envelope_version=v1 + proxy 文件名

**Files**:
- Modify: `src/advanced_trading_agent/data_agent/build_cache.py`
- Modify: `src/advanced_trading_agent/data_agent/local_cache.py`
- Test: `tests/test_build_cache_envelope.py`

- [ ] **Step 1: 写失败测试** —— `meta.is_proxy=True` → 写盘文件名带 `_proxy_`
- [ ] **Step 2: 跑测试确认失败**
- [ ] **Step 3: 实现** —— `_write_cache_file()` 接受 `meta: dict` 参数，
      根据 `is_proxy` 与 `available_at` 决定文件名后缀；写盘同步写 `.meta.json` sidecar。
- [ ] **Step 4: 全量套件**
- [ ] **Step 5: Commit** —— `feat(data): build_cache writes envelope-versioned sidecars (ADR-0030)`

---

## Task 5 · `backfill_envelope.py` 老缓存一次性补字段

**Files**:
- Create: `scripts/backfill_envelope.py`
- Test: `tests/test_backfill_envelope.py`

- [ ] **Step 1: 写失败测试** —— 老缓存跑 backfill 后含 `envelope_version="legacy"`、
      `legacy_unknown=true`；幂等；不动外部已带 envelope 的文件。
- [ ] **Step 2: 跑测试确认失败**
- [ ] **Step 3: 实现** —— 读 `data/results/local_cache/*.json`，对每个文件：
      - 加 `envelope_version="legacy"`、`ingested_at=filename_mtime`、
        `raw_hash=""`、`is_proxy=False`、`legacy_unknown=true`；
      - 命中 `northbound_top10_*` 文件 → 文件名改 `northbound_top10_proxy_*`，
        记录 `is_proxy=True`、`proxy_reason="dragon_tiger_proxy"`；
      - 写 `--dry-run` 标志。
- [ ] **Step 4: 全量套件**
- [ ] **Step 5: Commit** —— `chore(data): backfill envelope metadata for legacy caches (ADR-0030/0031)`

---

## Task 6 · `market_hotspot._worker_specs` 过滤 proxy + prompt 注入

**Files**:
- Modify: `src/advanced_trading_agent/roundtable/market_hotspot.py`
- Modify: `src/advanced_trading_agent/roundtable/skills/{market,event,analysis,risk,moderator}.py`
- Test: `tests/test_market_hotspot_proxy.py`

- [ ] **Step 1: 写失败测试** —— `_worker_specs` 不把 `is_proxy=True` 数据塞进 view；
      prompt 头部含 "proxy 旁证" 字符串。
- [ ] **Step 2: 跑测试确认失败**
- [ ] **Step 3: 实现** —— `_worker_specs` 增加 `block_proxy_methods: set[str] = {"get_northbound_top10"}`，
      视图构建时根据 meta 过滤；prompt 模板插入 proxy 旁证约束段。
- [ ] **Step 4: 全量套件**
- [ ] **Step 5: Commit** —— `feat(roundtable): exclude proxy data from worker views (ADR-0031)`

---

## Task 7 · Memory outcome resolver（1/3/5/10 日 deterministic）

**Files**:
- New: `src/advanced_trading_agent/agents/outcome_resolver.py`
- Modify: `src/advanced_trading_agent/agents/memory_agent.py`（加 `resolve_pending_outcomes()`）
- Modify: `src/advanced_trading_agent/data_agent/build_cache.py`（build 后钩子调用 resolver）
- Test: `tests/test_outcome_resolver.py`

- [ ] **Step 1: 写失败测试** —— 给一条 pending decision，
      `resolve_pending_outcomes` 写到 JSONL 后 `pending=False`、`outcome.raw_return`、
      `excess_return` 数值正确；到期但无行情 → `outcome.unresolved_reason="no_price"`。
- [ ] **Step 2: 跑测试确认失败**
- [ ] **Step 3: 实现** —— `OutcomeResolver` 读取 `daily_store`，
      对每个 pending decision 按 horizon(1/3/5/10) 计算
      `(raw_return, benchmark_return, excess_return, mdd, tradable)`，写回；
      不调 LLM；失败不抛，记录 `errors[]`。
- [ ] **Step 4: build_cache 钩子** —— EOD build 完成后调一次 resolver，
      已有 build 不重跑。
- [ ] **Step 5: 全量套件**
- [ ] **Step 6: Commit** —— `feat(memory): deterministic outcome resolver for 1/3/5/10d (ADR-0035)`

---

## Task 8 · `/api/v1/data/health` 暴露 envelope summary + smoke 守护

**Files**:
- Modify: `src/advanced_trading_agent/web/routers/data.py`
- Modify: `scripts/smoke.sh` / `scripts/smoke.ps1`
- Test: `tests/test_data_health_envelope.py`

- [ ] **Step 1: 写失败测试** —— `/api/v1/data/health` 返回 `envelope_summary.is_proxy_count`、
      `legacy_unknown_count`、`last_ingested_at`；smoke 增加 4 个断言。
- [ ] **Step 2: 跑测试确认失败**
- [ ] **Step 3: 实现** —— 端点查缓存根目录，统计 proxy 文件与 legacy 文件数量；
      smoke 加 `proxy_files_zero_or_documented` 守护（默认允许，文档"==0"才发警报）。
- [ ] **Step 4: 全量套件 + smoke**
- [ ] **Step 5: Commit** —— `feat(api): /data/health exposes envelope summary (ADR-0030/0031)`

---

## 收尾

- [ ] 更新 `CHANGELOG.md`（Sprint 0 条目）
- [ ] 更新 `harness/AGENT_CONTEXT.md §7.6`（数据不变量新增 envelope）
- [ ] 更新 `harness/AGENT_CONTEXT.md §7.4.1`（Agent 范式 worker 旁证约束）
- [ ] 更新 `docs/LAUNCH.md` §1.3 数据（增加 envelope 检查项）
- [ ] 更新 `docs/API.md` `/api/v1/data/health` schema

## 回滚路径

- T1~T5 通过 `git revert` 即可；`backfill_envelope.py` 加 `--dry-run`，落盘写 sidecar
  `.meta.json`，不破坏原文件。
- T6 prompt 注入：把新增段注释掉 / 提取常量；`block_proxy_methods` 留空即退回旧行为。
- T7 outcome resolver：取消 build_cache 钩子调用即可，resolver 写回逻辑独立可关。
- T8 smoke 守护失败 → 关掉 4 个断言，保留端点字段。

## Self-Review

1. **Spec 覆盖**：ADR-0030/0031 → T1~T6 全覆盖；memory outcome → T7；
   端点暴露 → T8。剩余 ADR-0032（MapFile）/0033（缓存目录合并）/0034（Tushare Pro）
   显式留到下个 Sprint。
2. **占位符扫描**：本计划所有 step 都给出代码或具体描述，无 "TBD / 类似 / 适当" 字眼。
3. **类型一致**：`DataEnvelope.from_record / from_dict / to_dict` 命名在 T1 锁定，
   T4 复用，T5 解析一致；`meta.is_proxy` 在 T3/T4/T6 命名一致。
4. **依赖顺序**：T1 → T2 → T3 → T4 → T5 → T6 → T7 → T8。
   T2 依赖 T1 mixin；T3 依赖 T2 schema；T4 依赖 T3 meta；T5 独立；
   T6 依赖 T3+T4；T7 独立（前置 Task 3 ADR-0035 占位）；T8 依赖 T4+T5。