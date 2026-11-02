"""Hook 机制：统一事件系统。

事件对象自带 type（字符串，对齐 pi），Event 门面提供工厂方法与事件名常量，
EventBus 提供 on（订阅）与 dispatch（派发）。handler 签名 (event, ctx)。

为可观测性预留：每个事件对象带 timestamp（tracing 算耗时），
HookContext 带 trace_id（tracing 关联 span）。
"""

from __future__ import annotations

import inspect
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any, Literal, overload


@dataclass(frozen=True, slots=True)
class Block:
    """干预决策：拦截。可携带替代结果。

    refrain=True：禁止继续（停止整个 run，如注入/毒性）；
    refrain=False：拦截单条（如格式 reject，模型可重试）。
    """

    reason: str = ""
    replacement: Any = None
    refrain: bool = False


@dataclass(frozen=True, slots=True)
class HookContext:
    """handler 运行时上下文（最小必要注入，后续可扩展 ui / executeTool 等）。"""

    session: Any = None
    progress: Any = None
    cancel: Any = None
    store: Any = None  # 会话存储（审批挂起时 update_status / set_pending_approval）
    trace_id: str | None = None  # 一次 run 的唯一标识（tracing 关联 span）


# ---- notify 型事件（7 个）----


@dataclass(frozen=True, slots=True)
class AgentStartEvent:
    type: Literal["agent_start"] = field(default="agent_start", init=False)
    timestamp: float = field(default_factory=time.time)


@dataclass(frozen=True, slots=True)
class TurnStartEvent:
    """进入外层用户 turn；turn 为本次 run 内的序号。"""

    type: Literal["turn_start"] = field(default="turn_start", init=False)
    turn: int
    timestamp: float = field(default_factory=time.time)


@dataclass(frozen=True, slots=True)
class ProviderStreamEvent:
    type: Literal["provider_stream_event"] = field(default="provider_stream_event", init=False)
    kind: str
    data: Any
    timestamp: float = field(default_factory=time.time)


@dataclass(frozen=True, slots=True)
class MessageStartEvent:
    type: Literal["message_start"] = field(default="message_start", init=False)
    role: str
    timestamp: float = field(default_factory=time.time)


@dataclass(frozen=True, slots=True)
class ToolExecutionStartEvent:
    type: Literal["tool_execution_start"] = field(default="tool_execution_start", init=False)
    tool_use_id: str
    name: str
    arguments: dict[str, Any]
    timestamp: float = field(default_factory=time.time)


@dataclass(frozen=True, slots=True)
class ToolExecutionEndEvent:
    type: Literal["tool_execution_end"] = field(default="tool_execution_end", init=False)
    tool_use_id: str
    is_error: bool
    timestamp: float = field(default_factory=time.time)


@dataclass(frozen=True, slots=True)
class AgentEndEvent:
    type: Literal["agent_end"] = field(default="agent_end", init=False)
    timestamp: float = field(default_factory=time.time)


@dataclass(frozen=True, slots=True)
class AfterCompactEvent:
    type: Literal["session_after_compact"] = field(default="session_after_compact", init=False)
    tokens_before: int
    tokens_after: int
    summary: str
    timestamp: float = field(default_factory=time.time)


@dataclass(frozen=True, slots=True)
class CompactFailedEvent:
    type: Literal["session_compact_failed"] = field(default="session_compact_failed", init=False)
    reason: str
    error_message: str | None = None
    timestamp: float = field(default_factory=time.time)


@dataclass(frozen=True, slots=True)
class RetrieveStartedEvent:
    type: Literal["retrieve_started"] = field(default="retrieve_started", init=False)
    query_hash: str  # 检索词哈希（脱敏，不存明文）
    source: Literal["memory", "knowledge"] = "memory"  # 检索来源（记忆/知识）
    filters: tuple[str, ...] = ()  # 过滤条件（scope/type）
    corpus_version: str | None = None  # 语料版本号
    timestamp: float = field(default_factory=time.time)


@dataclass(frozen=True, slots=True)
class RetrieveCompletedEvent:
    type: Literal["retrieve_completed"] = field(default="retrieve_completed", init=False)
    status: str  # ok / empty / failed
    result_ids: tuple[str, ...]  # 命中的记录 ID（不存内容）
    scores: tuple[float, ...]  # 对应分数
    latency: float  # 检索耗时（秒）
    result_count: int  # 命中总数
    source: Literal["memory", "knowledge"] = "memory"  # 检索来源（记忆/知识）
    timestamp: float = field(default_factory=time.time)


# ---- actionable 型事件（10 个）----


@dataclass(frozen=True, slots=True)
class InputEvent:
    type: Literal["input"] = field(default="input", init=False)
    text: str
    timestamp: float = field(default_factory=time.time)


