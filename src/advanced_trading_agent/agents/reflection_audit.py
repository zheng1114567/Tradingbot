"""反思审计 — 对任意一段已写好的分析做推理审计（模仿 Vibe-Research reflection.py）

设计哲学（与圆桌决策严格区分）:
- 圆桌（roundtable/）的目标 = 收敛到一个 RECOMMEND/WATCH/REJECT 裁定
- 本模块的目标 = **挑刺**, 不产出新观点, 不给买卖结论, 不给目标价
- 单次 LLM 调用, 输入 = 用户选中的分析文本（自动截断）, 输出结构化 schema
- 自动复用 LLMResponseCache（同输入同 model → 命中）

Why this exists
---------------
钱盾产出的"研究报告卡" / 圆桌裁定 / 板块分析里, 偶尔会出现
"听起来合理但没数据支撑"的话术 (e.g. "板块景气度持续向上" — 啥数据?),
用户的二次追问成本高, 自动审计能在 1 次 LLM 调用里把这些话术点出来。
本模块不参与生产决策路径 (roundtable), 只在用户主动触发时调用。

Safety constraints
------------------
1. **绝不给投资建议** — prompt 顶部 hardcoded 禁止表述
2. **绝不预测** — 价格 / 涨跌 / 时机 / 目标价 一律不出现
3. **输出 schema 严格 Pydantic** — 不让 LLM 自由发挥 markdown
4. **截断 + 提示** — 输入超 _MAX_INPUT_CHARS 自动截断, 返回 truncated=True
5. **LLM 失败时不静默** — 抛 ReflectionAuditError, 让上层决定 (默认 502)
6. **空文本 / 全空白** — 抛 ValueError, 由路由层转 400
7. **不写 memory** — 反思审计结果不进 signal_attribution / hit_rate 统计
   (它不是预测, 是对已写文本的二次审计, 不该参与策略校准)
"""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from ..llm.client import LLMClient

logger = logging.getLogger(__name__)


# ── 输入上限 (钱盾比 VR 略小 — Qwen/DeepSeek 对中文 6K 字 ≈ 9K token) ──
_MAX_INPUT_CHARS = 6000
_TRUNCATION_SUFFIX = "\n\n…(以上为截断, 原文超出 _MAX_INPUT_CHARS, 已省略后半段)…"


# ── 输出 schema ────────────────────────────────────────────────────


class ReflectionFinding(BaseModel):
    """单条挑刺记录 — 一段原文 + 为什么有问题 + 需要什么数据来验证"""

    quote: str = Field(..., description="原文摘抄 (≤ 200 字), 用于前端高亮")
    issue: str = Field(..., description="一句话质疑理由, ≤ 200 字")
    issue_type: str = Field(
        default="unsupported",
        description=(
            "质疑类型: 'unsupported' (无数据支撑) / 'overreach' (过度推断) / "
            "'stale_data' (数据过期) / 'contradiction' (与自身其他论据矛盾)"
        ),
    )
    needs_data: str = Field(..., description="要验证它, 需要看什么数据 (≤ 200 字)")


class ReflectionReport(BaseModel):
    """反思审计输出 — 结构化, 绝不包含投资建议"""

    summary: str = Field(
        ..., description="一句话总结: 这段分析最薄弱的环节是什么 (≤ 200 字)"
    )
    findings: list[ReflectionFinding] = Field(default_factory=list)
    weakest_link: str = Field(..., description="整段分析最脆弱的一句 (原文摘抄)")
    verification_checklist: list[str] = Field(
        default_factory=list,
        description="验证清单: 针对疑点, 需要看什么数据 / 去哪看 / 何时能看到",
    )
    confidence: float = Field(
        default=0.5,
        ge=0.0,
        le=1.0,
        description="LLM 对自己'挑刺'判断的把握度, 0-1",
    )


# ── Prompt 构造 ────────────────────────────────────────────────────


_SYSTEM_PROMPT = """你是一名严谨的卖方研究员复盘。

你的工作不是给投资建议, 而是对一段已有的分析做"挑刺审计"。

任务:
1. 找出每一条**听起来合理但没数据支撑**的判断 (标注 issue_type=unsupported);
2. 找出每一条**用了数据但解读过度**的 (issue_type=overreach);
3. 找出每一条**数据陈旧或时间口径错**的 (issue_type=stale_data);
4. 找出每一条**与同一段其他论据自相矛盾**的 (issue_type=contradiction);
5. 找出**最脆弱的一环** — 如果整段分析最终被证伪, 最可能是哪一条;
6. 给出**验证清单**: 要判定这些疑点, 需要看什么数据 / 去哪看 / 什么时候能看到。

硬性禁止 (写入 reject_phrases):
- 给出投资建议 (买/卖/持有/减仓)
- 预测股价 / 涨跌 / 时机
- 给出目标价 / 评级 / 仓位
- 表达"更认同哪一方"或"哪一方更可信"

输出严格 JSON, schema:
{
  "summary": "...",
  "findings": [
    {"quote": "...", "issue": "...", "issue_type": "unsupported|overreach|stale_data|contradiction", "needs_data": "..."}
  ],
  "weakest_link": "...",
  "verification_checklist": ["...", "..."],
  "confidence": 0.0~1.0
}

要求:
- findings 至少 0 条; 如果输入文本极短或确实严密, findings 可以为空但 summary / weakest_link / verification_checklist 必须填
- confidence 必须诚实 — 文本越短 / 信息越少, confidence 应越低
- 不在 JSON 之外写任何解释、过渡、礼貌用语
"""


