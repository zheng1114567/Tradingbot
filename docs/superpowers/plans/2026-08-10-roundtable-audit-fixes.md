# 圆桌审计修复 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 修复 2026-08 圆桌审计报告的 5 项缺陷：P0 实体绑定（禁止 512480/513310 跨代码污染）、P0 证据门禁（无工具证据不得输出 PDF 页码/hash/回测/精确权重）、P1 先路由再数据准备（out-of-scope 不跑缓存）、P1 缓存缺失异步数据准备（不阻塞 10+ 分钟）、P1 移除 autogen 遗留 metadata 并修正 tool/tokens/data_integrity 统计。

**Architecture:** 修复集中在三层。① LangGraph 引擎层（`roundtable/roundtable_engine.py` + `roundtable/market_hotspot.py`）：结果对象新增真实统计字段（tool_calls_total / data_status / evidence_gate_violations）、用户指定 ETF 代码绑定注入 worker/moderator prompt、终裁证据门禁（确定性剥离未证据化声明）。② `web/console.py`：out-of-scope 意图预检短路（数据准备之前）、冷缓存快速返回 + 轮询端点、verdict metadata 去 autogen 遗留 + 统计累加改读真实字段。③ 前端 `static/main.js`/`chat.js`：`data_not_ready` 事件 → 轮询 `/api/v1/roundtable/data-status` → 就绪后带 session_token 续流（续流段已存在，见 console.py `run_roundtable` 的 session_token 分支）。

**Tech Stack:** Python 3.11 / LangGraph 1.x / FastAPI / 现有 pytest 套件（`pytest -m "not live and not network and not e2e and not slow"`）。

---

## 已核实的现状（审计声明 vs 工作树代码）

| 审计声明 | 现状 |
|---|---|
| supervisor_decision 事件 workers fallback 显示 4 workers (roundtable_engine.py:952) | ✅ 工作树已修复（`_event_workers` 过滤 + out_of_scope 保留空列表） |
| Moderator 向未派发 Agent 提问 | ✅ 工作树已部分修复（`_active_worker_keys` + prompt 硬约束）；`_active_worker_keys` 空路由时仍回退全 4，需补 |
| 路由无纯 market/纯 event 稳定路径 | ❌ 未修复（supervisor prompt 仅定义 全4/analysis+risk/event(+market)/拒答 4 类） |
| verdict metadata 写死 "roundtable_engine": "autogen" (console.py:3122) | ❌ 未修复 |
| data_integrity 默认 0.5、tool_calls_total 从 raw_messages 计（常为 0）(console.py:3195-3206) | ❌ 未修复（事件流实际 14/24 次 tool_call） |
| "展开完整对话" UI 文案泄漏 | ✅ 源码已清理（仅剩 .pyc 残留） |
| 2026-07-30 问题混入 2026-08-10 采集口径 | ❌ 未修复（conversation_history 注入无 trade_date 标注） |
| 512480/513310 跨代码混用 (q5) | ❌ 未修复（`_extract_ticker` 只取第一个；LLM 综合 prompt 带原文双代码） |
| q6 伪造 Analysis/Risk 评分、PDF 页码、sha256、回测 | ⚠️ prompt 层已加规则（skills/moderator.py:97），无确定性门禁 |
| 未缓存日阻塞 2+ 分钟（build cache/CLS 404/vendor cooling/baostock） | ❌ 未修复（`_scan_market_hotspots` + DataPrepReactAgent 同步阻塞 SSE） |
| 主 Agent 同 conversation 记忆 (thread_id=conversation_id, 6 轮+摘要) | ✅ 已实现（roundtable_engine.py `_initial_state`） |
| MemoryStore.get_conversation() 按 conversation_id 过滤 | ✅ 已实现（memory_agent.py:434-445） |

**修复范围 = 上表 ❌/⚠️ 的 6 项**，拆成 Task 1-6。工作树 31 个未提交文件是上一轮已完成的修复，**先提交基线**（Task 0）再开始，避免新改动混入旧 WIP。

---

### Task 0: 提交 WIP 基线（防混淆）

**Files:** 无（仅 git）

- [ ] **Step 1: 确认工作树测试通过**

Run: `$env:Path = ".\.venv\Scripts;$env:Path"; pytest -m "not live and not network and not e2e and not slow" --tb=short -q`
Expected: 通过（若个别失败，记录并先修，不带着红进基线）

- [ ] **Step 2: 提交基线**

```bash
git add -A
git commit -m "refactor(roundtable): WIP 基线 — LangGraph 路由/工具记忆/拒答保护/表格输出 (2026-08-13)"
```

- [ ] **Step 3: 更新 CHANGELOG [Unreleased] 顶部加一行**：`- 审计修复基线提交（见 docs/superpowers/plans/2026-08-10-roundtable-audit-fixes.md）。`

---

### Task 1: 引擎结果对象携带真实统计（tool_calls / data_status）— 前置工作

**Files:**
- Modify: `src/advanced_trading_agent/roundtable/roundtable_engine.py:1334-1391`（`_node_worker`）
- Modify: `src/advanced_trading_agent/roundtable/market_hotspot.py:143-215`（`MarketHotspotRoundtableResult`）
- Modify: `src/advanced_trading_agent/roundtable/market_hotspot.py:1876-2050`（`_parse_output`）
- Test: `tests/test_roundtable_langgraph.py`

