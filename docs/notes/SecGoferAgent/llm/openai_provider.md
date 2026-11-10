---
tags: [llm, design, provider]
所属模块: src/sec/llm/openai_provider.py
---

# OpenAI 适配器设计

> 对应源码：`src/sec/llm/openai_provider.py`

## 职责（先看这个）

**openai_provider = 把 OpenAI API 适配成 [[base]] 的统一协议**。负责四件事：消息/工具转换、流式分片组装、thinking 入站保留、usage/stop_reason 映射。

```python
provider = OpenAIProvider(api_key=..., model="gpt-4o")
assistant = await provider.complete(messages, tools)   # 内部消息 → OpenAI 请求 → 内部消息
```

## 核心抽象（重点代码 + 说明）

### 1. 消息转换：内部消息 → OpenAI 格式

```python
def _to_openai_messages(messages):
    # SystemMessage → {"role": "system", "content": text}
    # UserMessage / EvidenceMessage → {"role": "user", "content": text}
    # AssistantMessage → {"role": "assistant", "content": ..., "tool_calls": [...]}
    #   ToolUseContent → tool_calls；ThinkingContent 出站跳过
    # ToolResultMessage → {"role": "tool", "tool_call_id": ..., "content": ...}
```

EvidenceMessage 是临时检索上下文，按 user 内容发送，不提升为 system 指令，也不将证据写入 Session。真实记忆验收曾发现此类型未转换导致命中后报 ProviderProtocolError；现已覆盖转换回归测试。

### 2. 流式分片组装 + thinking 入站保留

```python
async for chunk in response_stream:
    delta = chunk.choices[0].delta
    if delta.content:                    # 文本增量
        text_parts.append(delta.content); yield TextDelta(...)
    reasoning = getattr(delta, "reasoning_content", None)  # thinking 增量
    if reasoning:
        reasoning_parts.append(reasoning); yield ReasoningDelta(...)  # 保留，不丢弃
    # 工具调用分片累积到 buffer，流结束后 json.loads 组装
```

**关键**：`reasoning_content`（思维链）**入站保留**存 `ThinkingContent`，不丢弃——否则浪费 token 且 TTFT 感知变长。

### 3. usage / finish_reason 映射

| OpenAI | 内部 |
| --- | --- |
| `prompt_tokens` / `completion_tokens` | `Usage.input_tokens` / `output_tokens` |
| `finish_reason=stop` / `length` / `tool_calls` | `StopReason` = stop / length / tool_use |

### 4. 错误分类三档

| 场景 | 处理 |
| --- | --- |
| `APIConnectionError` | → `RetryableProviderError`（可重试） |
| `APIStatusError` 429/5xx | → `RetryableProviderError` |
| 格式错误（非文本/参数非 JSON） | → `ProviderProtocolError`（不可重试） |

重试由 **SDK 层 `max_retries=3`** 承接（对齐 pi），`RetryableProviderError` 是「重试耗尽后的最终错误」。

## 关键决策

### 决策 1：错误分类三档

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. 统一错误 | 所有错误一个 ProviderError | 简单 | 无法区分可重试 | 低 |
| B. 三档分类 | 连接可重试/状态按 HTTP/协议不可重试 | 重试决策有据 | 分类逻辑 | 高 |

**选择 B**。

### 决策 2：thinking 入站保留，出站跳过

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. 入站丢弃 thinking | 只取 text | 简单 | 浪费 token + TTFT 感知变长 | 低 |
| B. 入站保留 + 出站跳过 | reasoning 增量存 ThinkingContent | 推理不浪费 | 需处理 reasoning 字段 | 高 |

**选择 B**。入站保留（存 ThinkingContent + 流式转发 ReasoningDelta），出站重发历史时才跳过。

## 参考分析（开源框架）

| 框架 | provider 适配 | 借鉴点 |
| --- | --- | --- |
| **OpenAI SDK** | `chat.completions.create` 流式 | 流式分片结构 |
| **LangChain** | `ChatOpenAI` 适配层 | 统一接口适配 |

本设计做「内部消息 ↔ OpenAI 格式」的双向转换 + 流式分片组装，thinking 入站保留是相对 LangChain 的增强点。

## 对应实现

> `src/sec/llm/openai_provider.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 53 | `class OpenAIProvider` | OpenAI Chat Completions 适配器。 |

## 相关

- [[base]]（协议）
- [[message]]（消息类型）
- [[tool]]（ToolSpec → function 转换）
- [[usage]]（Usage 映射）
- [[errors]]（错误分类）
- [[模型总览]]
- [[模型总览]]
