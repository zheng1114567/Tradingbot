"""
全局配置管理 — 借鉴 TradingAgents' default_config.py + config.py

采用单例模式 + env 覆盖:
1. 代码设定默认值
2. .env 文件覆盖
3. TRADINGAGENTS_* / ATA_* 环境变量覆盖
"""

from __future__ import annotations

import os
import threading
from copy import deepcopy
from pathlib import Path
from typing import Any


# ============================================================
# 配置加载
# ============================================================

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_ATA_HOME = Path(
    os.getenv("ATA_HOME", os.path.join(Path.home(), ".advanced_trading_agent"))
)

# TRADINGAGENTS_* 保持向后兼容, ATA_* 是新的前缀
_ENV_OVERRIDES = {
    "ATA_LLM_PROVIDER": "llm_provider",
    "ATA_LLM_MODEL": "llm_model",
    "ATA_DEEP_THINK_LLM": "deep_think_llm",
    "ATA_QUICK_THINK_LLM": "quick_think_llm",
    "ATA_TEMPERATURE": "temperature",
    "ATA_MAX_DEBATE_ROUNDS": "max_debate_rounds",
    "ATA_OUTPUT_LANGUAGE": "output_language",
    "ATA_DATA_CACHE_DIR": "data_cache_dir",
    "ATA_RESULTS_DIR": "results_dir",
    "ATA_MEMORY_PATH": "memory_path",
    # Tushare (2026-08-08): 板块估值分位采集用 (env key 与 .env.example 的 TUSHARE_TOKEN 对齐)
    "TUSHARE_TOKEN": "tushare_token",
    # 兼容旧前缀
    "TRADINGAGENTS_LLM_PROVIDER": "llm_provider",
    "TRADINGAGENTS_DEEP_THINK_LLM": "deep_think_llm",
    "TRADINGAGENTS_QUICK_THINK_LLM": "quick_think_llm",
    "TRADINGAGENTS_TEMPERATURE": "temperature",
    "TRADINGAGENTS_MAX_DEBATE_ROUNDS": "max_debate_rounds",
    "TRADINGAGENTS_OUTPUT_LANGUAGE": "output_language",
}

_BOOL_TRUE = ("true", "1", "yes", "on")
_BOOL_FALSE = ("false", "0", "no", "off")
_VALID_PROVIDERS = frozenset(
    {"qwen", "deepseek", "openai", "kimi", "glm", "minimax", "anthropic"}
)

# Config keys whose values are file-system paths — auto-expand ~ on env-var overrides
_PATH_KEYS = frozenset(
    {
        "results_dir",
        "data_cache_dir",
        "memory_path",
    }
)


def _load_dotenv() -> None:
    """加载 .env 文件 (如果存在), 环境变量优先.

    用 python-dotenv 而不是手写解析: 正确支持引号转义/值内注释/续行.
    ``override=False`` 保证已存在的环境变量不被 .env 覆盖.
    """
    from dotenv import load_dotenv

    env_path = _PROJECT_ROOT / ".env"
    if env_path.exists():
        load_dotenv(dotenv_path=env_path, override=False)


def _coerce_env(value: str, reference) -> Any:
    """将环境变量字符串转换为目标类型"""
    if isinstance(reference, bool):
        normalized = value.strip().lower()
        if normalized in _BOOL_TRUE:
            return True
        if normalized in _BOOL_FALSE:
            return False
        raise ValueError(f"Invalid boolean: {value}")
    if isinstance(reference, int) and not isinstance(reference, bool):
        return int(value)
    if isinstance(reference, float):
        return float(value)
    return value