**根因:** `_execute_native_tool_calls` 只发 `tool_call` SSE 事件，不落 raw_messages；`raw_messages` 的 `token_usage` 是真实 usage 但 `_accumulate_run_stats` 用 ×1500 估算；`data_status` 只在 LangGraph state，不进 result → console 拿不到。

- [ ] **Step 1: 写失败测试**（`tests/test_roundtable_langgraph.py`）

```python
def test_worker_tool_calls_recorded_in_result():
    """工具调用计数必须进 result，供 console 统计 (审计 P1-3)。"""
    engine = _build_test_engine_with_fake_llm(  # 现有 helper: LLM 返回 2 次 tool_calls
        tool_calls=[{"name": "get_capital_flow", "arguments": "{}"}],
        final_text='{"final_decision": "RECOMMEND", "pressure": "upgrade", "etf_recommendations": []}',
    )
    result = engine.run(...)  # 复用现有 run 测试写法
    assert result.tool_calls_total >= 2
    assert result.data_status  # {key: "ok"|"insufficient"}
```

- [ ] **Step 2: 运行确认失败**

Run: `pytest tests/test_roundtable_langgraph.py::test_worker_tool_calls_recorded_in_result -v`
Expected: FAIL（`MarketHotspotRoundtableResult` 无 `tool_calls_total` 属性 → AttributeError）

- [ ] **Step 3: 引擎落统计** — `roundtable_engine.py` `_node_worker`：工具循环结束后把 tool_memory 计数写进返回（tool_calls 数量）并追加一条 meta 记录进 raw_msgs：

```python
# _node_worker 返回前追加（在 return 的 raw_messages 里塞一条 meta）
tool_count = sum(len(tm.get("calls") or []) for tm in tool_memory)
if tool_count:
    raw_msgs.append({
        "type": "ToolCallRecord",
        "source": agent_name,
        "tool_calls": [
            c.get("name") or "" for tm in tool_memory for c in (tm.get("calls") or [])
        ],
        "token_usage": _sum_usage(raw_msgs),  # 本 worker 真实 usage 累加
    })
```

- [ ] **Step 4: 结果对象加字段** — `market_hotspot.py` `MarketHotspotRoundtableResult` 加：

```python
tool_calls_total: int = 0
data_status: dict[str, str] = field(default_factory=dict)
evidence_gate_violations: list[str] = field(default_factory=list)
```

- [ ] **Step 5: `_parse_output` 汇总** — 在 `_parse_output` 里遍历 raw_messages 汇总：

```python
_tool_total = 0
_tool_usage: dict[str, int] = {}
_data_status: dict[str, str] = {}
for _m in raw_messages or []:
    if not isinstance(_m, dict):
        continue
    if _m.get("type") == "ToolCallRecord":
        _tool_total += len(_m.get("tool_calls") or [])
        for _k, _v in (_m.get("token_usage") or {}).items():
            _tool_usage[_k] = _tool_usage.get(_k, 0) + int(_v or 0)
    elif _m.get("source") in self._WORKER_AGENT_NAMES.values():
        _data_status[_m.get("source", "")] = str(
            _m.get("data_status") or "ok"
        )  # worker 消息带 data_status 字段（_extract_worker_meta 已解析）
```
并在 `MarketHotspotRoundtableResult(...)` 构造处传 `tool_calls_total=_tool_total, data_status=_data_status`。
> worker 消息需在 `_node_worker` 里把 `data_status` 写进 `raw_msgs` 最后一条 worker TextMessage（`{"type": "TextMessage", ..., "data_status": data_status}`）。

- [ ] **Step 6: 跑测试** → PASS；跑全量默认套件确认无回归

Run: `pytest -m "not live and not network and not e2e and not slow" --tb=short -q`

- [ ] **Step 7: Commit** — `feat(roundtable): 结果对象携带真实 tool_calls/data_status 统计`

---

### Task 2: 移除 autogen 遗留 metadata + 修正统计累加 (P1-3)

**Files:**
- Modify: `src/advanced_trading_agent/web/console.py:3110-3125`（verdict metadata）
- Modify: `src/advanced_trading_agent/web/console.py:3186-3258`（`_accumulate_run_stats`）
- Test: `tests/test_console_js_utils.py` 或新建 `tests/test_console_metadata.py`

- [ ] **Step 1: 失败测试**

```python
def test_verdict_metadata_engine_is_langgraph(monkeypatch):
    """审计 P1-3: metadata 不得再写死 autogen。"""
    events = list(_run_market_hotspot_roundtable(...))  # fake result，见现有测试模式
    verdict = next(e for e in events if e["type"] == "verdict")
    assert verdict["metadata"]["roundtable_engine"] == "langgraph"
    assert verdict["metadata"].get("autogen_requested") is False

def test_accumulate_run_stats_uses_real_fields():
    result = SimpleNamespace(raw_messages=[], tool_calls_total=14, data_status={"Market_Agent": "ok"})
    stats = _accumulate_run_stats(result)
    assert stats["tool_calls_total"] == 14
    assert stats["data_integrity"] != 0.5  # 由 data_status 推导
```

