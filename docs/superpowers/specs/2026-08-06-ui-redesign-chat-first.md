# UI Redesign · Chat-First 单视图重构

> **日期**: 2026-08-06
> **状态**: 设计已批准，规格已定型，待写入 implementation plan
> **配套 mockups**: `mockup-0-cover.html` / `mockup-1-empty.html` / `mockup-2-roundtable.html` / `mockup-3-popover.html` / `mockup-4-drawer.html`

---

## 1. 一句话目标

把现有 5 tab（圆桌 / 账户 / 风控 / 数据 / 复盘）导航重构为**单一 chat-first 视图**：用户提问 → 圆桌 AI 响应 → 深度思考时间轴 → 裁定 → 最终回复。账户 / 风控 / 数据采集功能下沉到右侧抽屉菜单。

---

## 2. 用户体验目标（默认）

- **画幅**: 1280×800（默认）/ 1440×900 / 1600×900（封面）
- **顶部栏（52px）**: 左≡抽屉按钮 + 品牌名 + SSE 状态 + 数据状态 pill + 主题切换
- **主聊天区**: 用户消息（右侧气泡）+ 助手消息（左侧，含深度思考 + 最终回复）
- **底部输入区**: 多行 textarea + 附件按钮 + 语音按钮 + 发送按钮
- **抽屉（右侧 440px）**: 仅 2 个 tab — **LLM API Key** + **数据采集**
- **数据采集 Popover**: 右上角状态点 → click/hover 展开
- **风格**: 浅米色纸面 + 焦橙红品牌色 + 玻璃磨砂（glass-morphism）

---

## 3. 视觉语言（详细）

### 3.1 配色（来自 `app.css` token，零硬编码）

| 用途 | Token | 值 |
|------|-------|-----|
| 页面底色 | `--bg-0` | `#f5f1e8` 暖米白 |
| 卡片底色 | `--bg-2` | `#ffffff` |
| 品牌主色 | `--brand` | `#c75f3c` 焦橙红 |
| 品牌亮色 | `--brand-bright` | `#d97b5a` |
| 品牌暗色 | `--brand-dim` | `#9a4828` |
| 状态绿（看多） | `--green` | `#4f7558` |
| 状态琥珀（中性/降级） | `--amber` | `#b48142` |
| 状态红（看空/否决） | `--red` | `#a85046` |
| 状态蓝（信息） | `--blue` | `#5a7a8a` |
| 状态紫（事件） | `--violet` | `#7a5a7a` |
| 主文 | `--ink-0` | `#1f1812` |
| 次文 | `--ink-1` | `#3d3225` |
| 辅助 | `--ink-2` | `#6b5d4d` |
| 弱化 | `--ink-3` | `#9c8e7c` |

### 3.2 字体（来自 `tokens.md §8`）

- **正文 / UI**: `'Outfit', 'PingFang SC', 'Microsoft YaHei', system-ui, sans-serif`
- **标题 / 大字**: `'DM Serif Display', 'Noto Serif SC', 'Songti SC', serif`
- **数字 / 等宽**: `'JetBrains Mono', ui-monospace, 'Cascadia Code', Consolas, monospace`

### 3.3 关键交互细节

- **顶部栏**: `background: rgba(251,248,241,0.72); backdrop-filter: blur(20px) saturate(180%);`（玻璃磨砂）
- **数据状态 pill**: 圆点 + 日期（hover 弹 popover，click 锁定）
- **建议卡（empty state）**: 2×2 网格，每张带 role-colored icon-wrap + 双行标题
- **深度思考时间轴**: 5 角色节点（Market/Event/Analysis/Risk/Moderator）按 v3 顺序入场，每个有立场 chip（RECOMMEND/WATCH/neutral）+ 数据源 pills + 置信度条 + 置信度数字
- **VERDICT 高潮卡**: 独立大卡，含投票可视化（柱状图）+ 置信度仪表 + Moderator 推理 callout + pressure 来源 chips
- **最终回复**: 富 markdown 3-callout（关键观点品牌色/风险提示琥珀/行动建议绿色）+ 3 个 action 按钮
- **抽屉**: 玻璃背景 + 2 tab（LLM API Key / 数据采集），LLM Key 配 Provider 4 选 1（MiniMax/OpenAI/Anthropic/DeepSeek）
- **数据 popover**: 5 步进度（解析交易日 → Top 板块 → ETF 池 → 逐票采集 → 完成）+ 失败 pills + 流光进度条
- **入场动画**: 各元素 stagger 入场（chips 滑下 → 标题淡入 → orb 弹入 → 节点旋转弹出 → 副标题淡入 → feature 卡滑上 → 装饰旋转入场），终帧持续微动

---

## 4. 组件清单（mockup 已实现）

| 组件 | 文件 | 状态 |
|------|------|------|
| Topbar（顶栏 52px） | `base.html` | 待重构 |
| 聊天容器 | `base.html` + `console.js` | 待重构 |
| 用户消息气泡（右对齐） | `console.js` 动态生成 | 待重构 |
| 助手消息容器 | `console.js` 动态生成 | 待重构 |
| 深度思考 timeline | `console.js` 动态生成 | 待重构 |
| VERDICT 卡 | `console.js` 动态生成 | 待重构 |
| 最终回复 callouts | `console.js` 动态生成 | 待重构 |
| 输入框 composer | `base.html` | 待重构 |
| 数据 popover | `base.html` + `console.js` | 待重构 |
| 抽屉（含 Provider 选择器） | `base.html` + `console.js` | 待重构 |
| 状态 chip（5 角色配色） | `console.js` | 待新增 |
| SVG 图标集（17 处） | 已设计完成 | 待落地 |

