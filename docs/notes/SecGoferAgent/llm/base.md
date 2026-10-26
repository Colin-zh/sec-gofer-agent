---
tags: [llm, design, core]
所属模块: src/sec/llm/base.py
---

# 模型统一接口设计

> 对应源码：`src/sec/llm/base.py`
> 参考 sec-main `_types/providers.py` 的 ModelProvider 协议，**仅作思路参考**。

## 职责

定义模型提供者的统一协议，屏蔽 OpenAI / Anthropic 差异。上层（[[loop]]、[[agent]]）只依赖协议，不依赖具体厂商。

## 核心抽象

### ModelProvider 协议

```python
class ModelProvider(Protocol):
    """模型提供者统一协议。"""

    async def complete(
        self,
        messages: Sequence[AnyMessage],
        tools: Sequence[ToolDefinition] = (),
        options: ModelRequestOptions | None = None,
    ) -> AssistantMessage: ...

    async def stream(
        self,
        messages: Sequence[AnyMessage],
        tools: Sequence[ToolDefinition] = (),
        options: ModelRequestOptions | None = None,
    ) -> AsyncIterator[StreamEvent]: ...

    async def aclose(self) -> None: ...
```

### 流式事件 StreamEvent

```python
@dataclass(frozen=True, slots=True)
class TextDelta:
    text: str

@dataclass(frozen=True, slots=True)
class Completed:
    message: AssistantMessage

type StreamEvent = TextDelta | Completed
```

### 请求选项 ModelRequestOptions

```python
@dataclass(frozen=True, slots=True)
class ModelRequestOptions:
    max_output_tokens: int | None = None
    stream_options: dict[str, Any] = field(default_factory=dict)
```

## 关键设计

### complete 复用 stream

`complete` 内部消费 `stream`，收集 `Completed` 事件返回最终消息——**单一实现**，保证完整与流式路径行为一致：

```python
async def complete(...) -> AssistantMessage:
    async for event in self.stream(...):
        if isinstance(event, Completed):
            return event.message
    raise ProviderProtocolError("stream ended without completion")
```

### 错误分类

| 错误 | 类型 | 含义 |
| --- | --- | --- |
| 连接错误 / 可重试状态（429/5xx） | `RetryableProviderError` | 可重试 |
| 协议格式错误（非文本、参数非 JSON） | `ProviderProtocolError` | 不可重试 |

两者定义在 [[errors]]。

## 与 message / usage 的关系

- 入参：`Sequence[AnyMessage]`（[[message]]）
- 出参：`AssistantMessage`（自带 [[usage]] 与 stop_reason）
- 工具：`Sequence[ToolDefinition]`（[[tool]]）

## 设计决策表

| 决策 | 理由 |
| --- | --- |
| Protocol（非 ABC） | 结构化子类型，与 TokenEstimator 一致，可插拔 |
| complete 复用 stream | 单一实现，避免两套逻辑漂移 |
| 返回 AssistantMessage | usage/stop_reason 随消息返回，无需额外包装 |
| StreamEvent 联合类型 | 文本增量 + 完成事件，覆盖流式全流程 |

## 相关

- [[通用Agent SDK架构]]
- [[项目目录结构]]
- [[message]]
- [[usage]]
- [[openai_provider]]
- [[anthropic_provider]]
- [[router]]
- [[errors]]
