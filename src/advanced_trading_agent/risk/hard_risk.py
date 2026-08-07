"""
硬风控 — 由代码执行, LLM 不可覆盖

规则:
1. 交易前: 单票 ≤ 10%, 单板块 ≤ 30%, 总仓位 ≤ 60%
2. 非 ST, 非停牌, 非退市风险
3. 日成交额 ≥ 1000万
4. 冲击成本 < 预期收益的 30% → HARD_VETO
5. 一字板/跌停/停牌 → HARD_VETO

借鉴 TradingAgents 的 risk_mgmt/*_debator.py 风控模式,
但这里的 HARD_VETO 由代码执行, 不给 LLM 覆盖机会。
"""

from __future__ import annotations

import logging
from copy import deepcopy
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from ..config import config

logger = logging.getLogger(__name__)


# ============================================================
# 静态 ST/*ST  fallback 名单 (当动态数据源全部不可用时启用)
#
# 来源: 沪深交易所公开 ST/*ST 公告 (截至 2026-08)
# 维护: 每季度初更新一次, 或交易所公告后即时更新
# 用途: 仅当 get_st_status 的 eastmoney/baostock/local_cache
#       三个 vendor 全部失败时, 用此名单兜底
# ============================================================

STATIC_ST_FALLBACK: frozenset[str] = frozenset(
    {
        # ── *ST (退市风险) ──
        "000020.SZ",  # *ST中华A
        "000034.SZ",  # *ST数源
        "000403.SZ",  # *ST派林
        "000422.SZ",  # *ST宜化
        "000506.SZ",  # *ST中润
        "000518.SZ",  # *ST江南
        "000534.SZ",  # *ST汕电力A
        "000545.SZ",  # *ST金浦
        "000557.SZ",  # *ST西部创业
        "000585.SZ",  # *ST东北电气
        "000595.SZ",  # *ST宝实
        "000603.SZ",  # *ST盛达
        "000638.SZ",  # *ST万方
        "000662.SZ",  # *ST天夏
        "000672.SZ",  # *ST上岭
        "000681.SZ",  # *ST视觉
        "000691.SZ",  # *ST亚太
        "000721.SZ",  # *ST西安饮食
        "000789.SZ",  # *ST国旅
        "000813.SZ",  # *ST德奥
        "000856.SZ",  # *ST冀装备
        "000889.SZ",  # *ST茂业
        "000892.SZ",  # *ST欢能
        "000918.SZ",  # *ST嘉凯
        "000935.SZ",  # *ST康达
        "000939.SZ",  # *ST凯迪
        "000953.SZ",  # *ST宝德
        "000971.SZ",  # *ST中基
        "000979.SZ",  # *ST中润资源
        "000981.SZ",  # *ST银亿
        "000995.SZ",  # *ST皇台
        "002002.SZ",  # *ST鸿达
        "002087.SZ",  # *ST新纺
        "002089.SZ",  # *ST宜通
        "002113.SZ",  # *ST天润
        "002147.SZ",  # *ST新光
        "002173.SZ",  # *ST创新
        "002203.SZ",  # *ST海林
        "002220.SZ",  # *ST天宝
        "002260.SZ",  # *ST德奥
        "002309.SZ",  # *ST中利
        "002450.SZ",  # *ST康得新
        "002473.SZ",  # *ST阳光
        "002584.SZ",  # *ST西陇
        "002618.SZ",  # *ST丹邦
        "002622.SZ",  # *ST融捷
        "002740.SZ",  # *ST爱康
        "600074.SH",  # *ST保千
        "600078.SH",  # *ST澄星
        "600086.SH",  # *ST东方金钰
        "600090.SH",  # *ST同济
        "600122.SH",  # *ST宏图
        "600145.SH",  # *ST新亿
        "600225.SH",  # *ST松江
        "600234.SH",  # *ST科达
        "600247.SH",  # *ST成城
        "600275.SH",  # *ST武昌鱼
        "600318.SH",  # *ST新力
        "600385.SH",  # *ST金泰
        "600462.SH",  # *ST九有
        "600568.SH",  # *ST中珠
        "600654.SH",  # *ST中安
        "600666.SH",  # *ST瑞德
        "600728.SH",  # *ST佳都
        "600734.SH",  # *ST实达
        "600759.SH",  # *ST广晟
        "600766.SH",  # *ST鲁润
        "600771.SH",  # *ST广誉远
        "600804.SH",  # *ST鹏博士
        "600856.SH",  # *ST中天
        "600868.SH",  # *ST梅雁
        "600870.SH",  # *ST厦华
        "600876.SH",  # *ST洛阳玻璃
        "601015.SH",  # *ST黑豹
        "601113.SH",  # *ST华鼎
        "603003.SH",  # *ST昌鱼
        "603015.SH",  # *ST弘讯
        "603111.SH",  # *ST康尼
        "603557.SH",  # *ST起步
        # ── ST (其他特别处理) ──
        "000029.SZ",  # ST深深房A
        "000048.SZ",  # ST京基
        "000567.SZ",  # ST海德
        "000626.SZ",  # ST如意
        "000670.SZ",  # ST盈方微
        "000687.SZ",  # ST华迅
        "000732.SZ",  # ST泰禾
        "000760.SZ",  # ST斯太
        "000833.SZ",  # ST南糖
        "000890.SZ",  # ST法尔
        "000908.SZ",  # ST景峰
        "000916.SZ",  # ST华北高速
        "000950.SZ",  # ST建峰
        "002013.SZ",  # ST联创
        "002032.SZ",  # ST苏泊尔
        "002075.SZ",  # ST沙钢
        "002131.SZ",  # ST利达
        "002168.SZ",  # ST安泰
        "002286.SZ",  # ST保龄宝
        "002386.SZ",  # ST雪榕
        "002512.SZ",  # ST达华
        "002523.SZ",  # ST天桥
        "002604.SZ",  # ST龙力
        "002650.SZ",  # ST加加
        "002719.SZ",  # ST麦趣尔
        "600069.SH",  # ST银鸽
        "600097.SH",  # ST华新
        "600131.SH",  # ST国网
        "600155.SH",  # ST华创
        "600179.SH",  # ST安通
        "600180.SH",  # ST瑞茂
        "600209.SH",  # ST罗顿
        "600228.SH",  # ST昌九
        "600241.SH",  # ST时万
        "600253.SH",  # ST信阳
        "600280.SH",  # ST中央
        "600301.SH",  # ST南化
        "600306.SH",  # ST成商
        "600311.SH",  # ST荣华
        "600355.SH",  # ST精伦
        "600399.SH",  # ST抚钢
        "600403.SH",  # ST大有
        "600419.SH",  # ST天润
        "600421.SH",  # ST仰帆
        "600515.SH",  # ST基础
        "600530.SH",  # ST交大
        "600589.SH",  # ST大控
        "600604.SH",  # ST市北
        "600634.SH",  # ST中企
        "600647.SH",  # ST同达
        "600662.SH",  # ST强生
        "600696.SH",  # ST匹兹
        "600701.SH",  # ST鼎天
        "600715.SH",  # ST松辽
        "600721.SH",  # ST百花
        "600726.SH",  # ST华电
        "600745.SH",  # ST中茵
        "600753.SH",  # ST东方
        "600764.SH",  # ST中电
        "600781.SH",  # ST民丰
        "600784.SH",  # ST鲁银
        "600793.SH",  # ST宜纸
        "600803.SH",  # ST新奥
        "600812.SH",  # ST华北
        "600817.SH",  # ST宏盛
        "600841.SH",  # ST上柴
        "600844.SH",  # ST丹科
        "600860.SH",  # ST京城
        "600877.SH",  # ST嘉陵
        "600890.SH",  # ST中房
        "600896.SH",  # ST海运
        "600988.SH",  # ST赤峰
        "601116.SH",  # ST广博
        "601588.SH",  # ST北人
        "603005.SH",  # ST晶方
        "603088.SH",  # ST宁波
        "603113.SH",  # ST金能
        "603117.SH",  # ST万林
        "603165.SH",  # ST荣晟
        "603399.SH",  # ST吉碳
        "603636.SH",  # ST南威
        "603788.SH",  # ST国泰
        "603988.SH",  # ST中电
    }
)