---

## 5. 实施分阶段（高层概览，详见 plan）

1. **拆 `console.js`**（5671 → 6 模块：chat / timeline / popover / drawer / sse / utils）
2. **重写 `base.html`**（chat-first 单视图 + 新顶栏 + 抽屉 + popover）
3. **实现数据 popover**（状态点 → click/hover 展开，进度5 步 + 失败 pills）
4. **实现深度思考时间轴**（圆桌 SSE → 时间轴卡片，按 v3 设计）
5. **实现右侧抽屉**（仅 LLM Key + 数据采集 2 子菜单）
6. **删旧 5 tab 路由**（保留 `/api/v1/*` 不变，UI 层完全去掉 5 tab）
7. **前后端对齐审计**（扫 `console.js` 的所有 fetch/SSE vs `console.py` 的 Pydantic 模型）
8. **截图回归**（preview-1600.png 对比）

---

## 6. 前后端对齐（必须做）

**目标**：所有前端 fetch / SSE 监听与后端端点 shape 完全对齐。

**重点审计点**：
- SSE 事件类型（`conversation_started` / `agent_evidence` / `agent_tool_call` / `roundtable_done` / `error` / `confirmation_requested` 等）
- 字段命名一致性（snake_case 后端 ↔ camelCase 前端）
- `agent_evidence[*].data_status` 枚举值（`ready` / `degraded` / `insufficient`）
- `verdict.pressure` 字段（`upgrade` / `neutral` / `downgrade`）
- `confirmation_requested` 事件（ADR-0019 新加的）

**产出**：
- `docs/research/frontend-backend-contract-2026-08-06.md`：差异表 + 修复清单
- `tests/test_frontend_backend_contract.py`：以 snapshot 方式锁住每个端点的响应 shape

---

## 7. 不做什么（红线）

- ❌ 不动 `risk/hard_risk.py`（硬风控是安全核心）
- ❌ 不改 `roundtable/` 业务逻辑 / GraphFlow 拓扑
- ❌ 不改 LLM provider / 数据采集 vendor 链
- ❌ 不引入新前端框架（保持 vanilla JS + 渐进增强）
- ❌ 不改 API 路径（`/api/v1/*` 不变，仅契约对齐，不破坏接口）

---

## 8. 验收标准（QA Checklist）

- [ ] 5 张 mockup HTML 在浏览器中视觉一致（cover / empty / roundtable / popover / drawer）
- [ ] 17 处 emoji → SVG 全部替换完成（5 角色 + 1 脑 + 1 靶心 + 1 气泡 + 3 callout + 1 钥匙 + 1 齿轮 + 1 条形图 + 1 条形图 + 1 高级设置图标 + 其他）
- [ ] 顶栏 5 tab 路由物理删除（base.html 不再含 tab-link）
- [ ] 抽屉仅含 2 tab（LLM API Key + 数据采集）
- [ ] 数据 popover 在右上角状态点 click/hover 时展开
- [ ] 深度思考时间轴显示 Market/Event/Analysis/Risk/Moderator 5 角色 + Round 1/Round 2 分隔
- [ ] VERDICT 高潮卡独立于时间轴，含投票可视化 + 置信度 + Moderator 推理 + pressure
- [ ] 最终回复含 3 callout（关键观点/风险提示/行动建议）+ 3 action 按钮
- [ ] SSE 流式输出按 v3 时间轴正确渲染
- [ ] 入场动画 staggered 完成（< 6s 总时长）
- [ ] 终帧持续微动（orb 呼吸 + 节点纸片轻晃 + 半调慢转）
- [ ] 前后端契约审计文档产出 + 测试通过
- [ ] ruff 0 errors
- [ ] 默认单测全绿（`pytest -m "not live and not network"`）

---

## 9. 配套文件清单（已产出）

```
docs/superpowers/specs/2026-08-06-ui-redesign-mockups/
├── mockup-0-cover.html        ← 封面 HTML
├── mockup-0-cover.png         ← 封面静态截图
├── mockup-0-cover-animated.webm   ← 封面浏览器视频
├── mockup-0-cover-animated.gif    ← 封面循环 GIF
├── mockup-0-cover-storyboard.png  ← 封面 8 帧故事板
├── mockup-1-empty.html        ← 空状态 HTML
├── mockup-1-empty.png         ← 空状态截图
├── mockup-1-empty-full.png    ← 空状态完整版
├── mockup-2-roundtable.html   ← 圆桌进行中 HTML
├── mockup-2-roundtable.png    ← 圆桌截图
├── mockup-2-roundtable-full.png   ← 圆桌完整版
├── mockup-3-popover.html     ← 数据采集 popover HTML
├── mockup-3-popover.png      ← popover 截图
├── mockup-4-drawer.html      ← 控制台抽屉 HTML
├── mockup-4-drawer.png       ← 抽屉截图
├── mockup-4-drawer-full.png  ← 抽屉完整版
├── render.py                  ← 静态截图脚本
├── render_animated.py         ← 动效渲染脚本
└── render_full.py            ← 完整滚动版脚本
```

---

## 10. 版本

- v1.0 — 2026-08-06 — 设计定稿，规格定型，待拆实施计划
- 维护人：Mavis + author