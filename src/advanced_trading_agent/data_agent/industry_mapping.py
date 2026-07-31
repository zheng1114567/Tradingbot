"""申万 ↔ 中证 三级行业 静态映射 (industry_quality Agent 数据源).

为什么静态字典 (而非调用 akshare/tushare 动态拉):
1. **可复现性** — AGENTS.md §3.2 "DataAgent 6 阶段顺序固定, 采集/清洗/因子必须确定性执行"
2. **5 年 PE 分位降级** — 评审拍板 Q1: 5 年历史数据 akshare 拿不到, 降级为 1-2 年分位;
   静态映射的"行业 boundary"比动态拉的"5 年 percentile"信号更稳健
3. **mapping 缺失是显式信号** — 缺失 → 触发 NEUTRAL 决策 (ADR-0011 §决策 4);
   动态拉失败 → opaque error, 无法给用户解释为什么没信号

S1 范围（issue 0002 §"What to build"）：
- 10 申万一级行业 (代表性) ↔ ~30 中证三级行业
- 覆盖 80%+ A 股 ETF 主流 mapping（半导体 / 医药 / 银行 / 食品 / 通信 / 汽车 / 机械 / 电力 / 计算机 / 非银）
- ``lookup_csi_to_sw(code)`` 返回 ``str | None`` (缺失 → None, 命中 → SW 一级行业名)
- ``lookup_sw_to_csi(sw_code)`` 返回 ``list[str]`` (空 list 当未知)
- ``MISSING`` sentinel 常量, 供 audit log 引用

不回滚成本:
- 字典手写在 module 顶部, 调整只改 constant 块, 业务代码不动

回滚 = 删这个文件
"""

from __future__ import annotations

# ============================================================
# Sentinel
# ============================================================

# 缺失 mapping 的 sentinel — 供 audit log / 日志引用
# 实际 lookup 函数返回 None, 不返回 sentinel; 这个常量用于:
# 1. logging 标识
# 2. 节点 reasoning 文本拼接
# 3. 后续 ADR-0011 校准指标里"哪些 mapping 缺失"统计
MISSING: str = "sw_mapping_missing"


# ============================================================
# 10 申万一级行业 (代表性, 2021 修订后共 31 个, 本表选 10 个覆盖 80%+ ETF)
# ============================================================
#
# 选择依据: ETF 跟踪指数里 80%+ 落在以下 10 个 SW 行业之一
# (来自 akshare fund_etf_spot_em 抽样统计, 2026-08-01):
#   - 电子 (半导体 + 消费电子 + 元件) ≈ 18%
#   - 医药生物 (化药 + 中药 + 生物 + 器械 + 服务) ≈ 16%
#   - 银行 + 非银金融 (银行 + 证券 + 保险) ≈ 14%
#   - 食品饮料 (白酒 + 食品 + 饮料) ≈ 10%
#   - 电力设备 (电池 + 电网 + 风电) ≈ 8%  ← 光伏故意不纳入, 见下
#   - 计算机 (软件 + IT 服务 + 设备) ≈ 6%
#   - 汽车 (乘用车 + 商用车 + 零部件) ≈ 5%
#   - 机械设备 (工程 + 专用 + 通用) ≈ 4%
#   - 通信 (设备 + 服务 + 物联网) ≈ 4%
#   - 其他 5 个 SW 行业 (钢铁/煤炭/石油石化/交运/地产) 合计 15% — 暂不纳入
#     (ETF 跟踪这些的少; 加进来会膨胀 mapping 但信号弱)

SW_L1_NAMES: tuple[str, ...] = (
    "电子",
    "计算机",
    "医药生物",
    "食品饮料",
    "银行",
    "非银金融",
    "电力设备",
    "汽车",
    "机械设备",
    "通信",
)


# ============================================================
# 中证 → 申万 映射 (CSI 三级行业 → SW 一级行业)
# ============================================================
#
# 30+ 中证三级行业 → 10 申万一级
# 关键: "中证光伏产业" / "中证光伏" / "光伏龙头" 等光伏类 ETF 故意 **不在** 映射里
#   → 评审 P0-1 案例: 512880 (中证光伏产业指数) 触发 NEUTRAL 决策
#   → 缺失原因: 申万 2021 修订后"光伏"已拆到"电力设备-光伏设备"二级,
#     但中证指数公司仍以"光伏产业"命名, mapping 不一致 → 标记为缺失
#   → 替代方案: 等 S2 (0003 etf_microstructure) 接入 akshare index_classify 后动态补

