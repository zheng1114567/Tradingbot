"""
数据供应商路由 — 免费数据源优先

核心设计:
- 按工具粒度配置数据源 (e.g. "market_data": "akshare,baostock")
- 有序降级链: 第一个挂了自动试下一个
- 瞬态错误自动重试 (v3): 网络抖动 / Connection aborted 这种不该直接 fall through
- 错误类型分级: 决定是否终止运行

错误类型:
- VendorRateLimitError: 频率限制, 尝试下一个供应商
- VendorNotConfiguredError: 未配置, 尝试下一个
- NoMarketDataError: 数据不存在, 返回 NO_DATA 哨兵
- VendorFatalError: 致命错误, 终止运行
- VendorTransientError: 瞬态错误 (连接断/超时), 同 vendor retry with backoff
"""

from __future__ import annotations

import logging
import os
import threading
import time
from enum import Enum
from typing import Any, Callable

from ..config import config
from .contracts import ContractValidationError, validate_and_normalize
from .vendor_throttle import VendorCoolingDownError, call_with_vendor_guard

logger = logging.getLogger(__name__)

# v3: vendor retry 配置 (env 可覆盖)
# - ATA_VENDOR_RETRY_MAX: 瞬态错误时, 同 vendor 最大重试次数 (默认 3)
# - ATA_VENDOR_RETRY_BACKOFF: 重试间隔, 逗号分隔秒数 (默认 "0.5,1.0,2.0")
_RETRY_MAX = int(os.environ.get("ATA_VENDOR_RETRY_MAX", "3"))
_RETRY_BACKOFF = [
    float(x.strip())
    for x in os.environ.get("ATA_VENDOR_RETRY_BACKOFF", "0.5,1.0,2.0").split(",")
    if x.strip()
]


def _is_transient_error(exc: BaseException) -> bool:
    """检测是否为"瞬态错误" — 网络抖动/超时, 适合同 vendor 重试.

    覆盖 (按出现频率排序):
    - ConnectionError / ConnectionResetError / ConnectionAbortedError (Python builtin)
    - TimeoutError
    - requests.exceptions.ChunkedEncodingError / ConnectionError / ReadTimeout
    - http.client.RemoteDisconnected
    - urllib3.exceptions.ProtocolError / ReadTimeoutError
    """
    # builtin
    if isinstance(exc, (ConnectionError, TimeoutError)):
        return True
    # http.client
    if exc.__class__.__name__ in {
        "RemoteDisconnected",
        "BadStatusLine",
        "IncompleteRead",
    }:
        return True
    # requests
    mod = getattr(exc.__class__, "__module__", "") or ""
    if mod.startswith("requests.") and exc.__class__.__name__ in {
        "ConnectionError",
        "ReadTimeout",
        "Timeout",
        "ChunkedEncodingError",
        "ContentDecodingError",
    }:
        return True
    # urllib3
    if mod.startswith("urllib3."):
        return True
    return False


# ============================================================
# 自定义异常
# ============================================================


class VendorError(Exception):
    """供应商异常基类"""

    def __init__(self, message: str, vendor: str = "", method: str = ""):
        self.vendor = vendor
        self.method = method
        super().__init__(message)


class VendorRateLimitError(VendorError):
    """频率限制 — 尝试下一个供应商"""

    pass


class VendorNotConfiguredError(VendorError):
    """未配置 (如缺少 token) — 尝试下一个"""

    pass


class NoMarketDataError(VendorError):
    """数据不存在 — 返回 NO_DATA 哨兵"""

    def __init__(
        self,
        message: str,
        symbol: str = "",
        detail: str = "",
        vendor: str = "",
        method: str = "",
    ):
        self.symbol = symbol
        self.detail = detail
        super().__init__(message, vendor=vendor, method=method)


class VendorFatalError(VendorError):
    """致命错误 — 终止运行"""

    pass


# ============================================================
# 供应商注册
# ============================================================


class DataVendor(str, Enum):
    AKSHARE = "akshare"
    MOOTDX = "mootdx"
    BAOSTOCK = "baostock"
    TUSHARE = "tushare"
    EASTMONEY = "eastmoney"
    SINA = "sina"
    CLS = "cls"
    TENCENT = "tencent"
    LOCAL_CACHE = "local_cache"