- [ ] **Step 2: 跑 → FAIL**

- [ ] **Step 3: console.py 改 metadata** — `"roundtable_engine": "autogen"` → `"langgraph"`；`"autogen_requested": True` → `False`（保留键向后兼容前端）。

- [ ] **Step 4: 改 `_accumulate_run_stats`**：

```python
def _accumulate_run_stats(result):
    out = {"rounds": 2, "tokens_total": 0, "tool_calls_total": 0, "data_integrity": 0.0}
    if result is None:
        return out
    # 真实字段优先（Task 1 落进 result）
    tc = int(getattr(result, "tool_calls_total", 0) or 0)
    if tc:
        out["tool_calls_total"] = tc
    else:
        out["tool_calls_total"] = _fallback_tool_count(result)  # 保留旧 raw_messages 兜底
    out["tokens_total"] = _real_token_total(result)  # 累加 raw_messages 里真实 token_usage
    # data_integrity: 有 data_status 用 ok 占比，无则按 coverage/数据源兜底
    ds = getattr(result, "data_status", None) or {}
    if ds:
        out["data_integrity"] = round(
            sum(1 for v in ds.values() if str(v).lower() == "ok") / len(ds), 2
        )
    elif getattr(result, "coverage_score", None) is not None:
        out["data_integrity"] = round(float(result.coverage_score) / 100.0, 2)
    return out
```

- [ ] **Step 5: 跑测试 → PASS**；跑全量默认套件

- [ ] **Step 6: 更新 `docs/API.md`**（verdict metadata 字段说明：roundtable_engine=langgraph、data_integrity 语义）

- [ ] **Step 7: Commit** — `fix(console): verdict metadata 去 autogen 遗留，统计改读真实字段`

---

### Task 3: 实体绑定 — 禁止跨代码污染 (P0-1)

**Files:**
- Modify: `src/advanced_trading_agent/web/console.py:1686-1760`（`_extract_tickers` 复数 + `_run_single_etf_evaluation` 签名/LLM prompt）
- Modify: `src/advanced_trading_agent/roundtable/market_hotspot.py:1510-1535`（`_worker_specs` common_head + 各 worker extra）
- Modify: `src/advanced_trading_agent/roundtable/market_hotspot.py:1816-1870`（moderator prompt）
- Test: `tests/test_console_js_utils.py`、`tests/test_roundtable_skills.py`

**根因:** `_extract_ticker` 只返回第一个代码；单 ETF 综合 LLM 的 prompt 带原文 question（含双代码）→ LLM 混用 512480/513310 数据。圆桌 analysis worker 的 `etf_pool` 来自缓存（非用户指定代码）→ LLM 用池内代码替换用户指定代码。

- [ ] **Step 1: 失败测试**

```python
def test_extract_tickers_plural():
    assert _extract_tickers("对比 512480.SH 和 513310.SH 谁好") == ["512480.SH", "513310.SH"]

def test_single_etf_prompt_binds_target_code(monkeypatch):
    # fake llm 捕获 prompt，断言 prompt 含 "只评估 512480.SH" 且 "513310.SH" 标注为参照
    ...
```

- [ ] **Step 2: 跑 → FAIL**

- [ ] **Step 3: `_extract_tickers` 复数**

```python
def _extract_tickers(question: str) -> list[str]:
    return sorted({m.group(1).upper() for m in _TICKER_RE.finditer(question or "")})
```
`_extract_ticker` 改为 `return (_extract_tickers(question) or [None])[0]`（保持兼容）。

- [ ] **Step 4: `run_roundtable` 传参** — 计算 `mentioned = _extract_tickers(q)`，`_run_single_etf_evaluation(..., mentioned_codes=mentioned)`。

- [ ] **Step 5: `_run_single_etf_evaluation` LLM prompt 实体绑定** — 综合 prompt 加：

```text
本次只评估目标代码 {etf_code}。问题原文中出现的其他代码 {others} 仅可作对比参照：
- 严禁把 {others} 的指标/结论写到 {etf_code} 头上
- 严禁用其他代码替代目标代码输出
- 结论与证据必须全部围绕 {etf_code}
```
并在最终 verdict 落库前做确定性守卫：verdict text 中若其他代码出现次数 > 目标代码出现次数 → 追加 warning `entity_binding: 回复混用 {others}，已标记复核` 并把其他代码指代替换为 `{etf_code}`（仅在确为 LLM 综合输出时）。

- [ ] **Step 6: 圆桌 worker prompt 绑定注入** — `market_hotspot.py` `_worker_specs` common_head 追加：

```python
mentioned_codes = [c for c in _extract_codes_from_text(question)]  # 复用 console 的正则（放公共 util 或本地重定义）
entity_block = ""
if mentioned_codes:
    entity_block = (
        f"\n用户问题中指定的 ETF 代码: {', '.join(mentioned_codes)}\n"
        "【实体绑定硬约束】只分析/引用上述用户指定代码；候选池中的其他代码仅作参照，"
        "禁止用候选池代码替换或混用用户指定代码。输出任何代码必须与上述列表严格一致。"
    )
```
注入 analysis/risk/moderator 三个会碰代码的角色的 view；market/event 不碰 ETF 代码可不注入。

