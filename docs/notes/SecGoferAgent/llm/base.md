---
tags: [llm, design, core]
所属模块: src/sec/llm/base.py
---

# 模型统一接口设计

> 对应源码：`src/sec/llm/base.py`

## 职责（先看这个）

**base = 模型提供者的「统一插座」**。上层（loop）只依赖这个协议，不关心底层是 OpenAI 还是 Anthropic。

```python
assistant = await provider.complete(messages, tools)   # 完整响应
# 或
async for ev in provider.stream(messages, tools):       # 流式
    ...  # TextDelta / ReasoningDelta / Completed
```

## 核心抽象（重点代码 + 说明）

### 1. ModelProvider 协议

```python
class ModelProvider(Protocol):
    async def complete(self, messages, tools=(), options=None) -> AssistantMessage: ...
    def stream(self, messages, tools=(), options=None) -> AsyncIterator[StreamEvent]: ...
    async def aclose(self) -> None: ...
```

`stream` 是 async generator（`def` 而非 `async def`，返回 `AsyncIterator`），`complete` 是协程。

### 2. 流式事件 StreamEvent

```python
@dataclass(frozen=True, slots=True)
class TextDelta: text: str          # 文本增量
@dataclass(frozen=True, slots=True)
class ReasoningDelta: text: str     # 思维链增量
@dataclass(frozen=True, slots=True)
class Completed: message: AssistantMessage  # 最终完整消息

type StreamEvent = TextDelta | ReasoningDelta | Completed
```

### 3. complete 复用 stream（单一实现）

```python
async def complete_from_stream(provider, messages, tools, options) -> AssistantMessage:
    result = None
    async for event in provider.stream(messages, tools, options):
        if isinstance(event, Completed):
            result = event.message
    if result is None:
        raise ProviderProtocolError("stream ended without completion")
    return result
```

**关键设计**：`complete` 内部消费 `stream`，避免「完整/流式两套逻辑漂移」。

### 4. 请求选项 ModelRequestOptions

```python
@dataclass(frozen=True, slots=True)
class ModelRequestOptions:
    max_output_tokens: int | None = None
    stream_options: dict[str, Any] = field(default_factory=dict)
```

## 关键决策

### 决策 1：Protocol 而非 ABC

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. ABC 抽象基类 | 强制继承 | 运行时 isinstance 检查 | 耦合继承体系 | 低 |
| B. Protocol | 结构化子类型 | 可插拔 | 无运行时强制 | 高 |

**选择 B**。任何满足结构的类都可作 provider，无需继承。

### 决策 2：complete 复用 stream

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. 独立实现 | complete 和 stream 各写一套 | 各自优化 | 两套逻辑易漂移 | 低 |
| B. complete 消费 stream | 遍历 stream 取最终消息 | 单一实现 | complete 略绕 | 高 |

**选择 B**。

## 参考分析（开源框架）

| 框架 | LLM 抽象 | 借鉴点 |
| --- | --- | --- |
| **LangChain** | `BaseChatModel` 抽象基类 | 统一聊天接口 |
| **OpenAI SDK** | `chat.completions.create` | 流式 + 非流式 API 形态 |

本设计用 Protocol（而非 LangChain 的 ABC）做结构化子类型，用 complete 复用 stream 保证单一实现。

## 对应实现

> `src/sec/llm/base.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 18 | `class TextDelta` | 文本增量。 |
| 25 | `class ReasoningDelta` | 思维链增量。 |
| 32 | `class Completed` | 最终组装完成的助手消息。 |
| 42 | `class ModelRequestOptions` | 模型请求选项。 |
| 49 | `class ModelProvider` | 模型提供者统一协议。 |
| 69 | `async def complete_from_stream` | 通用 complete 实现：消费 stream 取最终消息。 |

## 相关

- [[message]]（messages / AssistantMessage）
- [[usage]]（Usage 随 AssistantMessage 返回）
- [[openai_provider]] / [[anthropic_provider]]（协议实现）
- [[router]]（多模型路由）
- [[模型总览]]
- [[模型总览]]
