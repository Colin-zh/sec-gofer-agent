"""OpenAI 适配器。

将 OpenAI Chat Completions API 适配为统一 ModelProvider 协议：
消息/工具转换、流式分片组装、thinking 入站保留、usage/stop_reason 映射、错误规范化。
"""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, replace
from typing import Any

from openai import APIConnectionError, APIStatusError, AsyncOpenAI

from sec.exceptions.errors import ProviderProtocolError, RetryableProviderError
from sec.llm.base import (
    Completed,
    ModelRequestOptions,
    ReasoningDelta,
    StreamEvent,
    TextDelta,
    complete_from_stream,
)
from sec.llm.calls import ModelCallHook, ModelCallRecord, current_call_kind
from sec.llm.retry import retry_call
from sec.messages.content import Content, TextContent, ThinkingContent, ToolUseContent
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


@dataclass
class _ToolCallBuffer:
    """累积 OpenAI 分片到完整工具调用。"""

    call_id: str = ""
    name: str = ""
    arguments: str = ""


class OpenAIProvider:
    """OpenAI Chat Completions 适配器。"""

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
        self._client_options: dict[str, Any] = dict(
            api_key=api_key,
            base_url=base_url,
            timeout=timeout,
            max_retries=0,  # 关闭 SDK 内置重试，由 sec.llm.retry 统一控制并计数
        )

    @property
    def _client(self) -> Any:
        """懒创建 `AsyncOpenAI`：绑定**当次**事件循环。

        `run_sync` 每次新建 loop，若 client 在 `__init__` 就建好，会绑定到
        第一个 loop——第二次调用时连接池跨 loop 复用 → `Event loop is closed`。
        """
        client = self.__dict__.get("_client_instance")
        if client is None:
            client = AsyncOpenAI(**self._client_options)
            self.__dict__["_client_instance"] = client
        return client

    async def complete(
        self,
        messages: Sequence[AnyMessage],
        tools: Sequence[ToolSpec] = (),
        options: ModelRequestOptions | None = None,
        *,
        on_call: Any = None,
    ) -> AssistantMessage:
        """完整响应：消费 stream 取最终消息。

        `on_call` **按调用覆盖**计量钩子：并发时不能改实例属性（会互相覆盖），
        而护栏这类「在 run 之外也要上报」的调用方需要绑自己的 bus。
        """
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
        wire_messages = _to_openai_messages(messages)
        wire_tools = _to_openai_tools(tools)
        opts = options or ModelRequestOptions()

        kwargs: dict[str, Any] = {
            "model": self._model,
            "messages": wire_messages,
            "stream": True,
            "stream_options": {"include_usage": True, **opts.stream_options},
        }
        if wire_tools:
            kwargs["tools"] = wire_tools
        max_tokens = opts.max_output_tokens or self._max_output_tokens
        if max_tokens is not None:
            kwargs["max_completion_tokens"] = max_tokens

        response_stream, attempts = await retry_call(
            lambda: self._client.chat.completions.create(**kwargs),
            classify=_classify_openai_error,
            max_retries=self._max_retries,
        )

        text_parts: list[str] = []
        reasoning_parts: list[str] = []
        tool_buffers: dict[int, _ToolCallBuffer] = {}
        finish_reason: str | None = None
        usage_raw: dict[str, Any] | None = None
        saw_choice = False

        try:
            async for chunk in response_stream:
                if chunk.usage is not None:
                    usage_raw = chunk.usage.model_dump(exclude_none=True)
                if not chunk.choices:
                    continue
                saw_choice = True
                choice = chunk.choices[0]
                delta = choice.delta

                if delta.content:
                    if not isinstance(delta.content, str):
                        raise ProviderProtocolError("non-text Chat Completions content")
                    text_parts.append(delta.content)
                    yield TextDelta(delta.content)

                reasoning = getattr(delta, "reasoning_content", None)
                if reasoning:
                    reasoning_parts.append(reasoning)
                    yield ReasoningDelta(reasoning)

                for partial in delta.tool_calls or ():
                    buffer = tool_buffers.setdefault(partial.index, _ToolCallBuffer())
                    if partial.id:
                        buffer.call_id = partial.id
                    if partial.function is not None:
                        if partial.function.name:
                            buffer.name += partial.function.name
                        if partial.function.arguments:
                            buffer.arguments += partial.function.arguments

                if choice.finish_reason is not None:
                    finish_reason = choice.finish_reason
        except APIConnectionError as exc:
            raise RetryableProviderError("OpenAI stream connection error") from exc
        except APIStatusError as exc:
            retryable = _retryable_status_error("OpenAI", exc.status_code, exc.response.headers)
            if retryable is not None:
                raise retryable from exc
            raise
        finally:
            await response_stream.close()

        if not saw_choice or finish_reason is None:
            raise ProviderProtocolError("stream ended without a completed choice")

        blocks: list[Content] = []
        if reasoning_parts:
            blocks.append(ThinkingContent(thinking="".join(reasoning_parts)))
        if text_parts:
            blocks.append(TextContent(text="".join(text_parts)))
        for index in sorted(tool_buffers):
            partial = tool_buffers[index]
            if not partial.call_id or not partial.name:
                raise ProviderProtocolError("tool call without id or name")
            try:
                arguments = json.loads(partial.arguments or "{}")
            except json.JSONDecodeError as exc:
                raise ProviderProtocolError("invalid JSON tool arguments") from exc
            if not isinstance(arguments, dict):
                raise ProviderProtocolError("tool arguments must decode to an object")
            blocks.append(
                ToolUseContent(
                    id=partial.call_id,
                    name=partial.name,
                    arguments=arguments,
                )
            )

        completed = AssistantMessage(
            content=tuple(blocks),
            usage=_with_attempts(_from_openai_usage(usage_raw), attempts),
            stop_reason=_openai_stop_reason(finish_reason),
        )
        await _report_call(
            on_call or self._on_call,
            self._model,
            completed.usage,
            started_at,
            messages=messages,
            reply=completed.text,
        )
        yield Completed(completed)

    async def aclose(self) -> None:
        """关闭客户端，释放连接池。"""
        client = self.__dict__.pop("_client_instance", None)
        if client is not None:
            await client.close()


