---
tags: [llm, design, provider]
所属模块: src/sec/llm/anthropic_provider.py
---

# Anthropic 适配器设计

> 对应源码：`src/sec/llm/anthropic_provider.py`
> 参考 sec-main `providers/anthropic.py`，**仅作思路参考**。

## 职责

将 Anthropic Messages API 适配为 [[base]] 统一协议。与 OpenAI 适配器的差异集中在**消息格式**（system 独立字段、交替角色、tool_result 用 user 角色）与 **usage/stop_reason 字段命名**。

## 核心流程

```
内部消息 → 提取 system + 转 anthropic 消息 → messages.stream()
→ text_stream 转发 TextDelta → get_final_message → 组装 AssistantMessage → Completed
```

## 消息转换

| 内部 | Anthropic |
| --- | --- |
| `SystemMessage` | 提取到独立 `system` 字段（多个 system 用换行拼接） |
| `UserMessage` | `{"role": "user", "content": [{"type": "text", ...}]}` |
| `AssistantMessage` | `{"role": "assistant", "content": [text 块 / thinking 块 / tool_use 块]}` |
| `ToolResultMessage` | `{"role": "user", "content": [{"type": "tool_result", "tool_use_id", "content", "is_error"}]}` |

**关键差异**：Anthropic 要求消息**角色交替**（不能连续同角色），需合并相邻同角色消息。

## 工具转换

`ToolDefinition` → `{"name", "description", "input_schema"}`（注意字段名是 `input_schema`，非 OpenAI 的 `parameters`）

## usage / stop_reason 映射

| Anthropic | 内部 |
| --- | --- |
| `stop_reason=end_turn` / `stop_sequence` | `StopReason = "stop"` |
| `stop_reason=max_tokens` | `"length"` |
| `stop_reason=tool_use` | `"tool_use"` |
| `input_tokens` / `output_tokens` | `Usage.input_tokens` / `output_tokens` |
| `cache_read_input_tokens` | `Usage.cache_read_tokens` |
| `cache_creation_input_tokens` | `Usage.cache_write_tokens` |

## 错误处理

| 场景 | 处理 |
| --- | --- |
| `APIConnectionError` | → `RetryableProviderError` |
| `APIStatusError` | → 按 HTTP 状态判断 |
| 无 stop_reason / 不支持的内容块 | → `ProviderProtocolError` |

## 相关

- [[base]]
- [[message]]
- [[tool]]
- [[usage]]
- [[errors]]
- [[通用Agent SDK架构]]
- [[项目目录结构]]
