---
name: Feature 提案
about: 提一个新功能 / Agent / API 端点
title: "[Feature] "
labels: ["feature", "needs-design"]
assignees: []
---

## 动机

<!--
为什么需要这个功能？解决谁的什么问题？
引用 [AGENTS.md](../../AGENTS.md) § 3 / § 5 的对应规约或缺口。
说明不做的后果（机会成本 / 风险）。
-->

## 方案

<!--
分点写：
1. 数据流 / 调用链 / 接口契约
2. 影响哪些文件（按 [AGENTS.md § 9 关键文件位置](../../AGENTS.md) 分类）
3. 需要写 ADR 吗？（涉及硬风控 / 状态 schema → 必须）
4. 验收标准（怎么算『做完了』）
-->

## 替代方案

<!--
列出至少 1 个备选方案 + 否决理由。
常见否决维度：与现有 Agent 职责重叠 / 引入新依赖 / 破坏 LangGraph 兼容性 / 推高 token 成本。
-->

## 影响评估

<!--
- 新增依赖: [ ] 是  [ ] 否（如是，写在 requirements.txt 哪一行）
- 影响硬风控: [ ] 是  [ ] 否（是 → 必写 ADR）
- 影响 LangGraph state schema: [ ] 是  [ ] 否（是 → 必走 § 7 规约）
- 影响 API 端点: [ ] 是  [ ] 否（是 → 走 [api_design_checklist.md](../../harness/contracts/api_design_checklist.md)）
- 是否需要新 Agent: [ ] 是  [ ] 否（是 → 走 [new_agent.md](../../harness/workflows/new_agent.md)）
- 测试策略: 单元 / 集成 / e2e / network / live
- 文档更新: README / CHANGELOG / docs/API.md / docs/LAUNCH.md / docs/ADR/
-->

## 工时估算

<!--
粗估：XS(<2h) / S(<0.5d) / M(1-2d) / L(3-5d) / XL(>1w)
仅供排期参考，不承诺交付日期。
-->