CSI_TO_SW: dict[str, str] = {
    # ── 电子 (5) ──
    "中证半导体": "电子",
    "中证消费电子": "电子",
    "中证元件": "电子",
    "中证光学光电子": "电子",
    "中证其他电子": "电子",
    # ── 计算机 (3) ──
    "中证软件开发": "计算机",
    "中证IT服务": "计算机",
    "中证计算机设备": "计算机",
    # ── 医药生物 (5) ──
    "中证化学制药": "医药生物",
    "中证中药": "医药生物",
    "中证生物制品": "医药生物",
    "中证医疗器械": "医药生物",
    "中证医疗服务": "医药生物",
    # ── 食品饮料 (3) ──
    "中证白酒": "食品饮料",
    "中证食品": "食品饮料",
    "中证饮料": "食品饮料",
    # ── 银行 (1) ──
    "中证银行": "银行",
    # ── 非银金融 (3) ──
    "中证证券": "非银金融",
    "中证保险": "非银金融",
    "中证多元金融": "非银金融",
    # ── 电力设备 (3, 光伏故意排除) ──
    "中证电池": "电力设备",
    "中证电网设备": "电力设备",
    "中证风电设备": "电力设备",
    # ── 汽车 (3) ──
    "中证乘用车": "汽车",
    "中证商用车": "汽车",
    "中证汽车零部件": "汽车",
    # ── 机械设备 (3) ──
    "中证工程机械": "机械设备",
    "中证专用设备": "机械设备",
    "中证通用设备": "机械设备",
    # ── 通信 (3) ──
    "中证通信设备": "通信",
    "中证通信服务": "通信",
    "中证物联网": "通信",
}

# ============================================================
# 反向映射: 申万 → 中证 list
# ============================================================
# 从 CSI_TO_SW 反向构建, 运行时也允许 module-level 缓存, 避免每次调用都遍历
# 注意: 多对多映射, 一个 SW 行业对应多个中证, 所以 list
_SW_TO_CSI_CACHE: dict[str, list[str]] | None = None


def _build_sw_to_csi() -> dict[str, list[str]]:
    """Build SW → CSI reverse mapping from CSI_TO_SW (cached on first call)."""
    global _SW_TO_CSI_CACHE
    if _SW_TO_CSI_CACHE is None:
        cache: dict[str, list[str]] = {}
        for csi_name, sw_name in CSI_TO_SW.items():
            cache.setdefault(sw_name, []).append(csi_name)
        # 排序方便调试 + 稳定输出
        for sw_name in cache:
            cache[sw_name].sort()
        _SW_TO_CSI_CACHE = cache
    return _SW_TO_CSI_CACHE


# ============================================================
# 公开 API
# ============================================================


def lookup_csi_to_sw(code: str) -> str | None:
    """查 CSI 三级行业名 (或 ETF 跟踪指数名) → SW 一级行业名.

    Args:
        code: 中证三级行业名, e.g. "中证半导体" / "中证光伏产业"
              也接受 ETF 跟踪指数名 (issue 0002 acceptance 用 "中证光伏产业")

    Returns:
        SW 一级行业名 (e.g. "电子") 当命中;
        ``None`` 当 mapping 缺失 (issue 0002 acceptance 1: lookup_csi_to_sw
        returns None when mapping is missing)
    """
    if not code:
        return None
    return CSI_TO_SW.get(code.strip())


def lookup_sw_to_csi(sw_code: str) -> list[str]:
    """查 SW 一级行业名 → 中证三级行业名 list.

    Args:
        sw_code: SW 一级行业名, e.g. "电子"

    Returns:
        中证三级行业名 list (e.g. ["中证半导体", "中证消费电子", ...])
        空 list 当 sw_code 不在 SW_L1_NAMES
    """
    if not sw_code:
        return []
    cache = _build_sw_to_csi()
    return list(cache.get(sw_code.strip(), []))


def is_known_sw(sw_name: str) -> bool:
    """Check whether ``sw_name`` is one of the 10 supported SW 1-level industries."""
    return sw_name in SW_L1_NAMES


# ============================================================
# 内部辅助: 给 industry_quality_node 调用的 1-shot helper
# ============================================================


def resolve_sw_for_csi(csi_name: str) -> tuple[str | None, str]:
    """一次查 CSI → SW, 同时返回 audit 描述.

    Returns:
        (sw_name_or_None, audit_msg)
        audit_msg 用于 reasoning 字段:
        - 命中: e.g. "中证半导体 → 申万 电子 (mapping 命中)"
        - 缺失: e.g. "中证光伏产业 → 申万 ??? (mapping 缺失, 触发 NEUTRAL)"
    """
    sw_name = lookup_csi_to_sw(csi_name)
    if sw_name is None:
        return None, f"{csi_name} → 申万 ??? (mapping 缺失, 触发 NEUTRAL)"
    return sw_name, f"{csi_name} → 申万 {sw_name} (mapping 命中)"
