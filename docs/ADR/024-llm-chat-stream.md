# ADR-0024 · LLMClient.chat_stream 双通道流式

- 状态：Accepted（2026-08-08）
- 关联：ADR-0023（LangGraph 圆桌）、ADR-0025（SSE 断线续传）

## 背景

原有 `LLMClient.chat()` 是阻塞式完整返回；圆桌/分析链路在等待期间 SSE 静默。
推理模型（DeepSeek-R1 / MiniMax）返回 `reasoning_content`（或 content 内嵌
`<think>`），旧 `_parse_structured` 直接剥离丢弃，前端看不到思考过程。
对标 open-webui / lobe-chat：token 级流式 + 思考单独通道。

## 决策

1. `LLMClient` 新增 `chat_stream(messages, temperature=None, max_tokens=4096)`：
   普通 generator，yield `("text", chunk)` / `("thought", chunk)`，
   `StopIteration.value` 返回 `{"content", "thought", "usage", "model"}`。
2. **thought 拆分**：OpenAI 兼容 provider 读 `delta.reasoning_content`（部分 SDK 经
   `delta.model_extra` 暴露）；content 内嵌 `<think>`/`</think>`（或 `<thinking>`）
   标签由 `_ThinkTagSplitter` 状态机拆分（标签可跨 chunk 劈开，标签本身不输出）。
   Anthropic 遍历 `content_block_delta`（thinking_delta / text_delta）。
3. **不做** retry_with_backoff / provider failover / response-cache：流式中途重试会
   重复已发出的 token；缓存命中会跳过流式。熔断仍生效（open 时抛 `CircuitOpenError`）。
4. usage 从流式最后 chunk 收集（`stream_options={"include_usage": True}`，
   不支持该参数的 provider 自动降级去掉重试一次），调用 `_record_usage`。

## 影响

- `llm/client.py` 新增方法 + `_ThinkTagSplitter`；`chat()` 行为不变。
- 圆桌 worker 节点（ADR-0023）用它转发 speaking/token/thought/speak 事件。
- 前端 `agent_thought` 事件 → 🧠 深度思考折叠区（可折叠、与正文分离）。

## 测试

`tests/test_llm_stream.py`（14 例）：纯 text 流 / reasoning_content 通道 /
`<think>` 跨 chunk 状态机（含标签劈开）/ usage / 熔断 / Anthropic 降级 / 返回值累积。
