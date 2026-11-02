"""Anthropic 适配器。

将 Anthropic Messages API 适配为统一 ModelProvider 协议：
system 提取、角色交替合并、消息/工具转换、usage/stop_reason 映射。
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from typing import Any

from anthropic import APIConnectionError, APIStatusError, AsyncAnthropic

from sec.exceptions.errors import ProviderProtocolError, RetryableProviderError
from sec.llm.base import (
    Completed,
    ModelRequestOptions,
    StreamEvent,
    TextDelta,
    complete_from_stream,
)
from sec.messages.content import (
    TextContent,
    ThinkingContent,
    ToolResultContent,
    ToolUseContent,
)
from sec.messages.message import (
    AnyMessage,
    AssistantMessage,
    EvidenceMessage,
    StopReason,
    SummaryMessage,
    SystemMessage,
    ToolResultMessage,
    UserMessage,
)
from sec.messages.usage import Usage
from sec.tools.tool import ToolSpec


class AnthropicProvider:
    """Anthropic Messages 适配器。"""

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        base_url: str | None = None,
        timeout: float = 60.0,
        max_output_tokens: int | None = None,
        max_retries: int = 3,
    ) -> None:
        self._model = model
        self._max_output_tokens = max_output_tokens
        self._client = AsyncAnthropic(
            api_key=api_key,
            base_url=base_url,
            timeout=timeout,
            max_retries=max_retries,
        )

    async def complete(
        self,
        messages: Sequence[AnyMessage],
        tools: Sequence[ToolSpec] = (),
        options: ModelRequestOptions | None = None,
    ) -> AssistantMessage:
        """完整响应：消费 stream 取最终消息。"""
        return await complete_from_stream(self, messages, tools, options)

    async def stream(
        self,
        messages: Sequence[AnyMessage],
        tools: Sequence[ToolSpec] = (),
        options: ModelRequestOptions | None = None,
    ) -> AsyncIterator[StreamEvent]:
        """流式响应：转发文本/思维链增量，结束时产出完整消息。"""
        system, wire_messages = _to_anthropic_messages(messages)
        opts = options or ModelRequestOptions()

        request: dict[str, Any] = {
            "model": self._model,
            "messages": wire_messages,
        }
        if system:
            request["system"] = system
        wire_tools = _to_anthropic_tools(tools)
        if wire_tools:
            request["tools"] = wire_tools
        max_tokens = opts.max_output_tokens or self._max_output_tokens
        if max_tokens is not None:
            request["max_tokens"] = max_tokens

        try:
            async with self._client.messages.stream(**request) as stream:
                async for text in stream.text_stream:
                    if text:
                        yield TextDelta(text)
                response = await stream.get_final_message()
        except APIConnectionError as exc:
            raise RetryableProviderError("Anthropic connection error") from exc
        except APIStatusError as exc:
            retryable = _retryable_status_error("Anthropic", exc.status_code, exc.response.headers)
            if retryable is not None:
                raise retryable from exc
            raise

        yield Completed(_from_anthropic_message(response))

    async def aclose(self) -> None:
        """关闭客户端，释放连接池。"""
        await self._client.close()


def _to_anthropic_messages(
    messages: Sequence[AnyMessage],
) -> tuple[str, list[dict[str, Any]]]:
    """内部消息 → Anthropic 格式（system 提取，角色交替合并）。"""
    system_parts: list[str] = []
    converted: list[dict[str, Any]] = []

    for message in messages:
        if isinstance(message, SystemMessage):
            system_parts.append(message.text)
            continue

        blocks: list[dict[str, Any]] = []
        if isinstance(message, (UserMessage, EvidenceMessage)):
            blocks.append({"type": "text", "text": message.text})
            role = "user"
        elif isinstance(message, AssistantMessage):
            for block in message.content:
                if isinstance(block, TextContent):
                    blocks.append({"type": "text", "text": block.text})
                elif isinstance(block, ThinkingContent):
                    blocks.append({"type": "thinking", "thinking": block.thinking})
                elif isinstance(block, ToolUseContent):
                    blocks.append(
                        {
                            "type": "tool_use",
                            "id": block.id,
                            "name": block.name,
                            "input": dict(block.arguments),
                        }
                    )
            role = "assistant"
        elif isinstance(message, ToolResultMessage):
            for block in message.content:
                if isinstance(block, ToolResultContent):
                    blocks.append(
                        {
                            "type": "tool_result",
                            "tool_use_id": block.tool_use_id,
                            "content": block.content,
                            "is_error": block.is_error,
                        }
                    )
            role = "user"
        elif isinstance(message, SummaryMessage):
            # 摘要消息 → user 角色（历史对话摘要，作为对话内容注入）
            blocks.append({"type": "text", "text": message.text})
            role = "user"
        else:
            raise ProviderProtocolError(f"unsupported message type: {type(message).__name__!r}")

        if blocks:
            _append(converted, role, blocks)

    return "\n".join(system_parts), converted


def _append(
    converted: list[dict[str, Any]],
    role: str,
    blocks: list[dict[str, Any]],
) -> None:
    """合并相邻同角色消息，满足 Anthropic 角色交替要求。"""
    if converted and converted[-1]["role"] == role:
        converted[-1]["content"].extend(blocks)
    else:
        converted.append({"role": role, "content": blocks})


def _to_anthropic_tools(tools: Sequence[ToolSpec]) -> list[dict[str, Any]]:
    """ToolSpec → Anthropic 工具格式（input_schema）。"""
    return [
        {
            "name": spec.name,
            "description": spec.description,
            "input_schema": spec.parameters,
        }
        for spec in tools
    ]


def _from_anthropic_message(response: Any) -> AssistantMessage:
    """Anthropic 最终消息 → 内部 AssistantMessage。"""
    if response.stop_reason is None:
        raise ProviderProtocolError("Anthropic stream ended without stop_reason")

    blocks = []
    for block in response.content:
        if block.type == "text":
            blocks.append(TextContent(text=block.text))
        elif block.type == "thinking":
            blocks.append(ThinkingContent(thinking=block.thinking))
        elif block.type == "tool_use":
            blocks.append(
                ToolUseContent(
                    id=block.id,
                    name=block.name,
                    arguments=dict(block.input),
                )
            )

    return AssistantMessage(
        content=tuple(blocks),
        usage=_from_anthropic_usage(response.usage),
        stop_reason=_anthropic_stop_reason(response.stop_reason),
    )


def _from_anthropic_usage(raw: Any) -> Usage | None:
    if raw is None:
        return None
    return Usage(
        input_tokens=getattr(raw, "input_tokens", 0) or 0,
        output_tokens=getattr(raw, "output_tokens", 0) or 0,
        cache_read_tokens=getattr(raw, "cache_read_input_tokens", 0) or 0,
        cache_write_tokens=getattr(raw, "cache_creation_input_tokens", 0) or 0,
    )


def _anthropic_stop_reason(value: str) -> StopReason:
    if value in ("end_turn", "stop_sequence"):
        return "stop"
    if value == "max_tokens":
        return "length"
    if value == "tool_use":
        return "tool_use"
    raise ProviderProtocolError(f"unsupported stop reason: {value!r}")


def _retryable_status_error(
    provider_name: str,
    status_code: int,
    headers: Any,
) -> RetryableProviderError | None:
    if status_code not in (408, 409, 429) and status_code < 500:
        return None
    if status_code >= 600:
        return None
    return RetryableProviderError(
        f"{provider_name} retryable HTTP status {status_code}",
        status_code=status_code,
    )