class Config:
    """全局配置 — 单例 (thread-safe)"""

    _instance: "Config | None" = None
    _lock = threading.Lock()

    def __new__(cls) -> "Config":
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
                    cls._instance._initialized = False
        return cls._instance

    def __init__(self) -> None:
        if self._initialized:
            return
        self._initialized = True
        _load_dotenv()
        self._config = self._build_defaults()
        self._apply_env_overrides()

    # ----------------------------------------------------------
    # 默认值
    # ----------------------------------------------------------
    @staticmethod
    def _build_defaults() -> dict[str, Any]:
        return {
            # 路径
            "project_dir": str(_PROJECT_ROOT),
            "results_dir": os.getenv("ATA_RESULTS_DIR", str(_ATA_HOME / "results")),
            "data_cache_dir": os.getenv("ATA_DATA_CACHE_DIR", str(_ATA_HOME / "cache")),
            "memory_path": os.getenv(
                "ATA_MEMORY_PATH", str(_ATA_HOME / "memory" / "memory.jsonl")
            ),
            "strategy_audit_queue_path": os.getenv(
                "ATA_STRATEGY_AUDIT_QUEUE_PATH",
                str(_ATA_HOME / "memory" / "strategy_audit_queue.jsonl"),
            ),
            # Tushare (2026-08-08): daily_basic 全市场 PE/PB + stock_basic 行业成分,
            # 供板块估值分位采集 (tier2.valuation); 无 token 时估值注入层走诚实降级标注。
            "tushare_token": os.getenv("TUSHARE_TOKEN", ""),
            # LLM
            "llm_provider": "qwen",
            "llm_model": "qwen-plus",
            # Chat+CoT 方案 (ADR-0027): 统一用 chat 模型, 思考靠 skill 的 thinking_template (CoT); 如需 thinking 模型 (MiniMax-M3 等) 前端模型槽可单独填
            "deep_think_llm": "qwen-plus",
            "quick_think_llm": "qwen-plus",
            "temperature": 0.1,
            # 运行时
            "max_debate_rounds": 2,
            "max_risk_discuss_rounds": 2,
            "output_language": "Chinese",
            # 圆桌发言模式: 第一轮流轮独立发言后, 自由讨论至多 N 条 (MaxMessageTermination)
            "roundtable_discussion_messages": 3,
            # 圆桌整场超时: 5 agent × 2 轮 = 10 次 LLM 调用; 用推理模型时每次
            # 15-30s (deepseek/MiniMax 带 <think>), 120s 只够一轮多就被截断 (用户反馈
            # "圆桌只转了一轮就停")。300s 给两轮 + 余量; LLM 真卡住仍会超时兜底。
            # 2026-08-08 (ADR-0022): 角色获得工具后轮次增加 (工具调用 + 搜索网络
            # 时间), MiniMax 实测 300s 超时 → 提到 600s。
            "roundtable_timeout": 600.0,
            # 数据
            # v3.1: 2026-08-03 应急调整 — 东财 push2 整段 IP 被反爬 ban, akshare 接口 404, sina 403.
            # 处置: 把能用的放前面, 死掉的挪到 fallback 链最末位, 让 cache miss 时快速失败
            # 而不是耗在 timeout 上. 后续 vendor 恢复后再调回原顺序.
            # 2026-08-08: 东财 push2his kline HTTP 恢复, 新增 get_daily_eastmoney 主源
            # (单请求全量 ~0.3s vs baostock socket 串行 2-6s), 提到 baostock 前面.
            # 2026-08-10 (用户反馈: 东财 DPI 屏蔽下每次 daily 先撞 eastmoney 刷屏+慢):
            # mootdx (通达信, 不封 IP, 43ms/只) 提到最前, eastmoney 降为兜底。
            "data_vendors": {
                "market_data": "local_cache,mootdx,baostock,eastmoney,akshare,tushare",
                "fundamental_data": "local_cache,baostock,tushare",
                # baostock 无 get_news/get_hot_news 实现, 移除避免惰性条目
                "news_data": "local_cache,eastmoney,akshare,eastmoney_global,sina,cls",
                # 2026-08-08: 资金流补多源 (eastmoney 实时 + akshare 兜底)
                # - 之前单源 local_cache, baostock 挂了无兜底 → 离线场景就挂
                # - eastmoney 提供实时资金流 (push2.eastmoney.com), akshare 兜底
                # 2026-08-13: get_capital_flow 已补 eastmoney 实现 (push2 fflow);
                # akshare 个股资金流实现从未落地 → 从链中移除 (missing_impl 噪音)。
                "capital_flow": "local_cache,eastmoney",
                # baostock 无 get_sector/get_limit_up_tiers/get_northbound_* 实现
                "a_share_specific": "local_cache,efinance,akshare,eastmoney",
                # baostock 无 get_etf_* 实现; 2026-08-13: 删 sina — 仅 get_etf_daily
                # 有 sina 实现 (会经"追加注册"保留在链中), 其余 etf method 的
                # sina 声称全是 missing_impl 噪音。
                "etf_data": "local_cache,akshare,eastmoney,tushare",
                # get_factors 仅 local_cache 实现 (baostock 无 get_factors)
                "analysis": "local_cache",
                # 2026-08-13: get_valuation (东财板块估值, 免费不限额) 接入链
                "valuation_data": "eastmoney",
                # 2026-08-08: risk_data 补 eastern/sina 兜底 (baostock 挂了不至于挂)
                # 2026-08-13: 删 sina — get_suspended/st_status/delisting 无 sina
                # 实现 (baostock + eastmoney 已兜底)。
                "risk_data": "local_cache,baostock,eastmoney",
            },
            # 风控
            "risk_config": {
                "max_single_position_pct": 0.10,  # 单票 ≤ 10%
                "max_sector_pct": 0.30,  # 单板块 ≤ 30%
                "max_total_pct": 0.60,  # 总仓位 ≤ 60%
                "min_daily_volume_cny": 10_000_000,  # 日成交额 ≥ 1000万
                "impact_cost_threshold": 0.30,  # 冲击成本 > 预期收益 30%  veto
                "stop_loss_pct": -0.07,  # 止损 -7%
                "take_profit_pct": 0.15,  # 止盈 15%
                "max_holding_days": 20,  # 最长持有天数
            },
            # ETF 执行性阈值（Round 2 / issue 0003）
            "etf_execution_thresholds": {
                "min_avg_daily_turnover_cny": 50_000_000,
                "min_fund_size_cny": 100_000_000,
                "max_tracking_error": 0.005,
            },
            # 回测
            "backtest_config": {
                "default_holding_days": [1, 3, 5, 10, 20],
                "primary_holding_days": 5,
                "benchmark": "000300.SH",  # 沪深300
                "slippage_bps": 3,  # 滑点 3bp
                "stamp_tax_bps": 10,  # 印花税 10bp (卖出)
                "commission_bps": 3,  # 佣金 3bp
                "min_sample_size": 30,  # 最小样本量
            },
            # 复盘与策略校准
            "review_config": {
                "review_horizons": [1, 3, 5, 10, 20],
                "primary_horizon_days": 5,
                "min_samples_to_adjust": 30,
                "min_hit_rate": 0.45,
                "min_avg_excess_return": 0.0,
                "pause_hit_rate": 0.35,
                "pause_avg_excess_return": -0.02,
            },
            # 策略规则版本: 所有确定性阈值进入同一 rulebook snapshot
            "strategy_rules": {
                "version": os.getenv("ATA_STRATEGY_RULE_VERSION", "rules-v1"),
                "rubric_thresholds": {
                    "recommend_min_total": 9,
                    "watch_below_total": 9,
                    "reject_on_risk_score": 0,
                    "neutral_floor": 0,  # v2 新增（ADR-0011 §决策 6）— data 不足时 floor=NEUTRAL
                },
            },
            # 圆桌（v2 — ADR-0008 v2 / ADR-0009 v2 / ADR-0011 联动）
            "roundtable_config": {
                "roundtable_max_rounds": 3,  # ADR-0008 v2 §决策 1
                "roundtable_min_consensus_pct": 0.60,  # ADR-0008 v2 §决策 2
                "roundtable_neutral_priority": True,  # v2 新增 — NEUTRAL 优先于加权
                "neutral_skip_attribution": True,  # v2 新增 — NEUTRAL 跳过归因
            },
        }

    # ----------------------------------------------------------
    # 环境变量覆盖
    # ----------------------------------------------------------
    def _apply_env_overrides(self) -> None:
        for env_var, config_key in _ENV_OVERRIDES.items():
            raw = os.environ.get(env_var)
            if raw is None or raw == "":
                continue
            try:
                value = _coerce_env(raw, self._config.get(config_key))
                # Validate provider whitelist
                if (
                    config_key == "llm_provider"
                    and str(value).lower() not in _VALID_PROVIDERS
                ):
                    raise ValueError(
                        f"Unsupported LLM provider: {value!r}. "
                        f"Must be one of: {', '.join(sorted(_VALID_PROVIDERS))}"
                    )
                # Validate temperature bounds
                if config_key == "temperature":
                    t = float(value)
                    if t < 0.0 or t > 2.0:
                        raise ValueError(f"Temperature must be in [0.0, 2.0], got {t}")
                self._config[config_key] = value
                if config_key == "llm_model":
                    self._config["deep_think_llm"] = value
                    self._config["quick_think_llm"] = value
                if config_key in _PATH_KEYS:
                    self._config[config_key] = str(Path(str(value)).expanduser())
            except ValueError as e:
                raise ValueError(f"Invalid value for {env_var}: {e}") from e

    # ----------------------------------------------------------
    # 公开 API
    # ----------------------------------------------------------
    def get(self, key: str, default=None) -> Any:
        return self._config.get(key, default)

    def get_all(self) -> dict[str, Any]:
        return deepcopy(self._config)

    def update(self, updates: dict[str, Any]) -> None:
        for key, value in updates.items():
            if isinstance(value, dict) and isinstance(self._config.get(key), dict):
                self._config[key].update(value)
            else:
                self._config[key] = value

    def __getitem__(self, key: str) -> Any:
        return self._config[key]

    def __contains__(self, key: str) -> bool:
        return key in self._config


# 全局实例
config = Config()
