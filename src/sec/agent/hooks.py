"""Hook 机制：统一事件系统。

事件对象自带 type（字符串，对齐 pi），Event 门面提供工厂方法与事件名常量，
EventBus 提供 on（订阅）与 dispatch（派发）。handler 签名 (event, ctx)。
"""

from __future__ import annotations

import inspect
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal, overload


@dataclass(frozen=True, slots=True)
class Block:
    """干预决策：拦截。可携带替代结果。"""

    reason: str = ""
    replacement: Any = None


@dataclass(frozen=True, slots=True)
class HookContext:
    """handler 运行时上下文（最小必要注入，后续可扩展 ui / executeTool 等）。"""

    session: Any = None
    progress: Any = None
    cancel: Any = None


# ---- notify 型事件（7 个）----


@dataclass(frozen=True, slots=True)
class AgentStartEvent:
    type: Literal["agent_start"] = field(default="agent_start", init=False)


@dataclass(frozen=True, slots=True)
class TurnStartEvent:
    type: Literal["turn_start"] = field(default="turn_start", init=False)
    turn: int


@dataclass(frozen=True, slots=True)
class ProviderStreamEvent:
    type: Literal["provider_stream_event"] = field(default="provider_stream_event", init=False)
    kind: str
    data: Any


@dataclass(frozen=True, slots=True)
class MessageStartEvent:
    type: Literal["message_start"] = field(default="message_start", init=False)
    role: str


@dataclass(frozen=True, slots=True)
class ToolExecutionStartEvent:
    type: Literal["tool_execution_start"] = field(default="tool_execution_start", init=False)
    tool_use_id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ToolExecutionEndEvent:
    type: Literal["tool_execution_end"] = field(default="tool_execution_end", init=False)
    tool_use_id: str
    is_error: bool


@dataclass(frozen=True, slots=True)
class AgentEndEvent:
    type: Literal["agent_end"] = field(default="agent_end", init=False)


# ---- actionable 型事件（9 个）----


@dataclass(frozen=True, slots=True)
class InputEvent:
    type: Literal["input"] = field(default="input", init=False)
    text: str


@dataclass(frozen=True, slots=True)
class BeforeAgentStartEvent:
    type: Literal["before_agent_start"] = field(default="before_agent_start", init=False)
    system_prompt: str
    tools: tuple[Any, ...]


@dataclass(frozen=True, slots=True)
class ContextEvent:
    type: Literal["context"] = field(default="context", init=False)
    messages: tuple[Any, ...]


@dataclass(frozen=True, slots=True)
class BeforeProviderRequestEvent:
    type: Literal["before_provider_request"] = field(default="before_provider_request", init=False)
    messages: tuple[Any, ...]
    tools: tuple[Any, ...]


@dataclass(frozen=True, slots=True)
class MessageEndEvent:
    type: Literal["message_end"] = field(default="message_end", init=False)
    message: Any


@dataclass(frozen=True, slots=True)
class ToolCallEvent:
    type: Literal["tool_call"] = field(default="tool_call", init=False)
    tool_use_id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ToolResultEvent:
    type: Literal["tool_result"] = field(default="tool_result", init=False)
    result: Any


@dataclass(frozen=True, slots=True)
class TurnEndEvent:
    type: Literal["turn_end"] = field(default="turn_end", init=False)
    stop_reason: str


@dataclass(frozen=True, slots=True)
class AgentBeforeSettleEvent:
    type: Literal["agent_before_settle"] = field(default="agent_before_settle", init=False)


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

    INPUT = "input"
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
    def tool_call(cls, tool_use_id: str, name: str, arguments: dict[str, Any]) -> ToolCallEvent:
        return ToolCallEvent(tool_use_id=tool_use_id, name=name, arguments=arguments)

    @classmethod
    def tool_result(cls, result: Any) -> ToolResultEvent:
        return ToolResultEvent(result=result)

    @classmethod
    def turn_end(cls, stop_reason: str) -> TurnEndEvent:
        return TurnEndEvent(stop_reason=stop_reason)

    @classmethod
    def agent_before_settle(cls) -> AgentBeforeSettleEvent:
        return AgentBeforeSettleEvent()


# ---- EventBus ----


class EventBus:
    """事件总线：on 订阅，dispatch 派发。"""

    def __init__(self, context: HookContext | None = None) -> None:
        self._handlers: dict[str, list[Any]] = {}
        self._context = context or HookContext()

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