@dataclass(frozen=True, slots=True)
class BeforeAgentStartEvent:
    type: Literal["before_agent_start"] = field(default="before_agent_start", init=False)
    system_prompt: str
    tools: tuple[Any, ...]
    timestamp: float = field(default_factory=time.time)


@dataclass(frozen=True, slots=True)
class ContextEvent:
    type: Literal["context"] = field(default="context", init=False)
    messages: tuple[Any, ...]
    timestamp: float = field(default_factory=time.time)


@dataclass(frozen=True, slots=True)
class BeforeProviderRequestEvent:
    type: Literal["before_provider_request"] = field(default="before_provider_request", init=False)
    messages: tuple[Any, ...]
    tools: tuple[Any, ...]
    timestamp: float = field(default_factory=time.time)


@dataclass(frozen=True, slots=True)
class MessageEndEvent:
    type: Literal["message_end"] = field(default="message_end", init=False)
    message: Any
    timestamp: float = field(default_factory=time.time)


@dataclass(frozen=True, slots=True)
class ToolCallEvent:
    type: Literal["tool_call"] = field(default="tool_call", init=False)
    tool_use_id: str
    name: str
    arguments: dict[str, Any]
    annotations: Any = None  # 工具注解（read_only 等），供审批 policy
    timestamp: float = field(default_factory=time.time)


@dataclass(frozen=True, slots=True)
class ToolResultEvent:
    type: Literal["tool_result"] = field(default="tool_result", init=False)
    result: Any
    timestamp: float = field(default_factory=time.time)


@dataclass(frozen=True, slots=True)
class TurnEndEvent:
    """外层 turn 收尾；stop_reason 包含模型原因或 blocked/max_steps/no_response。"""

    type: Literal["turn_end"] = field(default="turn_end", init=False)
    stop_reason: str
    timestamp: float = field(default_factory=time.time)


@dataclass(frozen=True, slots=True)
class AgentBeforeSettleEvent:
    type: Literal["agent_before_settle"] = field(default="agent_before_settle", init=False)
    timestamp: float = field(default_factory=time.time)


@dataclass(frozen=True, slots=True)
class BeforeCompactEvent:
    type: Literal["session_before_compact"] = field(default="session_before_compact", init=False)
    messages: tuple[Any, ...]
    tokens_before: int
    reason: str
    timestamp: float = field(default_factory=time.time)


# ---- Event 门面（事件名常量 + 工厂方法）----


