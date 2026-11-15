"""模型统一接口。

定义 ModelProvider 协议、流式事件与请求选项，屏蔽厂商差异。
上层只依赖协议，不依赖具体厂商。
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from sec.messages.message import AnyMessage, AssistantMessage
from sec.tools.tool import ToolSpec


@dataclass(frozen=True, slots=True)
class TextDelta:
    """文本增量。"""

    text: str


@dataclass(frozen=True, slots=True)
class ReasoningDelta:
    """思维链增量。"""

    text: str


@dataclass(frozen=True, slots=True)
class Completed:
    """最终组装完成的助手消息。"""

    message: AssistantMessage


type StreamEvent = TextDelta | ReasoningDelta | Completed


@dataclass(frozen=True, slots=True)
class ModelRequestOptions:
    """模型请求选项。"""

    max_output_tokens: int | None = None
    stream_options: dict[str, Any] = field(default_factory=dict)


class ModelProvider(Protocol):
    """模型提供者统一协议。"""

    async def complete(
        self,
        messages: Sequence[AnyMessage],
        tools: Sequence[ToolSpec] = (),
        options: ModelRequestOptions | None = None,
        *,
        on_call: Any = None,
    ) -> AssistantMessage: ...

    def stream(
        self,
        messages: Sequence[AnyMessage],
        tools: Sequence[ToolSpec] = (),
        options: ModelRequestOptions | None = None,
        *,
        on_call: Any = None,
    ) -> AsyncIterator[StreamEvent]: ...

    async def aclose(self) -> None: ...


async def complete_from_stream(
    provider: ModelProvider,
    messages: Sequence[AnyMessage],
    tools: Sequence[ToolSpec] = (),
    options: ModelRequestOptions | None = None,
    *,
    on_call: Any = None,
) -> AssistantMessage:
    """通用 complete 实现：消费 stream 取最终消息。"""
    from sec.exceptions.errors import ProviderProtocolError

    result: AssistantMessage | None = None
    async for event in provider.stream(messages, tools, options, on_call=on_call):
        if isinstance(event, Completed):
            result = event.message
    if result is None:
        raise ProviderProtocolError("stream ended without completion")
    return result