# ── 异常 ────────────────────────────────────────────────────────────


class ReflectionAuditError(RuntimeError):
    """LLM 调用失败 / 输出无法解析时抛出; 路由层转 502"""


# ── 主入口 ──────────────────────────────────────────────────────────


def _build_client(
    provider: str | None = None,
    model: str | None = None,
    api_key: str | None = None,
) -> LLMClient:
    """构造 LLMClient — 优先用传入的, 否则用环境默认."""
    if api_key:
        from ..llm.client import set_thread_api_key

        set_thread_api_key(api_key)
    return LLMClient(provider=provider, model=model)


def _truncate(text: str, max_chars: int = _MAX_INPUT_CHARS) -> tuple[str, bool]:
    """截断超长文本 + 返回是否截断."""
    if len(text) <= max_chars:
        return text, False
    return text[:max_chars] + _TRUNCATION_SUFFIX, True


_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL)


def _extract_json(content: str) -> dict[str, Any]:
    """从 LLM 输出里抠 JSON — 容错:
    1. 整段就是 JSON
    2. 包裹在 ```json ... ``` 里
    3. 字符串里夹着 JSON 大块 (取第一个 { 到最后一个 } 的平衡子串)
    """
    content = content.strip()
    if not content:
        raise ReflectionAuditError("LLM 返回空内容")

    # 1. 直接尝试
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        pass

    # 2. markdown fence
    m = _FENCE_RE.search(content)
    if m:
        try:
            return json.loads(m.group(1))
        except json.JSONDecodeError:
            pass

    # 3. 取首个大括号平衡子串
    start = content.find("{")
    end = content.rfind("}")
    if start != -1 and end != -1 and end > start:
        candidate = content[start : end + 1]
        try:
            return json.loads(candidate)
        except json.JSONDecodeError as e:
            raise ReflectionAuditError(
                f"无法从 LLM 输出提取 JSON: {e}; head={content[:200]!r}"
            ) from e

    raise ReflectionAuditError(f"无法从 LLM 输出提取 JSON: head={content[:200]!r}")


def run_reflection_audit(
    text: str,
    *,
    context: dict[str, Any] | None = None,
    provider: str | None = None,
    model: str | None = None,
    api_key: str | None = None,
    use_cache: bool = True,
) -> tuple[ReflectionReport, dict[str, Any]]:
    """跑一次反思审计.

    Args:
        text: 用户选中的分析文本 (上限 _MAX_INPUT_CHARS; 超长自动截断)
        context: 可选上下文 {sector, ticker, trade_date} — 仅用于审计展示,
                 不参与 LLM 推理 (避免给 LLM 喂额外锚定让它变保守)
        provider / model / api_key: LLM 配置; 默认走环境
        use_cache: 是否复用 LLMResponseCache (默认 True; 同输入秒级命中)

    Returns:
        (ReflectionReport, meta dict)
        meta 包含: latency_ms, truncated, cached, provider, model, chars_in

    Raises:
        ValueError: text 为空 / 全空白
        ReflectionAuditError: LLM 失败 / JSON 解析失败 / schema 校验失败
    """
    if not text or not text.strip():
        raise ValueError("text is empty")

    truncated_text, truncated = _truncate(text)
    user_prompt = f"请审计以下分析:\n\n{truncated_text}\n\n只输出严格 JSON, 不要解释。"

    started = time.time()
    client = _build_client(provider=provider, model=model, api_key=api_key)
    try:
        content = client.chat(
            messages=[
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.1,
            max_tokens=2000,
            use_cache=use_cache,
        )
    except Exception as e:
        raise ReflectionAuditError(f"LLM 调用失败: {e}") from e

    latency_ms = int((time.time() - started) * 1000)

    # 解析 + schema 校验
    raw = _extract_json(content if isinstance(content, str) else str(content))
    try:
        report = ReflectionReport.model_validate(raw)
    except ValidationError as e:
        raise ReflectionAuditError(f"LLM 输出 schema 校验失败: {e}; raw={raw}") from e

    meta = {
        "latency_ms": latency_ms,
        "truncated": truncated,
        "cached": False,  # LLMResponseCache 命中时 metrics.hits 已增, 但 client 没返回 hit flag;
        # 这个字段主要用于 UI 展示, 留给上层路由决定是否用 metrics.hits 填充
        "provider": provider or str(client.provider),
        "model": model or client.model,
        "chars_in": len(text),
    }
    return report, meta
