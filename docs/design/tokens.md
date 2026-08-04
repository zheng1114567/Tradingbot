# 设计令牌（Design Tokens）

> **来源**: `src/advanced_trading_agent/web/static/app.css` `:root` / `[data-theme="dark"]` 块
> **版本**: v1.0（配套 v3.1 UI 改造）
> **覆盖范围**: 所有 UI 必须消费 `var(--*)`；不允许硬编码 hex / px 阴影 / 字体名。
> **亮 / 暗双主题**: 38 个 base token 在两个主题下都给出值。无样式缺失，无 fallback。

---

## 1. 速查

| 类别 | 数量 | 命名约定 |
|------|------|----------|
| 基底色 | 9 | `bg-0`…`bg-4`（5 阶深浅）+ `line` / `line-strong` / `line-soft`（3 阶边线）|
| 文本色 | 4 | `ink-0`（主文）…`ink-3`（最弱）|
| 品牌色 | 5 | `brand` / `brand-bright` / `brand-dim` / `brand-soft` / `brand-glow` |
| 状态色 | 5 | `green` / `amber` / `red` / `blue` / `violet`，各带 `-soft` |
| 阴影 | 3 | `shadow-sm` / `shadow` / `shadow-lg` |
| 圆角 | 4 | `radius-sm` / `radius` / `radius-lg` / `radius-xl` |
| 字体 | 3 | `font-sans` / `font-serif` / `font-mono` |

**总计**: 38 个 base token + 29 个派生（`color-mix()` / `var()` 嵌套）= 67 个定义。

---

## 2. 基底色（背景层）

| Token | 亮主题 | 暗主题 | 用途 |
|-------|--------|--------|------|
| `--bg-0` | `#f5f1e8` 暖米白 | `#0e1216` 墨黑 | 页面底色（带 radial gradient brand-soft 顶部） |
| `--bg-1` | `#fbf8f1` 偏白米 | `#161b21` | input / 二级面板底 |
| `--bg-2` | `#ffffff` 纯白 | `#1c222a` | 卡片底（最强对比） |
| `--bg-3` | `#efe9da` 米黄 | `#232a33` | 分隔区 / hover |
| `--bg-4` | `#e6dfcb` 深米 | `#2c333d` | 强分隔 / 选中态 |
| `--line` | `rgba(74,58,42,.10)` | `rgba(220,220,220,.08)` | 默认边线 |
| `--line-strong` | `rgba(74,58,42,.18)` | `rgba(220,220,220,.15)` | 强调边线 / focus |
| `--line-soft` | `rgba(74,58,42,.05)` | `rgba(220,220,220,.04)` | 弱化分隔 |

---

## 3. 文本色（ink 层）

| Token | 亮主题 | 暗主题 | 用途 |
|-------|--------|--------|------|
| `--ink-0` | `#1f1812` 深炭 | `#f0ebe2` 暖白 | 主文 / 标题 |
| `--ink-1` | `#3d3225` | `#c7beb0` | 次文 / body |
| `--ink-2` | `#6b5d4d` | `#8b8478` | 辅助 / hint |
| `--ink-3` | `#9c8e7c` | `#5e5850` | 占位 / disabled |

---

## 4. 品牌色（brand = 深赤陶）

| Token | 亮主题 | 暗主题 | 用途 |
|-------|--------|--------|------|
| `--brand` | `#c75f3c` | `#e08560` | 主按钮 / 强调链接 / 立场 chip |
| `--brand-bright` | `#d97b5a` | `#f0a27f` | hover |
| `--brand-dim` | `#9a4828` | `#b75a37` | active / pressed |
| `--brand-soft` | `rgba(199,95,60,.10)` | `rgba(224,133,96,.14)` | 标签底 / 弱背景 |
| `--brand-glow` | `rgba(199,95,60,.16)` | `rgba(224,133,96,.22)` | 顶部 radial gradient |

---

## 5. 状态色（每色 + -soft）

| Token | 亮主题 | 暗主题 | 语义 |
|-------|--------|--------|------|
| `--green` | `#4f7558` | `#8fb17f` | 成功 / 通过风控 / 看多立场 |
| `--green-soft` | `rgba(79,117,88,.12)` | `rgba(143,177,127,.14)` | 弱背景 |
| `--amber` | `#b48142` | `#d6a65f` | 提示 / 降级 / 中性立场 |
| `--amber-soft` | `rgba(180,129,66,.12)` | `rgba(214,166,95,.14)` | 弱背景 |
| `--red` | `#a85046` | `#dc786e` | 错误 / 阻断 / 否决立场 |
| `--red-soft` | `rgba(168,80,70,.12)` | `rgba(220,120,110,.14)` | 弱背景 |
| `--blue` | `#5a7a8a` | `#88b4c8` | 信息 / 数据类 |
| `--blue-soft` | `rgba(90,122,138,.12)` | `rgba(136,180,200,.14)` | 弱背景 |
| `--violet` | `#7a5a7a` | `#b796bd` | 装饰 / 派别区分（暂未在圆桌用）|
| `--violet-soft` | `rgba(122,90,122,.12)` | `rgba(183,150,189,.14)` | 弱背景 |