# 工具分类
TOOL_CATEGORIES = {
    "market_data": {
        "description": "行情数据 (日K, 分钟K)",
        "tools": ["get_daily", "get_minute", "get_market_breadth"],
    },
    "fundamental_data": {
        "description": "基本面数据",
        "tools": [
            "get_financial",
            "get_balance",
            "get_income",
            "get_cashflow",
            "get_snapshot",
        ],
    },
    "news_data": {
        "description": "新闻数据",
        "tools": ["get_news", "get_hot_news"],
    },
    "capital_flow": {
        "description": "资金流向",
        "tools": ["get_capital_flow", "get_moneyflow"],
    },
    "a_share_specific": {
        "description": "A股特有数据",
        "tools": [
            "get_northbound_flow",  # 北向资金
            "get_northbound_top10",  # 北向十大成交
            "get_limit_up_tiers",  # 涨停梯队
            "get_sector",  # 板块数据
            "get_sector_constituents",  # 板块成分股
            "get_dragon_tiger",  # 龙虎榜
            "get_margin",  # 融资融券
        ],
    },
    "etf_data": {
        "description": "ETF数据",
        "tools": [
            "get_etf_universe",
            "get_etf_spot",
            "get_etf_daily",
            "get_etf_info",
            "get_etf_premium_discount",
        ],
    },
    "risk_data": {
        "description": "风险基础数据",
        "tools": ["get_suspended", "get_st_status", "get_delisting"],
    },
    "analysis": {
        "description": "分析数据",
        "tools": [
            "get_factors",  # 因子数据
            "check_crowding",  # 因子拥挤度
            "find_similar",  # 相似历史情境
        ],
    },
}


def get_vendor_for_tool(method: str) -> str:
    """获取某个工具方法配置的供应商"""
    # 先找所属分类
    for category, info in TOOL_CATEGORIES.items():
        if method in info["tools"]:
            vendor_config = config.get("data_vendors", {}).get(category, "")
            primary = [v.strip() for v in vendor_config.split(",") if v.strip()]
            if primary:
                return primary[0]
            return ""
    return ""


def get_vendor_chain(method: str) -> list[str]:
    """获取工具方法的供应商降级链

    优先从 config 读取，然后追加所有已注册但 config 中未列出的供应商。
    """
    chain: list[str] = []
    for category, info in TOOL_CATEGORIES.items():
        if method in info["tools"]:
            vendor_config = config.get("data_vendors", {}).get(category, "")
            chain = [v.strip() for v in vendor_config.split(",") if v.strip()]
            break

    if not chain:
        chain = []

    # Append registered vendors not already in the chain
    registered = list(_VENDOR_IMPLEMENTATIONS.get(method, {}).keys())
    for vendor in registered:
        if vendor not in chain:
            chain.append(vendor)

    return chain


# ============================================================
# 供应商实现注册
# ============================================================

# type: dict[str, dict[str, Callable]]
# 结构: {method_name: {vendor_name: impl_function}}
_VENDOR_IMPLEMENTATIONS: dict[str, dict[str, Callable]] = {}
_DEFAULT_VENDOR_REGISTRATION_ATTEMPTED = False
_VENDOR_LOCK = threading.Lock()


def register_vendor_impl(method: str, vendor: str, impl: Callable) -> None:
    """注册供应商实现 (thread-safe)"""
    with _VENDOR_LOCK:
        if method not in _VENDOR_IMPLEMENTATIONS:
            _VENDOR_IMPLEMENTATIONS[method] = {}
        _VENDOR_IMPLEMENTATIONS[method][vendor] = impl


def reset_vendor_implementations() -> None:
    """清空供应商实现并重置默认注册标志 (测试隔离 / 热重载用)。

    清除测试里残留的 mock 注册, 避免 test_vendor_router 的临时 impl 泄漏
    到其他测试文件 (顺序相关失败)。
    """
    global _DEFAULT_VENDOR_REGISTRATION_ATTEMPTED
    with _VENDOR_LOCK:
        _VENDOR_IMPLEMENTATIONS.clear()
    _DEFAULT_VENDOR_REGISTRATION_ATTEMPTED = False


def get_vendor_impl(method: str, vendor: str) -> Callable | None:
    """获取供应商实现"""
    return _VENDOR_IMPLEMENTATIONS.get(method, {}).get(vendor)


def ensure_default_vendor_registration() -> None:
    """Lazily register built-in adapters for direct tool-node calls."""
    global _DEFAULT_VENDOR_REGISTRATION_ATTEMPTED
    if _DEFAULT_VENDOR_REGISTRATION_ATTEMPTED:
        return
    _DEFAULT_VENDOR_REGISTRATION_ATTEMPTED = True
    existing = {
        method: dict(vendors) for method, vendors in _VENDOR_IMPLEMENTATIONS.items()
    }
    try:
        from .collector import register_all_vendors

        register_all_vendors()
        for method, vendors in existing.items():
            _VENDOR_IMPLEMENTATIONS.setdefault(method, {}).update(vendors)
    except Exception as exc:
        logger.warning("Default vendor registration failed: %s", exc)


