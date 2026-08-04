# UI 高保真原型（v3 mockup · 5 个独立入口）

> **配套**: [tokens.md](../tokens.md) / [components.md](../components.md) / [audit-fixlog.md](../audit-fixlog.md)
> **设计风格**: v3 · 极简（4 tab · 圆桌 sub-toggle · 去装饰）
> **CSS 真实**: 全部引用 `../../src/advanced_trading_agent/web/static/app.css`，无内联
> **本目录文件**:

| 文件 | 视图 | 默认 hash | 默认 sub | 截图 |
|------|------|----------|---------|------|
| `01-roundtable-done.html` | 圆桌 · 已完成裁定 | `#roundtable` | `done` | `shots/01-roundtable-done.png` |
| `02-roundtable-live.html` | 圆桌 · 运行中 | `#roundtable` | `live` | `shots/02-roundtable-live.png` |
| `03-data.html` | 数据 tab | `#data` | — | `shots/03-data.png` |
| `04-risk.html` | 风控 tab | `#risk` | — | `shots/04-risk.png` |
| `05-account.html` | 账户 tab | `#account` | — | `shots/05-account.png` |
| `preview.html` | 总览（mockup 控制器，4 tab 全可切） | 跟随 hash/query | 跟随 query | — |
| `preview-standalone.html` | 总览（app.css 内联备份，可单独发） | 跟随 hash/query | 跟随 query | — |
| `preview-v4.html` | 历史版（v4 6 tab + 多色边条，**已废**，仅留档） | — | — | — |
| `viewport-check.html` | 视口宽高调试辅助 | — | — | — |

## 1. 启动

```powershell
# 任一方式起本地 server (mockup 全是静态 HTML, 无后端)
$env:Path = ".\.venv\Scripts;$env:Path"
Set-Location "C:\Users\Administrator\Desktop\trading agent\advanced_trading_agent\docs\design\mockups"
python -m http.server 8765 --bind 127.0.0.1
```

然后浏览器开:
- http://127.0.0.1:8765/01-roundtable-done.html
- http://127.0.0.1:8765/02-roundtable-live.html
- http://127.0.0.1:8765/03-data.html
- http://127.0.0.1:8765/04-risk.html
- http://127.0.0.1:8765/05-account.html
- http://127.0.0.1:8765/preview.html （总览控制器）

> **注**: mockup 通过相对路径 `../../src/advanced_trading_agent/web/static/app.css` 引用真实 CSS。
> 必须从 `docs/design/mockups/` 目录起 server，路径才解析对。

## 2. 视图差异

### 01 圆桌 · 已完成
- 顶栏 sub-toggle 显示「已完成」on
- Hero: 路线判定为最终结论
- KPI 4 项 (2×2)：板块覆盖 / 数据健康 / 圆桌一致性 / 风控评分
- 圆桌裁定表：4 席位 (PolicyAnalyst / SectorHotspot / RiskManager / Moderator) + 立场 chip
- 右侧 sticky 风控侧栏：5 条指标 (单票/集中度/估值/止损/回撤)

### 02 圆桌 · 运行中
- 顶栏 sub-toggle 显示「运行中」on
- Hero: 进行中 + 阶段高亮
- 4 阶段 chat-thread: 上下文 / 数据 / 讨论 / 风险复核
  - Moderator 居中开场
  - PolicyAnalyst / SectorHotspot 先后发言（带 ev_xxxxx 引用）
  - RiskManager 反驳 (Rebuttal 灰左边)
  - Moderator 综合
  - 末尾 typing dots
- 右侧 sticky 风控侧栏：`--/100 计算中`

### 03 数据 tab
- Top 10 板块候选表
- 5 通道覆盖统计
- 失败票列表（如有）
- 缓存日期 + 耗时

### 04 风控 tab
- 3 stat card (硬风控规则数 / 通过率 / 拦截次数)
- 5 指标规则列表 (单票上限 / 行业集中度 / 估值分位 / 止损线 / 单日回撤)
- 硬风控规约说明（不构成交易建议）

### 05 账户 tab
- 3 stat card (累计净值 / 持仓数 / 浮动盈亏)
- 净值曲线 SVG
- 持仓表 7 只 (代码 / 名称 / 数量 / 成本 / 现价 / 浮动 / 状态 chip)
- 资金流水入口

## 3. 截图脚本

```powershell
# 1440×2200 viewport 截 5 张 PNG
$ms = Get-Command msedge.exe -ErrorAction SilentlyContinue
if ($ms) {
  $exe = $ms.Source
  foreach ($p in @(
    @{url='01-roundtable-done.html'; out='shots/01-roundtable-done.png'},
    @{url='02-roundtable-live.html'; out='shots/02-roundtable-live.png'},
    @{url='03-data.html'; out='shots/03-data.png'},
    @{url='04-risk.html'; out='shots/04-risk.png'},
    @{url='05-account.html'; out='shots/05-account.png'}
  )) {
    & $exe --headless=new --disable-gpu --hide-scrollbars `
      --window-size=1440,2200 --screenshot=$($p.out) "http://127.0.0.1:8765/$($p.url)"
  }
}
```

## 4. 极简设计原则

- 去：阶段分块 / 多色边条 / avatar 渐变 / Moderator dashed 居中 / ev 引用小框
- 留：立场 chip 颜色 + 简单 Rebuttal 灰左边线 + 数据 KPI 数字

参见 `audit-fixlog.md` § 14「4-tab 路线」决策记录。

## 5. 何时更新

- 改 `app.css` → 重启 server 即可（mockup 实时刷新）
- 改 `tokens.md` / `components.md` → 同步更新 mockup 内文字/标签
- 改布局 → 更新对应 mockup 文件

## 6. 维护

- 任务书: `docs/issues/2026-08-round2-revision/0010-ui-design-brief.md`
- 上次更新: 2026-08-04