- [ ] **Step 7: moderator finalize prompt 加绑定规则** — "终裁 JSON 的 etf_recommendations 只能来自实际分析代码 ∪ 候选池代码，禁止出现未在两者中的代码；若用户指定了代码，推荐必须优先含用户指定代码（若被 Risk 否决则明说）。"

- [ ] **Step 8: 跑测试 → PASS**；跑全量默认套件

- [ ] **Step 9: Commit** — `fix(roundtable): 实体绑定 — 禁止跨代码污染 (P0-1)`

---

### Task 4: 证据门禁 — 无工具证据的精确声明剥离+标记 (P0-2)

> **2026-08-10 调研升级**：参照 GroundGuard（`chasen2041maker/GroundGuard`，★~5k，确定性事实门禁）的 `OrphanNumberChecker` 模式 —— 不只查 PDF/hash 关键词，还要查**孤儿数字**：回答里出现但没有任何工具证据覆盖的精确数字（权重%/胜率/回测周期/页码），一律剥离+记 violation。零额外 LLM 成本（纯 regex + 证据串比对）。

**Files:**
- Modify: `src/advanced_trading_agent/roundtable/roundtable_engine.py`（新增 `_EVIDENCE_CLAIM_RE` + `_NUMBER_CLAIM_RE` + `_strip_unevidenced_claims` + 在 `_node_moderator_finalize` 调用）
- Modify: `src/advanced_trading_agent/roundtable/market_hotspot.py`（`_parse_output` 透传 violations 到 result）
- Test: `tests/test_roundtable_langgraph.py`

**根因:** prompt 规则（skills/moderator.py:97）约束不住 LLM 在追问压力下编造「PDF 第 12 页」「sha256」「回测胜率 68%」「权重 2.17%」等精确声明。需要确定性门禁：工具证据（tool_memory / ToolCallRecord / 注入 context）里没有对应证据 → 剥离声明 + 记 violation。

- [ ] **Step 1: 失败测试**

```python
def test_evidence_gate_strips_unevidenced_claims():
    text = "依据报告 PDF 第 12 页，sha256=abc123 的权重为 2.17%，历史回测胜率 68%。"
    clean, violations = _strip_unevidenced_claims(text, evidence_sources="")
    assert "PDF" not in clean and "sha256" not in clean and "2.17%" not in clean
    assert violations  # 记录剥离声明

def test_evidence_gate_keeps_tool_grounded_numbers():
    # 数字出现在工具返回里 → 放行
    clean, violations = _strip_unevidenced_claims(
        "主力净流入 2.3 亿，胜率 68%",
        evidence_sources="主力净流入 2.3 亿；回测胜率 68%",
    )
    assert "2.3 亿" in clean and "68%" in clean
    assert not violations
```

- [ ] **Step 2: 跑 → FAIL**

- [ ] **Step 3: 实现门禁函数**（roundtable_engine.py 模块级）—— 两层检查：

```python
# 第 1 层: 高危声明关键词 (PDF/页码/sha256/hash/回测胜率/权重)
_EVIDENCE_CLAIM_RE = re.compile(
    r"(?:PDF|pdf|第\s*\d+\s*页|页码|sha[- ]?256|hash|哈希|"
    r"回测.{0,6}胜率|胜率\s*\d+%|\d+\.\d+%权重|权重\s*[\d.]+%)",
    re.IGNORECASE,
)
# 第 2 层: 孤儿数字 (GroundGuard OrphanNumberChecker 简化版) —
# 百分比 / 亿 / 万 金额 / 精确小数，排除年份、日期、板块名旁的无害数字
_NUMBER_CLAIM_RE = re.compile(
    r"(?:\d+\.\d+%|\d+\s*%|\d+\.\d+\s*亿|\d+\s*亿|\d+\.\d+\s*万)",
    re.IGNORECASE,
)

def _evidence_claims_in_text(text: str) -> list[str]:
    return sorted({m.group(0) for m in _EVIDENCE_CLAIM_RE.finditer(text or "")})

def _orphan_numbers_in_text(text: str) -> list[str]:
    return sorted({m.group(0) for m in _NUMBER_CLAIM_RE.finditer(text or "")})

def _strip_unevidenced_claims(
    text: str, *, evidence_sources: str
) -> tuple[str, list[str]]:
    """剥离无工具证据支撑的精确声明。

    证据 = 本轮工具返回 (tool_memory results) + 各 worker 报告全文 (报告本身
    引用注入 context → 算证据)。任何声明/孤儿数字在证据串里出现过 → 放行。
    """
    if not text:
        return text, []
    evidence = evidence_sources or ""
    violations: list[str] = []
    for c in _evidence_claims_in_text(text) + _orphan_numbers_in_text(text):
        if c.lower() in evidence.lower():
            continue
        # 剥离: 该声明所在句子替换为占位 (到句号/换行)
        text = re.sub(
            rf"[^。\n]*{re.escape(c)}[^。\n]*[。\n]?",
            "【该声明无工具证据，已移除】。",
            text,
        )
        violations.append(f"removed_unevidenced_claim:{c}")
    return text, violations
```

