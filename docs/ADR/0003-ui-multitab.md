# ADR-0003: Web 拆 5 tab + URL 路由

- **状态**：草案（待 Layer 2-F 实现确认）
- **日期**：2026-07-31
- **决策者**：Mavis + author

## 上下文

单页 `base.html` 承担所有功能（圆桌 / 账户 / 风控 / 数据 / 记忆 / 审计 / 日志 / 设置），加载慢、记忆成本高。具体问题：

- 8 个功能区全部塞在 1 个 HTML，单页 200+ KB
- 所有 tab 切换要重新拉数据，无法走浏览器缓存
- 没有 URL 路由，刷新页面就回到默认 tab，state 丢失
- 移动端响应式缺失，桌面单页体验也差
- 没有 Loading 骨架屏，LLM 圆桌跑 30s 时用户以为卡死

## 决策

我们将 Web console 拆 5 个 tab：**圆桌 / 账户 / 风控 / 数据 / 复盘**。

- 走 **History API** URL 路由（`/console/roundtable`、`/console/account`、`/console/risk`、`/console/data`、`/console/replay`），不引第三方路由库
- 右侧抽屉保留：审计 / 记忆 / 日志 / 设置（这 4 个是辅助面板，不占主 tab）
- 加 Loading 骨架屏、ErrorBoundary、移动响应、快捷键（`g r` 跳圆桌，`g a` 跳账户，etc.）
- 每个 tab 独立 URL + 独立 JS bundle，首屏只加载默认 tab 的 JS

### 替代方案

**方案 A：引 React Router / Vue Router**（否决）。问题：项目后端是 FastAPI + Jinja 模板，前端零依赖。引路由库会把构建链复杂度从 0 拉到 ~10（npm + bundler + hash 路由）。History API 5 行代码能搞定的事不值得。
**方案 B：保留单页 + 用 hash fragment 切 tab**（否决）。问题：hash 路由不利于 SEO / 外部链接，且刷新回到默认 tab。
**方案 C：拆 SPA（React / Vue 重写）**（否决）。问题：周期 2-3 周，不在 Phase 1 范围。

### 影响

- 正面：`base.html` 拆 5 个子模板，`console.js` 拆模块
- 正面：每个 tab 独立 URL（`/console/roundtable`、`/console/account`、`/console/risk`、`/console/data`、`/console/replay`）
- 正面：性能提升（首屏只加载 1 个 tab 的 JS，估计 200KB → 60KB）
- 正面：ErrorBoundary 让单个 tab 崩了不会拖死整个页面
- 负面：5 个 tab × ~3 个文件 = ~15 个新文件，维护面增大
- 中和：tab 间共享 util 抽到 `web/static/common.js`
- 同步更新：`docs/API.md`（无影响，端点不变）、CHANGELOG
- 测试策略：手动验证 5 个 tab URL 都能刷新进入 + 快捷键生效；e2e 烟测不覆盖 UI
- 监控指标：浏览器 DevTools 看首屏 JS 大小 + Time to Interactive
