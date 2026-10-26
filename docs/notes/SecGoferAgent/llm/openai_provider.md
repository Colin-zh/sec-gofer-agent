---
tags: [llm, design, provider]
所属模块: src/sec/llm/openai_provider.py
---

# OpenAI 适配器设计

> 对应源码：`src/sec/llm/openai_provider.py`
> 参考 sec-main `providers/openai.py`，**仅作思路参考**。

## 职责

将 OpenAI Chat Completions API 适配为 [[base]] 统一协议：消息/工具转换、流式分片组装、usage/stop_reason 映射、错误规范化。

> 与 sec-main 的差异：本版仅 `AssistantMessage.content` 是块列表（`TextContent`/`ThinkingContent`/`ImageContent`）；system/user/tool 保持 str。块不含工具（工具用独立字段/消息），比 sec-main 简单。

## 核心流程

```
内部消息 → to_openai 格式 → chat.completions.create(stream=True)
→ 累积文本/工具分片/usage/finish_reason → 组装 AssistantMessage → Completed
```

## 消息转换

| 内部 | OpenAI |
| --- | --- |
| `SystemMessage` | `{"role": "system", "content": text}` |
| `UserMessage` | `{"role": "user", "content": text}` |
| `AssistantMessage` | `{"role": "assistant", "content": text 拼接\|None, "tool_calls": [...]}`（ToolUseContent → tool_calls；thinking 块 P1 不发送） |
| `ToolResultMessage` | `{"role": "tool", "tool_call_id": ..., "content": text}` |

## 工具转换

`ToolDefinition` → `{"type": "function", "function": {"name", "description", "parameters"}}`

## 流式分片组装

- **文本**：累积 `delta.content` → yield `TextDelta`
- **工具调用**：buffer 累积 `partial.id` / `partial.function.name` / `partial.function.arguments`，流结束后 `json.loads` 组装为 `ToolUseContent`
- **usage**：通过 `stream_options={"include_usage": True}` 获取
- **finish_reason**：记录最后一个 choice 的 finish_reason

## 映射

| OpenAI | 内部 |
| --- | --- |
| `finish_reason=stop` | `StopReason = "stop"` |
| `finish_reason=length` | `"length"` |
| `finish_reason=tool_calls` | `"tool_use"` |
| `finish_reason=content_filter` | `"error"` |
| `prompt_tokens` / `completion_tokens` | `Usage.input_tokens` / `output_tokens` |
| `prompt_tokens_details.cached_tokens` | `Usage.cache_read_tokens` |

## 错误处理

| 场景 | 处理 |
| --- | --- |
| `APIConnectionError` | → `RetryableProviderError` |
| `APIStatusError` | → 按 HTTP 状态判断（429/5xx 可重试，其余透传） |
| 非文本内容 / 工具参数非 JSON | → `ProviderProtocolError` |

## 相关

- [[base]]
- [[message]]
- [[tool]]
- [[usage]]
- [[errors]]
- [[通用Agent SDK架构]]
- [[项目目录结构]]
