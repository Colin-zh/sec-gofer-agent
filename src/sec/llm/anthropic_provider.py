"""Anthropic 适配器。

将 Anthropic Messages API 适配为统一 ModelProvider 协议：
system 提取、角色交替合并、消息/工具转换、usage/stop_reason 映射。
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Sequence
from dataclasses import replace
from typing import Any

from anthropic import APIConnectionError, APIStatusError, AsyncAnthropic

from sec.exceptions.errors import ProviderProtocolError, RetryableProviderError
from sec.llm._io import io_text as _io_text
from sec.llm.base import (
    Completed,
    ModelRequestOptions,
    StreamEvent,
    TextDelta,
    complete_from_stream,
)
from sec.llm.calls import ModelCallHook, ModelCallRecord, current_call_kind
from sec.llm.retry import retry_call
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
from sec.utils.logging import get_logger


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
        on_call: ModelCallHook | None = None,
    ) -> None:
        self._model = model
        self._max_output_tokens = max_output_tokens
        self._max_retries = max_retries
        self._on_call = on_call
        self._client = AsyncAnthropic(
            api_key=api_key,
            base_url=base_url,
            timeout=timeout,
            max_retries=0,  # 关闭 SDK 内置重试，由 sec.llm.retry 统一控制并计数
        )

    async def complete(
        self,
        messages: Sequence[AnyMessage],
        tools: Sequence[ToolSpec] = (),
        options: ModelRequestOptions | None = None,
        *,
        on_call: Any = None,
    ) -> AssistantMessage:
        """完整响应：消费 stream 取最终消息（`on_call` 按调用覆盖计量钩子）。"""
        return await complete_from_stream(self, messages, tools, options, on_call=on_call)

    async def stream(
        self,
        messages: Sequence[AnyMessage],
        tools: Sequence[ToolSpec] = (),
        options: ModelRequestOptions | None = None,
        *,
        on_call: Any = None,
    ) -> AsyncIterator[StreamEvent]:
        """流式响应：转发文本/思维链增量，结束时产出完整消息。"""
        started_at = time.monotonic()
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

        async def _open() -> tuple[Any, Any]:
            manager = self._client.messages.stream(**request)
            stream = await manager.__aenter__()
            return manager, stream

        manager: Any = None
        try:
            (manager, stream), attempts = await retry_call(
                _open,
                classify=_classify_anthropic_error,
                max_retries=self._max_retries,
            )
            async for text in stream.text_stream:
                if text:
                    yield TextDelta(text)
            response = await stream.get_final_message()
        finally:
            if manager is not None:
                await manager.__aexit__(None, None, None)

        message = replace(
            _from_anthropic_message(response),
            usage=_with_attempts(_from_anthropic_message(response).usage, attempts),
        )
        await _report_call(
            on_call or self._on_call,
            self._model,
            message.usage,
            started_at,
            messages=messages,
            reply=message.text,
            reasoning=message.reasoning,
        )
        yield Completed(message)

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


async def _report_call(
    hook: ModelCallHook | None,
    model: str,
    usage: Usage | None,
    started_at: float,
    *,
    messages: Any = None,
    reply: Any = None,
    reasoning: str = "",
) -> None:
    """上报一次调用（观测失败不影响主流程）。"""
    if hook is None or usage is None:
        return
    # 与 openai provider 一致：全量记录 messages / 回复 / 思维链（脱敏由 hook 侧再做）
    record_kwargs: dict[str, Any] = {}
    if messages is not None:
        record_kwargs["input"] = _io_text(messages)
    if reply:
        record_kwargs["output"] = _io_text(reply)
    if reasoning:
        record_kwargs["reasoning"] = _io_text(reasoning)
    try:
        await hook(
            ModelCallRecord(
                provider="anthropic",
                model=model,
                usage=usage,
                kind=current_call_kind(),
                latency_ms=(time.monotonic() - started_at) * 1000,
                **record_kwargs,
            )
        )
    except Exception:  # noqa: BLE001 — 观测异常不应影响调用
        get_logger(__name__).debug("model_call hook failed", exc_info=True)


def _classify_anthropic_error(exc: Exception) -> RetryableProviderError | None:
    """把 Anthropic SDK 异常映射为可重试错误（None = 不重试）。"""
    if isinstance(exc, APIConnectionError):
        return RetryableProviderError("Anthropic connection error")
    if isinstance(exc, APIStatusError):
        return _retryable_status_error("Anthropic", exc.status_code, exc.response.headers)
    return None


def _with_attempts(usage: Usage | None, attempts: int) -> Usage | None:
    """把实际请求次数写入 Usage（None 时构造一个仅含 attempts 的 Usage）。"""
    if usage is None:
        return Usage(attempts=attempts)
    return replace(usage, attempts=attempts)


def _from_anthropic_usage(raw: Any) -> Usage | None:
    if raw is None:
        return None
    return Usage(
        input_tokens=getattr(raw, "input_tokens", None),
        output_tokens=getattr(raw, "output_tokens", None),
        cache_read_tokens=getattr(raw, "cache_read_input_tokens", None),
        cache_write_tokens=getattr(raw, "cache_creation_input_tokens", None),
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
