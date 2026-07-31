# 钱盾·圆桌 · 上线前整改 · 思维导图

> 主报告：[launch-readiness-2026-07-31.md](./launch-readiness-2026-07-31.md)
> 状态：✅ 完整 · 最后更新 2026-07-31

## 全景 Mermaid 思维导图

```mermaid
mindmap
  root((钱盾·圆桌 · 上线前整改))
    现状体检
      资产清单
        CLI + 10 子命令 + REPL
        LangGraph 15 节点
        12 个 Agent
        圆桌 7 角色
        50+ 测试
        CI 完整
      已实现能力
        盘后观察池生成
        板块轮动扫描
        三层硬风控
        纸面账户 + 撮合
        回测 + 复盘
      已知短板
        北向数据依赖 push2
        ST 停牌名单不全
        新闻缓存薄
        单租户
        无可观测性
    距离上线 22 项
      P0 安全/观测/部署
        healthz readyz
        prometheus metrics
        request_id 中间件
        Dockerfile + runbook
        .env.example 完善
        API 版本号
        OpenAPI 文档
        LLM 重试熔断
      P0 Agent prompt
        6 段统一结构
        few-shot 示例
        圆桌通用规则
        失败模式 SOP
        prompt 版本化
      P1 工程规范
        AGENTS.md
        CHANGELOG
        pre-commit
        e2e 烟测
      P1 UI API 体验
        UI 拆多 tab
        API 命名统一
    Agent prompt 改造
      system 组长
        矛盾处理 SOP
        覆写规则
        降级到 WATCH 条件
      market 市场
        缺数据兜底
        工具失败 SOP
        SENTIMENT_POSITION_CAP 硬规则
      event 事件
        反伪链条硬约束
        已定价判断细节
        传导长度限制
      analysis 因子
        拥挤度判定
        降级触发器
      backtest 回测
        样本不足拒绝话术
        负超额降级
      memory 复盘
        校准阈值
        重蹈覆辙话术
      report 报告
        字段对齐 schema
        Markdown 长度上限
      approval 审批
        必填字段清单
        缺失拒绝
      圆桌 3 专家
        hot_money
        policy
        unlock
        risk 三视角
    Harness 6 件套
      AGENTS.md 必读规约
      LAUNCH.md 上线手册
      RUNBOOK.md 应急手册
      API.md 接口文档
      ADR 决策记录
      harness 脚手架
        contracts 模板
        workflows 流程
        checklists 检查表
    UI 优化
      拆 5 tab
        圆桌
        账户
        风控
        数据
        复盘
      加载骨架屏
      ErrorBoundary
      移动响应式
      快捷键
      对话对比
    API 优化
      api v1 路由
      资源命名规范化
      统一响应格式
      错误码体系
      healthz readyz
      metrics
      幂等键
      OpenAPI 文档
    落地 4 阶段
      Phase 1 第 1 周
        AGENTS.md
        healthz readyz
        Dockerfile
        CHANGELOG
        pre-commit
      Phase 2 第 2 周
        12 Agent spec 重写
        prompt v2 目录
        圆桌通用规则
        prompt 单元测试
      Phase 3 第 3 周
        API v1 路由
        统一响应格式
        UI 拆 tab
        ErrorBoundary
      Phase 4 第 4 周
        request_id
        metrics
        LLM 重试
        smoke 烟测
        ADR 模板
    不做
      上 Kubernetes
      改 DB
      多用户
      实盘对接
```

## 关键依赖关系

```mermaid
graph LR
  A[AGENTS.md] --> B[新 Agent 流程]
  A --> C[新 API 流程]
  A --> D[新 prompt 流程]
  E[健康检查] --> F[K8s 部署]
  E --> G[灰度发布]
  H[统一响应格式] --> I[前端错误处理]
  H --> J[SDK 生成]
  K[AgentSkillSpec v2] --> L[12 Agent 重写]
  L --> M[圆桌表现提升]
  N[metrics] --> O[SLO 告警]
  P[smoke 烟测] --> Q[每日健康]
```

## Agent 改造优先级

```mermaid
graph TD
  P0_1[system agent<br/>组长+裁判] --> P0_2[market agent<br/>市场温度]
  P0_2 --> P0_3[event agent<br/>事件反伪]
  P0_3 --> P0_4[analysis agent<br/>因子]
  P0_4 --> P0_5[backtest agent<br/>样本审查]
  P0_5 --> P1_1[memory agent<br/>复盘]
  P1_1 --> P1_2[报告 + 审批]
  P1_2 --> P1_3[圆桌 3 专家]
```

## 研究状态

- ✅ 已完成：项目扫描、Agent 评估、API 评估、UI 评估、Harness 设计、落地路线
- ⏳ 待深入：实际 prompt 改造（需用户确认是否开始 Phase 2）
- ❓ 信息缺失：用户对上线目标的定义（demo / 灰度 / 全量）

## 下一步建议

1. 确认上线定义（demo / 灰度 / 全量）
2. 选择 Phase 1-4 哪个先做
3. 派工：Mavis 可直接落 Phase 1 全部（纯文档 + 配置）