**立场 chip 配色约定**（圆桌用）:

| 立场 | 颜色 | Token |
|------|------|-------|
| `bullish` / `up` / `proceed` | 绿 | `var(--green)` |
| `neutral` / `degraded` / `insufficient` | 琥珀 | `var(--amber)` |
| `bearish` / `down` / `veto` | 红 | `var(--red)` |
| `info` / `data` | 蓝 | `var(--blue)` |

---

## 6. 阴影

| Token | 亮主题 | 暗主题 | 用途 |
|-------|--------|--------|------|
| `--shadow-sm` | `0 1px 2px rgba(74,58,42,.05)` | `0 1px 2px rgba(0,0,0,.30)` | chip / 弱悬浮 |
| `--shadow` | `0 2px 8px -1px rgba(74,58,42,.08), 0 1px 2px rgba(74,58,42,.04)` | `0 6px 18px -6px rgba(0,0,0,.50)` | 卡片 / 按钮 |
| `--shadow-lg` | `0 12px 32px -8px rgba(74,58,42,.18)` | `0 20px 40px -10px rgba(0,0,0,.65)` | 抽屉 / 弹窗 / confirm |

---

## 7. 圆角

| Token | 值 | 用途 |
|-------|-----|------|
| `--radius-sm` | `6px` | chip / tag / input 内 small button |
| `--radius` | `10px` | 按钮 / 输入框 / 标准卡片 |
| `--radius-lg` | `14px` | 大卡片 / 数据 gate / 抽屉 |
| `--radius-xl` | `20px` | 弹窗 / onboarding card |

---

## 8. 字体

| Token | 值 | 用途 |
|-------|-----|------|
| `--font-sans` | `'Outfit', "PingFang SC", "Microsoft YaHei", system-ui, sans-serif` | 正文 / UI |
| `--font-serif` | `'DM Serif Display', 'Noto Serif SC', 'Songti SC', serif` | 标题 / h2 / 弹窗大标 |
| `--font-mono` | `'JetBrains Mono', ui-monospace, "Cascadia Code", Consolas, monospace` | 代码 / 数字 / 等宽 |

**约定**:
- 卡片标题用 `font-serif` 18-20px
- 数字指标用 `font-mono`
- 中文环境优先 `font-sans` 内的 PingFang SC / 微软雅黑

---

## 9. 派生（不直接用，仅参考）

| 派生 | 来源 | 出现位置 |
|------|------|----------|
| `color-mix(in srgb, var(--red) 35%, transparent)` | `red-soft` 加深 | 危险按钮边框 |
| `color-mix(in srgb, var(--red) 18%, var(--bg-2))` | `red-soft` + bg 混合 | 危险按钮 hover |
| `color-mix(in srgb, var(--brand) 55%, transparent)` | brand 透明 | focus outline |

> **规则**: 新增派生必须基于 token，不允许在选择器里直接出现 `rgba()` / `#hex`。
> 例外: `:focus-visible` 的 outline 可写死（不能用 token 计算 alpha）。

---

## 10. 主题切换

`html[data-theme="dark"]` 触发暗主题；`html:not([data-theme="dark"])` 为亮主题。
JS 切换 `html` 上的 `data-theme` 属性即可，CSS 自动生效（无需 JS 改任何 token 值）。
参考实现: `console.js` 中 `applyTheme()`，按钮 `themeToggleBtn` 含 `theme-icon-moon` + `theme-icon-sun` 双 span（CSS 控显隐）。

---

## 11. 验证清单

> 写新样式前 grep 一遍：

```bash
# 1. 新增 CSS 必须消费 token (亮暗双主题都不漏)
grep -nE '#[0-9a-fA-F]{3,8}\b' src/.../*.css  # 应只出现在 :root / [data-theme="dark"] 块

# 2. token 必须有亮 + 暗两套值
grep -c "^\s*--xxx" app.css  # 出现 1 次 = 亮, 出现 2 次 = 亮+暗

# 3. 字体只允许在 token 里出现
grep -nE "font-family\s*:" src/.../*.css | grep -v "var(--font"  # 应无
```

---

## 12. 版本

- v1.0 — 2026-08-04 — 配套 v3.1 UI（4 tab 极简 + B-1..B-13 修复）
- 维护者: UI/UX 工单 `docs/issues/2026-08-round2-revision/0010-ui-design-brief.md`