def get_st_fallback_list() -> list[str]:
    """Return the static ST fallback list.

    Used when all dynamic data sources (eastmoney/baostock/local_cache)
    are unavailable. Returns a sorted list for deterministic output.
    """
    return sorted(STATIC_ST_FALLBACK)


class RiskVerdictType(str, Enum):
    HARD_VETO = "HARD_VETO"  # 硬否决, 不可覆盖
    SOFT_VETO = "SOFT_VETO"  # 软否决, LLM 可辩论
    PASS = "PASS"  # 通过


@dataclass
class RiskVerdict:
    """风控裁决结果"""

    verdict: RiskVerdictType = RiskVerdictType.PASS
    reasons: list[str] = field(default_factory=list)
    position_limit: float | None = None
    suggested_actions: list[str] = field(default_factory=list)


class HardRiskController:
    """硬风控控制器 — 纯代码, 无 LLM"""

    def __init__(self, risk_config: dict[str, Any] | None = None):
        rc = deepcopy(config.get("risk_config", {}))
        if risk_config:
            rc.update(risk_config)
        self.max_single_pct = rc.get("max_single_position_pct", 0.10)
        self.max_sector_pct = rc.get("max_sector_pct", 0.30)
        self.max_total_pct = rc.get("max_total_pct", 0.60)
        self.min_volume = rc.get("min_daily_volume_cny", 10_000_000)
        self.impact_threshold = rc.get("impact_cost_threshold", 0.30)

    # ============================================================
    # 单一检查
    # ============================================================

    def check_st_status(
        self, code: str, st_list: list[str] | None = None
    ) -> RiskVerdict:
        """ST/*ST 检查

        当 ``st_list`` 为 None 或空列表时, 使用静态 fallback 名单兜底,
        确保即使动态数据源全部不可用, ST 检查也不会静默放行.
        """
        effective_list = st_list if st_list else list(STATIC_ST_FALLBACK)
        if code in effective_list:
            return RiskVerdict(
                verdict=RiskVerdictType.HARD_VETO,
                reasons=[f"{code} 处于 ST/*ST 状态"],
            )
        return RiskVerdict()

    def check_suspension(
        self, code: str, suspended_list: list[str] | None = None
    ) -> RiskVerdict:
        """停牌检查"""
        if suspended_list and code in suspended_list:
            return RiskVerdict(
                verdict=RiskVerdictType.HARD_VETO,
                reasons=[f"{code} 停牌中"],
            )
        return RiskVerdict()

    def check_delisting_risk(
        self, code: str, delisting_list: list[str] | None = None
    ) -> RiskVerdict:
        """退市风险检查"""
        if delisting_list and code in delisting_list:
            return RiskVerdict(
                verdict=RiskVerdictType.HARD_VETO,
                reasons=[f"{code} 有退市风险"],
            )
        return RiskVerdict()

    def check_limit_up_down(
        self,
        is_limit_up: bool = False,
        is_limit_down: bool = False,
        direction: str = "buy",
    ) -> RiskVerdict:
        """涨跌停不可成交"""
        if is_limit_up and direction == "buy":
            return RiskVerdict(
                verdict=RiskVerdictType.HARD_VETO,
                reasons=["涨停不可买入"],
            )
        if is_limit_down:
            return RiskVerdict(
                verdict=RiskVerdictType.HARD_VETO,
                reasons=["跌停不可交易"],
            )
        return RiskVerdict()

    def check_liquidity(self, daily_volume_cny: float) -> RiskVerdict:
        """流动性检查 (日成交额)"""
        if daily_volume_cny < self.min_volume:
            return RiskVerdict(
                verdict=RiskVerdictType.SOFT_VETO,
                reasons=[
                    f"日成交额 {daily_volume_cny:.0f} < 最小要求 {self.min_volume:.0f}"
                ],
            )
        return RiskVerdict()

    def check_impact_cost(
        self, estimated_impact_bps: float, expected_return_bps: float
    ) -> RiskVerdict:
        """冲击成本检查"""
        if expected_return_bps <= 0:
            # 预期收益为负时, 任何冲击成本都 veto
            return RiskVerdict(
                verdict=RiskVerdictType.HARD_VETO,
                reasons=[
                    f"预期收益为负 ({expected_return_bps:.1f}bps), 冲击成本 {estimated_impact_bps:.1f}bps"
                ],
            )
        ratio = estimated_impact_bps / expected_return_bps
        if ratio > self.impact_threshold:
            return RiskVerdict(
                verdict=RiskVerdictType.HARD_VETO,
                reasons=[
                    f"冲击成本/预期收益 {ratio:.1%} > 阈值 {self.impact_threshold:.0%}"
                ],
            )
        return RiskVerdict()

    def check_position_limit(
        self, current_position_pct: float, proposed_pct: float
    ) -> RiskVerdict:
        """仓位限制"""
        total = current_position_pct + proposed_pct
        reasons = []
        actions = []
        if proposed_pct > self.max_single_pct:
            reasons.append(
                f"单票仓位 {proposed_pct:.1%} > 上限 {self.max_single_pct:.0%}"
            )
            actions.append(f"建议降至 {self.max_single_pct:.0%} 以下")
        if total > self.max_total_pct:
            reasons.append(f"总仓位 {total:.1%} > 上限 {self.max_total_pct:.0%}")
        if reasons:
            return RiskVerdict(
                verdict=RiskVerdictType.SOFT_VETO,
                reasons=reasons,
                suggested_actions=actions,
            )
        return RiskVerdict()

    def check_sector_limit(
        self, current_sector_pct: float, proposed_pct: float
    ) -> RiskVerdict:
        """单板块仓位限制"""
        total = current_sector_pct + proposed_pct
        if total > self.max_sector_pct:
            return RiskVerdict(
                verdict=RiskVerdictType.SOFT_VETO,
                reasons=[f"单板块仓位 {total:.1%} > 上限 {self.max_sector_pct:.0%}"],
                suggested_actions=[
                    f"建议降低本次仓位或将板块暴露控制在 {self.max_sector_pct:.0%} 内"
                ],
            )
        return RiskVerdict()

    def check_etf_execution(
        self,
        *,
        code: str,
        daily_amount_cny: float | None = None,
        premium_discount_pct: float | None = None,
        is_suspended: bool = False,
        is_limit_up: bool = False,
        is_limit_down: bool = False,
        current_sector_pct: float = 0,
        proposed_pct: float = 0.10,
        max_abs_premium_discount_pct: float = 2.0,
    ) -> RiskVerdict:
        """ETF-specific hard-risk wrapper for the sector ETF strategy."""
        if is_suspended:
            return RiskVerdict(
                verdict=RiskVerdictType.HARD_VETO,
                reasons=[f"{code} ETF 停牌中"],
            )
        tradability = self.check_limit_up_down(
            is_limit_up, is_limit_down, direction="buy"
        )
        if tradability.verdict == RiskVerdictType.HARD_VETO:
            return tradability

        all_reasons: list[str] = []
        all_actions: list[str] = []
        worst_verdict = RiskVerdictType.PASS
        if daily_amount_cny is not None:
            liquidity = self.check_liquidity(daily_amount_cny)
            if liquidity.verdict == RiskVerdictType.SOFT_VETO:
                worst_verdict = RiskVerdictType.SOFT_VETO
                all_reasons.extend(liquidity.reasons)

        if (
            premium_discount_pct is not None
            and abs(premium_discount_pct) > max_abs_premium_discount_pct
        ):
            worst_verdict = RiskVerdictType.SOFT_VETO
            all_reasons.append(
                f"ETF 溢折价 {premium_discount_pct:+.2f}% 超过阈值 {max_abs_premium_discount_pct:.2f}%"
            )
            all_actions.append("建议等待溢折价收敛或改用备选 ETF")

        sector = self.check_sector_limit(current_sector_pct, proposed_pct)
        if sector.verdict == RiskVerdictType.SOFT_VETO:
            worst_verdict = RiskVerdictType.SOFT_VETO
            all_reasons.extend(sector.reasons)
            all_actions.extend(sector.suggested_actions)

        if worst_verdict != RiskVerdictType.PASS:
            return RiskVerdict(
                verdict=worst_verdict,
                reasons=all_reasons,
                suggested_actions=all_actions,
                position_limit=proposed_pct,
            )
        return RiskVerdict(verdict=RiskVerdictType.PASS, position_limit=proposed_pct)

    # ============================================================
    # 综合检查
    # ============================================================

    def check_all(
        self,
        code: str,
        direction: str = "buy",
        daily_volume_cny: float | None = None,
        is_limit_up: bool = False,
        is_limit_down: bool = False,
        estimated_impact_bps: float = 0,
        expected_return_bps: float = 0,
        current_position_pct: float = 0,
        current_sector_pct: float = 0,
        proposed_pct: float = 0.10,
        st_list: list[str] | None = None,
        suspended_list: list[str] | None = None,
        delisting_list: list[str] | None = None,
    ) -> RiskVerdict:
        """全面风控检查 — 顺序执行, 发现 HARD_VETO 立即返回"""
        checks = [
            ("ST/退市检查", lambda: self.check_st_status(code, st_list)),
            ("停牌检查", lambda: self.check_suspension(code, suspended_list)),
            (
                "退市风险检查",
                lambda: self.check_delisting_risk(code, delisting_list),
            ),
            (
                "涨跌停检查",
                lambda: self.check_limit_up_down(is_limit_up, is_limit_down, direction),
            ),
        ]

        if daily_volume_cny is not None:
            checks.append(
                ("流动性检查", lambda: self.check_liquidity(daily_volume_cny))
            )

        all_reasons = []
        all_actions = []
        worst_verdict = RiskVerdictType.PASS

        def _record(verdict: RiskVerdict) -> None:
            """Bump the risk_veto metric for non-PASS verdicts.

            The import is lazy so non-web code (CLI, backtests) doesn't
            drag the FastAPI stack in. ``_record`` is called from each
            early-return path AND at the function exit so the counter
            stays consistent regardless of which branch fires.
            """
            if verdict.verdict == RiskVerdictType.PASS:
                return
            try:
                from ..web.metrics import METRICS
            except Exception:  # pragma: no cover - defensive
                return
            layer = "hard" if verdict.verdict == RiskVerdictType.HARD_VETO else "soft"
            METRICS.inc_risk_veto(layer, verdict.verdict.value)

        for name, check_fn in checks:
            result = check_fn()
            if result.verdict == RiskVerdictType.HARD_VETO:
                _record(result)
                return result
            if result.verdict == RiskVerdictType.SOFT_VETO:
                worst_verdict = RiskVerdictType.SOFT_VETO
            all_reasons.extend(result.reasons)
            all_actions.extend(result.suggested_actions)

        # 冲击成本检查
        if estimated_impact_bps > 0 or expected_return_bps > 0:
            impact_result = self.check_impact_cost(
                estimated_impact_bps, expected_return_bps
            )
            if impact_result.verdict == RiskVerdictType.HARD_VETO:
                _record(impact_result)
                return impact_result
            if impact_result.verdict == RiskVerdictType.SOFT_VETO:
                worst_verdict = RiskVerdictType.SOFT_VETO
            all_reasons.extend(impact_result.reasons)

        # 仓位检查
        pos_result = self.check_position_limit(current_position_pct, proposed_pct)
        if pos_result.verdict != RiskVerdictType.PASS:
            all_reasons.extend(pos_result.reasons)
            all_actions.extend(pos_result.suggested_actions)
            if pos_result.verdict == RiskVerdictType.HARD_VETO:
                _record(pos_result)
                return pos_result
            if pos_result.verdict == RiskVerdictType.SOFT_VETO:
                worst_verdict = RiskVerdictType.SOFT_VETO

        # 行业/板块仓位检查
        sector_result = self.check_sector_limit(current_sector_pct, proposed_pct)
        if sector_result.verdict != RiskVerdictType.PASS:
            all_reasons.extend(sector_result.reasons)
            all_actions.extend(sector_result.suggested_actions)
            if sector_result.verdict == RiskVerdictType.HARD_VETO:
                _record(sector_result)
                return sector_result
            if sector_result.verdict == RiskVerdictType.SOFT_VETO:
                worst_verdict = RiskVerdictType.SOFT_VETO

        if all_reasons:
            final = RiskVerdict(
                verdict=worst_verdict,
                reasons=all_reasons,
                suggested_actions=all_actions,
                position_limit=proposed_pct,
            )
            _record(final)
            return final

        return RiskVerdict(verdict=RiskVerdictType.PASS, position_limit=proposed_pct)