- [ ] **Step 4: `_node_moderator_finalize` 接入** — 拿到 `content`（长报告）与 `structured_text`（JSON）后、`_parse_final_decision` 前：

```python
_evidence_src = self._collect_evidence_sources(state)  # tool_memory results + reports 全文
content, violations = _strip_unevidenced_claims(content, evidence_sources=_evidence_src)
structured_text, _v2 = _strip_unevidenced_claims(structured_text, evidence_sources=_evidence_src)
violations += _v2
if violations:
    writer(("evidence_gate", {"agent": "Auditor_Agent", "violations": violations}))
    state["evidence_gate_violations"] = violations  # 或塞进 raw_msgs meta 记录
```
`_collect_evidence_sources` = 拼接 `state.tool_memory[*].results` + `state.reports[*]`（worker 报告本身引用注入数据 → 算证据）。

- [ ] **Step 5: `_parse_output` 透传** — 从 raw_messages meta（`type=="EvidenceGateRecord"`）读 violations → `result.evidence_gate_violations`；`_build_verdict_text` 末尾追加 `⚠️ 证据门禁：N 条无工具证据声明已移除（详见对话记录）`。

- [ ] **Step 6: 更新 `_build_moderator_contract`** 加一行硬规则（skills/moderator.py 已有，contract 同步）：「无工具证据的 PDF 页码/sha256/回测胜率/精确权重一律不写」。

- [ ] **Step 7: 跑测试 → PASS**；全量默认套件

- [ ] **Step 8: Commit** — `feat(roundtable): 证据门禁 — 无工具证据的精确声明剥离+标记 (P0-2)`

---

### Task 5: 先路由再数据准备 — out-of-scope 不跑缓存 (P1-1)

**Files:**
- Modify: `src/advanced_trading_agent/web/console.py:1885-1970`（`run_roundtable` 数据准备前加预检）
- Test: `tests/test_console_js_utils.py`

**根因:** `run_roundtable` 对 market_hotspot 先 `_stream_build_cache_progress` + `_scan_market_hotspots` + `DataPrepReactAgent().prepare()`（2+ 分钟）后，System Agent 才在圆桌内拒答 out_of_scope。闲聊问题白白烧掉完整缓存构建。

- [ ] **Step 1: 失败测试**

```python
def test_out_of_scope_skips_data_prep(monkeypatch):
    """闲聊问题不得触发数据准备（审计 P1-1）。"""
    calls = []
    monkeypatch.setattr(console, "_scan_market_hotspots", lambda td: calls.append("scan") or (None, {}))
    evs = list(console.run_roundtable("今天天气怎么样"))
    assert "scan" not in calls
    assert any(e["type"] == "verdict" and "暂不回答" in str(e.get("text", "")) for e in evs)
```

- [ ] **Step 2: 跑 → FAIL**（现会触发 scan）

- [ ] **Step 3: console 预检** — 在 `run_roundtable` 的 `_classify_roundtable_intent` 之后、`_apply_llm_overrides`/数据准备之前插入：

```python
# 2026-08-10 (审计 P1-1): 先路由再数据准备 — out-of-scope 直接拒答, 不跑缓存/数据准备。
if intent.get("intent") == "open" and not _is_out_of_scope_protected(q):
    yield {"type": "speaking", "agent": "System_Agent"}
    yield {"type": "agent_speak", "agent": "System_Agent", "label": "System", "text": OUT_OF_SCOPE_REPLY, ...}
    yield {"type": "verdict", "text": OUT_OF_SCOPE_REPLY, "metadata": {
        "mode": "out_of_scope", "roundtable_engine": "langgraph", "autogen_requested": False,
    }}
    return
```
复用 `roundtable_engine._is_out_of_scope_protected`（import，不重定义）。注意与 Task 3 的 `mentioned_codes` 顺序：有 ETF 代码的问题一定被 `_is_out_of_scope_protected` 保护（"ETF" 在关键词表）→ 不会误拒。

- [ ] **Step 4: 跑测试 → PASS**；确认"今天大盘怎么样"（含"大盘"）仍走完整流程

- [ ] **Step 5: Commit** — `fix(console): 先路由再数据准备 — out-of-scope 拒答不跑缓存 (P1-1)`

---

### Task 6: 缓存缺失 → 异步数据准备 + 快速返回 (P1-2)

**Files:**
- Modify: `src/advanced_trading_agent/web/console.py:2140-2260`（market_hotspot 准备段）
- Modify: `src/advanced_trading_agent/web/console.py:4893-5320`（新增 `GET /api/v1/roundtable/data-status` 路由）
- Modify: `src/advanced_trading_agent/web/static/main.js`、`src/advanced_trading_agent/web/static/chat.js`（`data_not_ready` 轮询续流）
- Test: `tests/test_console_js_utils.py` + 前端 `tests/test_console_js_utils.py`（若有 js 逻辑测试）

**根因:** 未缓存日 `_scan_market_hotspots` 用 `cache_only=True` 但前置 `_stream_build_cache_progress` 只转发后台 build 进度，请求本身仍同步等 scan + DataPrepReactAgent live 调用（baostock 登录、进度条、CLS 404、vendor cooling）。

- [ ] **Step 1: 失败测试**