def _record_route_attempt(
    route_trace: list[dict[str, Any]] | None,
    *,
    method: str,
    vendor: str,
    status: str,
    elapsed_ms: float | None = None,
    record_count: int | None = None,
    error: str | None = None,
    attempts: int | None = None,
) -> None:
    """Append one vendor attempt to the optional auditable route trace."""
    if route_trace is None:
        return
    attempt: dict[str, Any] = {
        "method": method,
        "vendor": vendor,
        "status": status,
    }
    if elapsed_ms is not None:
        attempt["elapsed_ms"] = round(elapsed_ms, 3)
    if record_count is not None:
        attempt["record_count"] = record_count
    if attempts is not None:
        attempt["attempts"] = attempts  # v3: 同 vendor 重试次数
    if error:
        attempt["error"] = error
    route_trace.append(attempt)


# ============================================================
# 路由执行
# ============================================================


def route_to_vendor(method: str, *args, **kwargs) -> Any:
    """路由到供应商并按降级链执行

    流程:
    1. 获取方法的降级链
    2. 依次尝试每个供应商
    3. 成功 -> 返回结果
    4. 频率限制/未配置 -> 尝试下一个
    5. 无数据 -> 返回 NO_DATA 哨兵
    6. 所有供应商失败 -> 抛异常
    """
    route_trace = kwargs.pop("_route_trace", None)
    if method in {tool for info in TOOL_CATEGORIES.values() for tool in info["tools"]}:
        ensure_default_vendor_registration()
    chain = get_vendor_chain(method)

    last_no_data: NoMarketDataError | None = None
    first_error: Exception | None = None

    for vendor in chain:
        impl = get_vendor_impl(method, vendor)
        if impl is None:
            logger.warning("No implementation for %s/%s", vendor, method)
            _record_route_attempt(
                route_trace,
                method=method,
                vendor=vendor,
                status="missing_impl",
            )
            continue

        # v3: 瞬态错误 → 同 vendor retry with backoff
        # 非瞬态错误 → 立即 fall through 到下一个 vendor
        result: Any = None
        is_empty = True
        elapsed_ms = 0.0
        attempt_count = 0
        last_transient_error: Exception | None = None
        # vendor_outcome: "success" | "no_data" | "fail" (限流/未配/fatal/transient 用尽)
        vendor_outcome = "fail"
        for attempt_idx in range(1 + _RETRY_MAX):
            attempt_count = attempt_idx + 1
            try:
                start = time.perf_counter()
                result = call_with_vendor_guard(vendor, lambda: impl(*args, **kwargs))
                elapsed_ms += (time.perf_counter() - start) * 1000
                # 数据访问契约: 校验+归一化 (必填字段缺失/字段漂移 → schema_fail,
                # 视为该供应商失败, fall through 下一家)。
                try:
                    result = validate_and_normalize(method, vendor, result)
                except ContractValidationError as e:
                    logger.warning(
                        "Vendor %s schema drift for %s: %s; trying next",
                        vendor,
                        method,
                        e,
                    )
                    _record_route_attempt(
                        route_trace,
                        method=method,
                        vendor=vendor,
                        status="schema_fail",
                        error=str(e),
                        attempts=attempt_count,
                    )
                    if first_error is None:
                        first_error = e
                    vendor_outcome = "fail"
                    break
                # Treat None and empty list/dict as "no data" → stop retry, fall through
                is_empty = result is None or (
                    isinstance(result, (list, dict)) and len(result) == 0
                )
                if is_empty:
                    # 视为 NoMarketData — 不算成功, 但 fall through 是"无数据" 不是"错误"
                    sym = kwargs.get("code", kwargs.get("symbol", "unknown"))
                    nd = NoMarketDataError(
                        f"No data for {method} from {vendor}",
                        symbol=sym,
                        vendor=vendor,
                        method=method,
                    )
                    if last_no_data is None:
                        last_no_data = nd
                    _record_route_attempt(
                        route_trace,
                        method=method,
                        vendor=vendor,
                        status="no_data",
                        error=str(nd),
                        attempts=attempt_count,
                    )
                    vendor_outcome = "no_data"
                else:
                    vendor_outcome = "success"
                # 不管是否空, 都不算 transient, 跳出 retry
                break
            except VendorRateLimitError as e:
                # 限流 → 不重试, fall through (fail)
                logger.warning(
                    "Vendor %s rate-limited for %s; trying next", vendor, method
                )
                _record_route_attempt(
                    route_trace,
                    method=method,
                    vendor=vendor,
                    status="rate_limited",
                    error=str(e),
                    attempts=attempt_count,
                )
                if first_error is None:
                    first_error = e
                vendor_outcome = "fail"
                break
            except VendorCoolingDownError as e:
                # 冷却 → 不重试, fall through (fail)
                logger.warning(
                    "Vendor %s is cooling down for %s; trying next", vendor, method
                )
                _record_route_attempt(
                    route_trace,
                    method=method,
                    vendor=vendor,
                    status="rate_limited",
                    error=str(e),
                    attempts=attempt_count,
                )
                if first_error is None:
                    first_error = e
                vendor_outcome = "fail"
                break
            except VendorNotConfiguredError as e:
                # 未配置 → 不重试, fall through (fail)
                logger.warning(
                    "Vendor %s not configured for %s; trying next", vendor, method
                )
                _record_route_attempt(
                    route_trace,
                    method=method,
                    vendor=vendor,
                    status="not_configured",
                    error=str(e),
                    attempts=attempt_count,
                )
                if first_error is None:
                    first_error = e
                vendor_outcome = "fail"
                break
            except NoMarketDataError as e:
                # 无数据 → 不重试, fall through (no_data)
                logger.warning("Vendor %s has no data for %s: %s", vendor, method, e)
                _record_route_attempt(
                    route_trace,
                    method=method,
                    vendor=vendor,
                    status="no_data",
                    error=str(e),
                    attempts=attempt_count,
                )
                if last_no_data is None:
                    last_no_data = e
                vendor_outcome = "no_data"
                break
            except VendorFatalError:
                raise
            except Exception as e:
                # v3: 区分 transient vs 永久错误
                if _is_transient_error(e) and attempt_idx < _RETRY_MAX:
                    backoff = (
                        _RETRY_BACKOFF[attempt_idx]
                        if attempt_idx < len(_RETRY_BACKOFF)
                        else _RETRY_BACKOFF[-1]
                    )
                    logger.warning(
                        "Vendor %s transient error (attempt %d/%d, backoff %.1fs): %s",
                        vendor,
                        attempt_count,
                        1 + _RETRY_MAX,
                        backoff,
                        e,
                    )
                    last_transient_error = e
                    time.sleep(backoff)
                    continue  # 同 vendor retry
                # 非 transient 或重试用尽 → fall through (fail)
                logger.warning("Vendor %s failed for %s: %s", vendor, method, e)
                _record_route_attempt(
                    route_trace,
                    method=method,
                    vendor=vendor,
                    status="error",
                    error=str(e),
                    attempts=attempt_count,
                )
                if first_error is None:
                    first_error = e
                vendor_outcome = "fail"
                break

        # v3: 如果所有 retry 都 transient 失败, fall through (fail, 不是 no_data)
        if last_transient_error is not None and vendor_outcome != "success":
            logger.warning(
                "Vendor %s exhausted %d transient retries, falling through: %s",
                vendor,
                attempt_count,
                last_transient_error,
            )
            if first_error is None:
                first_error = last_transient_error
            continue  # vendor_outcome = "fail", 不写 last_no_data

        # 处理三种结果
        if vendor_outcome == "success":
            _record_route_attempt(
                route_trace,
                method=method,
                vendor=vendor,
                status="success",
                elapsed_ms=elapsed_ms,
                record_count=len(result) if isinstance(result, list) else None,
                attempts=attempt_count if attempt_count > 1 else None,
            )
            return result
        if vendor_outcome == "no_data":
            # 显式 NoMarketDataError 已经在 except 块里记到 trace + last_no_data
            continue
        # vendor_outcome == "fail" → first_error 已设, 直接 continue
        # (不要把 rate_limit / not_configured / fatal 误归类为 no_data)
        continue

    # 所有供应商都失败
    if last_no_data is not None and first_error is None:
        # 只有当全部 vendor 都是"无数据"(非错误) 才返回 NO_DATA 哨兵
        symbol = kwargs.get("code", kwargs.get("symbol", "unknown"))
        detail = last_no_data.detail or ""
        return (
            f"NO_DATA_AVAILABLE: No data for '{symbol}' from any vendor{'. ' + detail if detail else ''}. "
            f"Do not estimate or fabricate values."
        )

    if first_error is not None:
        raise VendorFatalError(
            f"All vendors failed for {method}: {first_error}",
            method=method,
        )

    if last_no_data is not None:
        # 混合场景: 部分 vendor no_data, 部分 vendor fail → 优先 first_error
        symbol = kwargs.get("code", kwargs.get("symbol", "unknown"))
        raise VendorFatalError(
            f"All vendors failed for {method} ({symbol}): {first_error or last_no_data}",
            method=method,
        )

    raise VendorFatalError(f"No vendor available for {method}")