class Event:
    """事件门面：事件名常量（on 订阅用）+ 工厂方法（dispatch 构造用）。"""

    AGENT_START = "agent_start"
    TURN_START = "turn_start"
    PROVIDER_STREAM_EVENT = "provider_stream_event"
    MESSAGE_START = "message_start"
    TOOL_EXECUTION_START = "tool_execution_start"
    TOOL_EXECUTION_END = "tool_execution_end"
    AGENT_END = "agent_end"
    SESSION_AFTER_COMPACT = "session_after_compact"
    SESSION_COMPACT_FAILED = "session_compact_failed"
    RETRIEVE_STARTED = "retrieve_started"
    RETRIEVE_COMPLETED = "retrieve_completed"

    INPUT = "input"
    SESSION_BEFORE_COMPACT = "session_before_compact"
    BEFORE_AGENT_START = "before_agent_start"
    CONTEXT = "context"
    BEFORE_PROVIDER_REQUEST = "before_provider_request"
    MESSAGE_END = "message_end"
    TOOL_CALL = "tool_call"
    TOOL_RESULT = "tool_result"
    TURN_END = "turn_end"
    AGENT_BEFORE_SETTLE = "agent_before_settle"

    # notify 型工厂
    @classmethod
    def agent_start(cls) -> AgentStartEvent:
        return AgentStartEvent()

    @classmethod
    def turn_start(cls, turn: int) -> TurnStartEvent:
        return TurnStartEvent(turn=turn)

    @classmethod
    def provider_stream(cls, kind: str, data: Any) -> ProviderStreamEvent:
        return ProviderStreamEvent(kind=kind, data=data)

    @classmethod
    def message_start(cls, role: str) -> MessageStartEvent:
        return MessageStartEvent(role=role)

    @classmethod
    def tool_execution_start(
        cls, tool_use_id: str, name: str, arguments: dict[str, Any]
    ) -> ToolExecutionStartEvent:
        return ToolExecutionStartEvent(tool_use_id=tool_use_id, name=name, arguments=arguments)

    @classmethod
    def tool_execution_end(cls, tool_use_id: str, is_error: bool) -> ToolExecutionEndEvent:
        return ToolExecutionEndEvent(tool_use_id=tool_use_id, is_error=is_error)

    @classmethod
    def agent_end(cls) -> AgentEndEvent:
        return AgentEndEvent()

    @classmethod
    def after_compact(
        cls, tokens_before: int, tokens_after: int, summary: str
    ) -> AfterCompactEvent:
        return AfterCompactEvent(
            tokens_before=tokens_before, tokens_after=tokens_after, summary=summary
        )

    @classmethod
    def compact_failed(cls, reason: str, error_message: str | None = None) -> CompactFailedEvent:
        return CompactFailedEvent(reason=reason, error_message=error_message)

    @classmethod
    def retrieve_started(
        cls,
        query_hash: str,
        source: Literal["memory", "knowledge"] = "memory",
        filters: tuple[str, ...] = (),
        corpus_version: str | None = None,
    ) -> RetrieveStartedEvent:
        return RetrieveStartedEvent(
            source=source, query_hash=query_hash, filters=filters, corpus_version=corpus_version
        )

    @classmethod
    def retrieve_completed(
        cls,
        status: str,
        result_ids: tuple[str, ...],
        scores: tuple[float, ...],
        latency: float,
        result_count: int,
        source: Literal["memory", "knowledge"] = "memory",
    ) -> RetrieveCompletedEvent:
        return RetrieveCompletedEvent(
            source=source,
            status=status,
            result_ids=result_ids,
            scores=scores,
            latency=latency,
            result_count=result_count,
        )

    # actionable 型工厂
    @classmethod
    def input(cls, text: str) -> InputEvent:
        return InputEvent(text=text)

    @classmethod
    def before_agent_start(
        cls, system_prompt: str, tools: tuple[Any, ...]
    ) -> BeforeAgentStartEvent:
        return BeforeAgentStartEvent(system_prompt=system_prompt, tools=tools)

    @classmethod
    def context(cls, messages: tuple[Any, ...]) -> ContextEvent:
        return ContextEvent(messages=messages)

    @classmethod
    def before_provider_request(
        cls, messages: tuple[Any, ...], tools: tuple[Any, ...]
    ) -> BeforeProviderRequestEvent:
        return BeforeProviderRequestEvent(messages=messages, tools=tools)

    @classmethod
    def message_end(cls, message: Any) -> MessageEndEvent:
        return MessageEndEvent(message=message)

    @classmethod
    def tool_call(
        cls, tool_use_id: str, name: str, arguments: dict[str, Any], annotations: Any = None
    ) -> ToolCallEvent:
        return ToolCallEvent(
            tool_use_id=tool_use_id, name=name, arguments=arguments, annotations=annotations
        )

    @classmethod
    def tool_result(cls, result: Any) -> ToolResultEvent:
        return ToolResultEvent(result=result)

    @classmethod
    def turn_end(cls, stop_reason: str) -> TurnEndEvent:
        return TurnEndEvent(stop_reason=stop_reason)

    @classmethod
    def agent_before_settle(cls) -> AgentBeforeSettleEvent:
        return AgentBeforeSettleEvent()

    @classmethod
    def before_compact(
        cls, messages: tuple[Any, ...], tokens_before: int, reason: str
    ) -> BeforeCompactEvent:
        return BeforeCompactEvent(messages=messages, tokens_before=tokens_before, reason=reason)


# ---- EventBus ----


class EventBus:
    """事件总线：on 订阅，dispatch 派发。"""

    def __init__(self, context: HookContext | None = None) -> None:
        self._handlers: dict[str, list[Any]] = {}
        ctx = context or HookContext()
        if ctx.trace_id is None:
            ctx = replace(ctx, trace_id=uuid.uuid4().hex)
        self._context = ctx

    def set_context(self, context: HookContext) -> None:
        """运行期更新上下文（session/store 在 run 开始后才知道）。"""
        if context.trace_id is None and self._context.trace_id is not None:
            context = replace(context, trace_id=self._context.trace_id)
        self._context = context

    @overload
    def on(self, event_name: str, handler: Any) -> Callable[[], None]: ...

    @overload
    def on(self, event_name: str, handler: None = None) -> Callable[..., Any]: ...

    def on(self, event_name: str, handler: Any | None = None) -> Any:
        """注册 handler。支持 @bus.on(Event.TOOL_CALL) 装饰器与直接注册。"""
        if handler is not None:
            self._handlers.setdefault(event_name, []).append(handler)
            return lambda: self._handlers.get(event_name, []).remove(handler)

        def register(h: Any) -> Any:
            self._handlers.setdefault(event_name, []).append(h)
            return h

        return register

    async def dispatch(self, event: Any) -> Any:
        """派发事件对象，聚合 handler 决策。handler 签名 (event, ctx)。

        返回语义：
        - `Block`：某 handler 拦截（短路）
        - 非 None 值：最后一个替换值（末位获胜）
        - `None`：放行
        """
        event_name = event.type
        handlers = self._handlers.get(event_name, [])
        result: Any = None
        for handler in handlers:
            r = handler(event, self._context)
            if inspect.isawaitable(r):
                r = await r
            if isinstance(r, Block):
                return r
            if r is not None:
                result = r
        return result