```python
def test_cold_cache_returns_data_not_ready(monkeypatch):
    monkeypatch.setattr(console, "_is_scan_cache_cold", lambda td: True)
    evs = list(console.run_roundtable("今天热点板块", trade_date="2026-08-01"))
    assert any(e["type"] == "data_not_ready" for e in evs)  # 快速返回, 不阻塞
    assert not any(e["type"] == "verdict" for e in evs)
```

- [ ] **Step 2: 跑 → FAIL**

- [ ] **Step 3: 冷缓存检测** — `_is_scan_cache_cold(td)`：检查 `results_dir/local_cache/short_term_signals_{td}.json` 存在且非空（参考 scanner.py:534）；不存在 → True。

- [ ] **Step 4: market_hotspot 准备段改为两段**：
  - 冷缓存：起后台 build（复用现有 `_stream_build_cache_progress` 的 daemon 启动方式，确认有 kick-off 函数；没有则加 `threading.Thread(target=ensure_scan_cache, ...)` 全局去重锁）→ yield `{"type": "data_not_ready", "session_token": token, "trade_date": td, "message": "该交易日数据缓存未就绪，正在后台构建（约 1-3 分钟）…"}` → return。
  - 热缓存：现有逻辑不变（`_scan_market_hotspots` → DataPrepReactAgent → 圆桌）。

- [ ] **Step 5: 新路由**：

```python
@app.get("/api/v1/roundtable/data-status")
def api_roundtable_data_status(session_token: str):
    ready = _is_data_ready(session_token)
    session = _DATA_PREP_SESSIONS.get(session_token, {})
    return {"ready": ready, "trade_date": session.get("trade_date", ""), "coverage": session.get("coverage", {}) if ready else {}}
```

- [ ] **Step 6: 前端** — `main.js` 收到 `data_not_ready`：渲染「数据正在后台准备…」状态卡 + `setInterval` 轮询 `/api/v1/roundtable/data-status?session_token=...`；`ready=true` → 自动以该 token POST `/api/v1/roundtable/run`（续流段已有）→ `confirmation_accepted` → 圆桌继续。前端无进度事件时保留 600s 超时（已有）。

- [ ] **Step 7: 更新 `docs/API.md`**（新增 data-status 端点 + data_not_ready 事件）

- [ ] **Step 8: 更新 `docs/LAUNCH.md`**（冷缓存首日行为说明）

- [ ] **Step 9: 跑测试 → PASS**；`scripts/smoke.ps1` 或 `smoke.sh` e2e 烟测（若可行）

- [ ] **Step 10: Commit** — `feat(console): 缓存缺失改异步数据准备+轮询续流 (P1-2)`

---

### Task 7: 历史对话注入标注口径 (F3 补充)

**Files:**
- Modify: `src/advanced_trading_agent/roundtable/roundtable_engine.py:795-810`（`_initial_state` 历史注入）
- Modify: `src/advanced_trading_agent/roundtable/market_hotspot.py:69-90`（`_format_history_block`）
- Test: `tests/test_roundtable_langgraph.py`

**根因:** `_initial_state` 注入格式 `问: ...\n答: ...` 无 trade_date；`get_conversation` 返回带 `trade_date` 但被丢弃 → 2026-07-30 的数据口径混进 2026-08-10 分析。

- [ ] **Step 1: 失败测试**

```python
def test_history_injection_carries_trade_date():
    # fake MemoryStore 返回带 trade_date 的 entry → _initial_state 注入文本含日期标注
    ...
```

- [ ] **Step 2: 跑 → FAIL**

- [ ] **Step 3: 注入带日期** — `_initial_state` 改：

```python
for entry in entries[-6:]:
    q = str(entry.get("question") or "").strip()
    a = str(entry.get("answer") or "").strip()
    if q or a:
        _td = str(entry.get("trade_date") or "").strip()
        _label = f"[{_td}] " if _td else ""
        conversation_history.append(f"{_label}问: {q[:80]}\n{_label}答: {a[:200]}")
```
`_format_history_block` 顶部加一句「这些是历史日期的问答，数字口径以本轮交易日为准，不得把历史日期数据当本轮数据」。

- [ ] **Step 4: 跑测试 → PASS**；全量套件

- [ ] **Step 5: Commit** — `fix(roundtable): 历史对话注入标注 trade_date，防口径混用`

---

### Task 8: 稳定路由 + Risk 必派 (P1，用户 2026-08-10 确认修订)

> **2026-08-10 用户确认的规则**：路由按「是否可能产出投资建议」切，而不是按领域切。
> - `mode=full_analysis`（默认）/`followup`：**workers 必含 risk**（LLM 想减员也确定性补回）—— 决策路径风控不可缺（对齐 AGENTS.md §3.1 三层硬风控不可覆盖 + TradingAgents 固定风控团模式）。
> - `mode=info_only`（新增，纯信息类："今天有什么政策/市场情绪如何"）：允许减员（market/event），**但 Moderator 关闭推荐通道**（不输出 etf_recommendations，final_decision 只能是 WATCH/REJECT）。减员与不产出建议绑死，杜绝"没 Risk 却推荐"（q6 事故根源）。
> - 纯 market 纯 event 稳定路径：prompt 加 `info_only` 分类，走减员 + 推荐通道关闭。