def _to_openai_messages(messages: Sequence[AnyMessage]) -> list[dict[str, Any]]:
    """内部消息 → OpenAI 消息格式（出站跳过 ThinkingContent）。"""
    converted: list[dict[str, Any]] = []
    for message in messages:
        if isinstance(message, SystemMessage):
            converted.append({"role": "system", "content": message.text})
        elif isinstance(message, (UserMessage, EvidenceMessage)):
            converted.append({"role": "user", "content": message.text})
        elif isinstance(message, AssistantMessage):
            payload: dict[str, Any] = {
                "role": "assistant",
                "content": message.text or None,
            }
            if message.tool_uses:
                payload["tool_calls"] = [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {
                            "name": tc.name,
                            "arguments": json.dumps(tc.arguments, ensure_ascii=False),
                        },
                    }
                    for tc in message.tool_uses
                ]
            converted.append(payload)
        elif isinstance(message, ToolResultMessage):
            converted.append(
                {
                    "role": "tool",
                    "tool_call_id": message.tool_use_id or "",
                    "content": message.text,
                }
            )
        elif isinstance(message, SummaryMessage):
            # 摘要消息 → user 角色（历史对话摘要，作为对话内容注入）
            converted.append({"role": "user", "content": message.text})
        else:
            raise ProviderProtocolError(f"unsupported message type: {type(message).__name__!r}")
    return converted


def _to_openai_tools(tools: Sequence[ToolSpec]) -> list[dict[str, Any]]:
    """ToolSpec → OpenAI 工具格式。"""
    return [
        {
            "type": "function",
            "function": {
                "name": spec.name,
                "description": spec.description,
                "parameters": spec.parameters,
            },
        }
        for spec in tools
    ]