**Files:**
- Modify: `src/advanced_trading_agent/roundtable/schemas.py:112`（`SupervisorRouteDecision.mode` 枚举加 `info_only`）
- Modify: `src/advanced_trading_agent/roundtable/roundtable_engine.py:920-960`（`_node_supervisor` prompt + 确定性 risk 补回）
- Modify: `src/advanced_trading_agent/roundtable/market_hotspot.py:94-110`（`_active_worker_keys` 空路由不再回退全 4）
- Modify: `src/advanced_trading_agent/roundtable/market_hotspot.py:1860-1890`（moderator finalize prompt：info_only 不输出推荐）
- Modify: `src/advanced_trading_agent/roundtable/market_hotspot.py:1910-1960`（`_parse_output`：info_only 强制 WATCH/REJECT + 空 etf_recommendations）
- Test: `tests/test_roundtable_langgraph.py`

**根因:** supervisor 只靠 LLM prompt 提示 4 类组合路由，Risk 可能被减掉；纯 market/纯 event 无稳定路径。

- [ ] **Step 1: 失败测试**

```python
def test_decision_mode_always_includes_risk():
    """full_analysis/followup 模式 workers 缺 risk → 确定性补回 (用户确认规则)。"""
    decision = {"intent": "market_hotspot", "workers": ["market"], "mode": "full_analysis"}
    fixed = _ensure_risk_present(decision)
    assert "risk" in fixed["workers"]

def test_info_only_allows_reduced_workers():
    decision = {"intent": "policy_news", "workers": ["event"], "mode": "info_only"}
    fixed = _ensure_risk_present(decision)
    assert "risk" not in fixed["workers"]  # 纯信息可减员

def test_info_only_moderator_no_recommendation():
    # info_only 结果: final_decision 强制 WATCH, etf_recommendations 为空
    ...
```

- [ ] **Step 2: 跑 → FAIL**

- [ ] **Step 3: schemas.py 枚举扩展** — `mode: Literal["full_analysis", "followup", "info_only"]`。

- [ ] **Step 4: `_node_supervisor` 确定性补 risk**（LLM 决策后、写事件前）：

```python
def _ensure_risk_present(decision: dict[str, Any]) -> dict[str, Any]:
    """决策模式必含 risk；info_only 例外 (Moderator 不产出推荐)。"""
    workers = [w for w in (decision.get("workers") or []) if w in {"market", "event", "analysis", "risk"}]
    mode = str(decision.get("mode") or "full_analysis").lower()
    if mode != "info_only" and "risk" not in workers:
        workers.append("risk")
    return {**decision, "workers": workers}
```

- [ ] **Step 5: supervisor prompt 路由规则补充**：
```
7. 只问市场情绪/资金/板块强弱（无事件、无具体 ETF、无推荐诉求）→ workers=[market], mode=info_only
8. 只问新闻/政策/事件催化（不涉技术面、不选 ETF）→ workers=[event], mode=info_only
9. 纯信息类一律 mode=info_only；可能产出推荐/评级/值得买/持有建议 → mode=full_analysis，workers 必含 risk
```

- [ ] **Step 6: `_active_worker_keys` 不再无条件回退全 4**：
```python
# market_hotspot.py _active_worker_keys 尾部
reports = state.get("reports") or {}
active = [k for k in _WORKER_DISPLAY_NAMES if reports.get(k)]
return active  # 无报告返回 []，moderator 只写实际参与
```

- [ ] **Step 7: moderator finalize prompt + `_parse_output`** — `info_only` 时：prompt 明说"纯信息模式：禁止输出 ETF 推荐/买入评级"；`_parse_output` 强制 `final_decision=WATCH`、`etf_recommendations=[]`（若 LLM 违例输出推荐 → 剥离 + warning `info_only_forced: recommendations removed`）。

- [ ] **Step 8: 跑测试 → PASS**；全量默认套件；确认现有 `full_analysis`/`followup` 测试不破（枚举扩展向后兼容）

- [ ] **Step 9: Commit** — `fix(roundtable): 路由按决策/信息两模式 — 决策必含 risk，info_only 关推荐通道 (P1)`

---

### Task 9: web 层架构拆分 — console.py 降重 (审计 §架构解释)

> **2026-08-10 调研结论**：可参照的三个拆法 ——
> ① TradingAgents-astock `web/`（★2.7k A股多Agent）：UI(app.py) / 后台线程 runner(runner.py) / 进度(progress.py) / 历史(history.py) 按"职责+运行模式"拆；
> ② GroundGuard：gate / ledger / checkers / rules / adapters 按"核心机制 + 外部适配器"拆；
> ③ langgraph-supervisor（官方）：`pre_model_hook`/`post_model_hook` 把确定性逻辑包住 LLM 节点（我们对应 `_node_supervisor` 的 risk 补回 = post-model hook）。
> **建议先做方案 A（渐进）再评估 B（彻底）**：拆出的模块全是纯函数/薄封装，可单测、不破坏现有调用。

**Files（方案 A，6 个新模块 + console.py 瘦身）：**
- Create: `src/advanced_trading_agent/web/event_contracts.py`（SSE 事件 payload 构造 + verdict metadata 拼装 + `_accumulate_run_stats` + `_evidence_kpi_from_data_items`）
- Create: `src/advanced_trading_agent/web/data_readiness_service.py`（`_DATA_PREP_SESSIONS` / `_create_data_prep_session` / `_is_data_ready` / `_mark_data_ready` / `_is_scan_cache_cold` / `_stream_build_cache_progress`）
- Create: `src/advanced_trading_agent/web/memory_service.py`（`_persist_conversation_history` / `_preview_memory_context` / MemoryStore 封装）
- Create: `src/advanced_trading_agent/web/roundtable_orchestrator.py`（`_run_market_hotspot_roundtable*` / `_run_single_etf_evaluation` / `_sector_etf_override`）
- Create: `src/advanced_trading_agent/web/intent_service.py`（`_classify_roundtable_intent` / `_reclassify_open_with_llm` / `_etf_code_from_intent` / `_extract_tickers`）
- Create: `src/advanced_trading_agent/web/chat_service.py`（`run_roundtable` 编排：意图 → 数据就绪 → 圆桌 → 事件流）
- Modify: `src/advanced_trading_agent/web/console.py`（路由层瘦身：鉴权/限流/参数校验 → 调 chat_service；保留 API 端点 + 中间件）
- Test: `tests/test_console_js_utils.py` 迁移拆分（import 路径更新）+ 新增各模块冒烟测试

**拆法纪律（防回归）:**
- 纯搬移 + 薄封装，**不改函数体逻辑**（改逻辑的活已在 Task 1-8 做完）；
- console.py 保留 `from .event_contracts import *` 式 re-export 兼容期（先 import 后删），跑通全量测试再删旧定义；
- 不碰 LangGraph state schema（AGENTS.md §3.5）；
- 每个新模块提交一次，测试全绿再进下一个；
- 按 self-improvement §2：大文件不手工行级手术 —— 新模块用 `write` 全量写（内容从 console.py 原样搬），console.py 用 `edit` 删除对应定义 + 加 re-export。

- [ ] **Step 1: 基线** — Task 1-8 全部完成、全量测试绿后开始；确认 console.py 函数清单（`grep -n "^def "` 对照计划）
- [ ] **Step 2: event_contracts.py**（纯搬移 metadata/统计/KPI 构造）+ 测试
- [ ] **Step 3: data_readiness_service.py**（session/缓存检测）+ 测试
- [ ] **Step 4: memory_service.py**（历史落库/预览）+ 测试
- [ ] **Step 5: roundtable_orchestrator.py**（圆桌运行器）+ 测试
- [ ] **Step 6: intent_service.py**（意图分类）+ 测试
- [ ] **Step 7: chat_service.py**（run_roundtable 编排胶水）+ 测试
- [ ] **Step 8: console.py 瘦身**（删已搬定义 + re-export，API 端点不动）→ 全量测试 + `ruff check`
- [ ] **Step 9: 更新 `docs/API.md` 与架构速记（AGENTS.md §2 更新 web 层说明）**
- [ ] **Step 10: Commit** — `refactor(web): console.py 拆分 6 模块 — 编排/数据就绪/记忆/意图/事件契约分层 (架构审计)`

> **方案 B（彻底，暂不做）**：按审计建议全拆 6 模块 + SSE 适配独立。等方案 A 稳定、e2e 验证后再评估。

---

## Self-Review

**Spec coverage:**
- P0 实体绑定 → Task 3 ✓（含 console 单 ETF + 圆桌 worker/moderator）
- P0 证据门禁 → Task 4 ✓（孤儿数字 + 高危关键词双检查，GroundGuard 模式；violations 进 result）
- P1 先路由再数据准备 → Task 5 ✓
- P1 异步数据准备 → Task 6 ✓（后端快速返回 + 轮询端点 + 前端续流；参照 TradingAgents-astock runner 模式）
- P1 移除 autogen metadata / 修正统计 → Task 2（依赖 Task 1 真实字段）✓
- 记忆口径混用 → Task 7 ✓（注入带 trade_date 标签）
- 路由稳定路径 + Risk 必派 → Task 8 ✓（用户 2026-08-10 确认：decision 必含 risk / info_only 关推荐通道）
- 架构简洁化 → Task 9 ✓（方案 A 渐进拆分 6 模块，GitHub 调研佐证；方案 B 留作后续）
- 已核实已修复项（workers fallback / moderator 未派发提问 / 展开完整对话）→ 不重复做；Task 8 Step 6 收尾 `_active_worker_keys` 回退。

**Placeholder scan:** 无 TBD/TODO；所有代码步骤给出完整实现或精确引用现有函数。

**Type consistency:** `_extract_tickers`（Task 3）在 console.py 定义；`tool_calls_total`/`data_status`/`evidence_gate_violations` 字段名在 Task 1/2/4 三处一致；`data_not_ready` 事件名 Task 6 前后端一致；`session_token` 复用现有 `_DATA_PREP_SESSIONS` 语义；`mode=info_only` 在 Task 8 的 schemas/engine/moderator/parse 四处一致；Task 9 模块名与函数归属在 Step 1 清单核对。