def _io_text(value: Any, limit: int | None = None) -> str:
    """messages / reply → 可读文本（`limit=None` 时**全量不截断**）。"""
    if value is None:
        return ""
    if isinstance(value, str):
        text = value
    else:
        # Message / content block：取 text 字段，拼成 "[role]\n正文"
        parts: list[str] = []
        for item in value if isinstance(value, (list, tuple)) else [value]:
            role = getattr(item, "role", "")
            content = getattr(item, "content", item)
            chunks: list[str] = []
            for block in content if isinstance(content, (list, tuple)) else [content]:
                text = getattr(block, "text", None)
                if text is None and isinstance(block, str):
                    text = block
                if text:
                    chunks.append(str(text))
                elif getattr(block, "type", "") == "tool_use":
                    chunks.append(f"<tool_use {getattr(block, 'name', '')}>")
            body = "\n".join(chunks)
            parts.append(f"[{role or '?'}]\n{body}" if role else body)
        text = "\n\n".join(parts)
    if limit is None or len(text) <= limit:
        return text
    return f"{text[:limit]}…（共 {len(text)} 字）"


async def _report_call(
    hook: ModelCallHook | None,
    model: str,
    usage: Usage | None,
    started_at: float,
    *,
    messages: Any = None,
    reply: Any = None,
) -> None:
    """上报一次调用（观测失败不影响主流程）。"""
    if hook is None or usage is None:
        return
    # **全量记录，不截断**：trace 页要看完整的消息（含 system prompt 和历史），
    # 截断会让「模型到底看到了什么」变成猜。DB 侧是 TEXT，没有长度硬限制。
    record_kwargs: dict[str, Any] = {}
    if messages is not None:
        record_kwargs["input"] = _io_text(messages)
    if reply:
        record_kwargs["output"] = _io_text(reply)
    try:
        await hook(
            ModelCallRecord(
                provider="openai",
                model=model,
                usage=usage,
                kind=current_call_kind(),
                latency_ms=(time.monotonic() - started_at) * 1000,
                **record_kwargs,
            )
        )
    except Exception:  # noqa: BLE001 — 观测异常不应影响调用
        get_logger(__name__).debug("model_call hook failed", exc_info=True)


def _classify_openai_error(exc: Exception) -> RetryableProviderError | None:
    """把 OpenAI SDK 异常映射为可重试错误（None = 不重试）。"""
    if isinstance(exc, APIConnectionError):
        return RetryableProviderError("OpenAI connection error")
    if isinstance(exc, APIStatusError):
        return _retryable_status_error("OpenAI", exc.status_code, exc.response.headers)
    return None


def _with_attempts(usage: Usage | None, attempts: int) -> Usage | None:
    """把实际请求次数写入 Usage（None 时构造一个仅含 attempts 的 Usage）。"""
    if usage is None:
        return Usage(attempts=attempts)
    return replace(usage, attempts=attempts)


def _from_openai_usage(raw: dict[str, Any] | None) -> Usage | None:
    """OpenAI usage → 内部 Usage。"""
    if raw is None:
        return None
    input_tokens = _int_or_none(raw.get("prompt_tokens"))
    output_tokens = _int_or_none(raw.get("completion_tokens"))
    details = raw.get("prompt_tokens_details")
    cache_read = None
    if isinstance(details, dict):
        cache_read = _int_or_none(details.get("cached_tokens"))
    return Usage(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cache_read_tokens=cache_read,
    )


def _openai_stop_reason(value: str) -> StopReason:
    """OpenAI finish_reason → 内部 StopReason。"""
    if value == "stop":
        return "stop"
    if value == "length":
        return "length"
    if value in ("tool_calls", "function_call"):
        return "tool_use"
    if value == "content_filter":
        return "error"
    raise ProviderProtocolError(f"unsupported finish reason: {value!r}")


def _retryable_status_error(
    provider_name: str,
    status_code: int,
    headers: Any,
) -> RetryableProviderError | None:
    """可重试 HTTP 状态（408/409/429/5xx）→ RetryableProviderError。"""
    if status_code not in (408, 409, 429) and status_code < 500:
        return None
    if status_code >= 600:
        return None
    return RetryableProviderError(
        f"{provider_name} retryable HTTP status {status_code}",
        retry_after_seconds=_retry_after_seconds(headers),
        status_code=status_code,
    )


def _retry_after_seconds(headers: Any) -> float | None:
    """解析 Retry-After 头。"""
    get = getattr(headers, "get", None)
    if get is None:
        return None
    raw = get("retry-after")
    if raw is None:
        return None
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        return None


def _int_or_none(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value)
