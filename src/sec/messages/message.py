"""消息类型定义。

定义按角色区分的独立消息数据类，并通过统一入口 Message 提供工厂方法，
屏蔽不同模型厂商消息格式的差异，作为内部流转的标准载体。

本模块职责边界：
- 角色由各数据类的 Literal 字段固定（无运行时枚举）
- 仅含消息数据类、ToolCall 与协议序列化
- Usage 见 messages/usage.py
- 厂商格式转换（to_openai 等）不在此模块，归属 provider 层
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from .usage import Usage

type StopReason = Literal[
    "stop",  # 正常结束
    "tool_use",  # 还需调用工具（loop 继续）
    "length",  # 达到长度上限被截断
    "error",  # 出错
    "aborted",  # 被中止
]


@dataclass(frozen=True, slots=True)
class ToolCall:
    """一次工具调用请求（由 assistant 发起）。

    Attributes:
        id: 本次调用的唯一标识，用于关联后续 tool 结果。
        name: 工具名称。
        arguments: 已解析的调用参数（内部统一使用 dict，而非 JSON 字符串）。
    """

    id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class SystemMessage:
    """系统指令消息。"""

    role: Literal["system"] = field(default="system", init=False)
    content: str
    timestamp: float = field(default_factory=time.time)
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def text(self) -> str:
        return self.content

    @property
    def reasoning(self) -> str:
        return ""

    @property
    def tool_uses(self) -> list[ToolCall]:
        return []

    def has_tool_use(self) -> bool:
        return False


@dataclass(frozen=True, slots=True)
class UserMessage:
    """用户输入消息。"""

    role: Literal["user"] = field(default="user", init=False)
    content: str
    timestamp: float = field(default_factory=time.time)
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def text(self) -> str:
        return self.content

    @property
    def reasoning(self) -> str:
        return ""

    @property
    def tool_uses(self) -> list[ToolCall]:
        return []

    def has_tool_use(self) -> bool:
        return False


@dataclass(frozen=True, slots=True)
class AssistantMessage:
    """助手响应消息，携带工具调用、用量与结束原因。"""

    role: Literal["assistant"] = field(default="assistant", init=False)
    content: str | None = None
    tool_calls: tuple[ToolCall, ...] = ()
    usage: Usage | None = None
    stop_reason: StopReason = "stop"
    timestamp: float = field(default_factory=time.time)
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def text(self) -> str:
        return self.content or ""

    @property
    def reasoning(self) -> str:
        return ""

    @property
    def tool_uses(self) -> list[ToolCall]:
        return list(self.tool_calls)

    def has_tool_use(self) -> bool:
        return bool(self.tool_calls)


@dataclass(frozen=True, slots=True)
class ToolResultMessage:
    """工具执行结果消息。"""

    role: Literal["tool_result"] = field(default="tool_result", init=False)
    tool_call_id: str
    tool_name: str
    content: str
    is_error: bool = False
    timestamp: float = field(default_factory=time.time)
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def text(self) -> str:
        return self.content

    @property
    def reasoning(self) -> str:
        return ""

    @property
    def tool_uses(self) -> list[ToolCall]:
        return []

    def has_tool_use(self) -> bool:
        return False


type AnyMessage = SystemMessage | UserMessage | AssistantMessage | ToolResultMessage


class Message:
    """统一消息入口，工厂方法返回独立的角色类型。"""

    @classmethod
    def system(cls, content: str) -> SystemMessage:
        """构造 system 消息。"""
        return SystemMessage(content=content)

    @classmethod
    def user(cls, content: str) -> UserMessage:
        """构造 user 消息。"""
        return UserMessage(content=content)

    @classmethod
    def assistant(
        cls,
        content: str | None = None,
        tool_calls: tuple[ToolCall, ...] = (),
        usage: Usage | None = None,
        stop_reason: StopReason = "stop",
    ) -> AssistantMessage:
        """构造 assistant 消息，可携带并行工具调用、用量与结束原因。"""
        return AssistantMessage(
            content=content,
            tool_calls=tool_calls,
            usage=usage,
            stop_reason=stop_reason,
        )

    @classmethod
    def tool(
        cls,
        tool_call_id: str,
        tool_name: str,
        content: str,
        is_error: bool = False,
    ) -> ToolResultMessage:
        """构造 tool 结果消息，回指一次 ToolCall。"""
        return ToolResultMessage(
            tool_call_id=tool_call_id,
            tool_name=tool_name,
            content=content,
            is_error=is_error,
        )


# ---- 序列化 ----


def message_to_dict(message: AnyMessage) -> dict[str, Any]:
    """将消息序列化为可 JSON 编码的字典。"""
    data: dict[str, Any] = {
        "role": message.role,
        "content": message.content,
        "timestamp": message.timestamp,
        "metadata": dict(message.metadata),
    }
    if isinstance(message, AssistantMessage):
        if message.tool_calls:
            data["tool_calls"] = [
                {
                    "id": tc.id,
                    "name": tc.name,
                    "arguments": dict(tc.arguments),
                }
                for tc in message.tool_calls
            ]
        if message.usage is not None:
            data["usage"] = _usage_to_dict(message.usage)
        data["stop_reason"] = message.stop_reason
    elif isinstance(message, ToolResultMessage):
        data["tool_call_id"] = message.tool_call_id
        data["tool_name"] = message.tool_name
        data["is_error"] = message.is_error
    return data


def message_from_dict(data: Mapping[str, Any]) -> AnyMessage:
    """按角色还原消息，并对每个字段做严格类型校验。"""
    role = _required_str(data, "role")
    timestamp = _required_number(data, "timestamp")
    metadata = dict(_required_mapping(data, "metadata"))

    if role == "system":
        return SystemMessage(
            content=_required_str(data, "content"),
            timestamp=timestamp,
            metadata=metadata,
        )
    if role == "user":
        return UserMessage(
            content=_required_str(data, "content"),
            timestamp=timestamp,
            metadata=metadata,
        )
    if role == "assistant":
        return AssistantMessage(
            content=_optional_str(data, "content"),
            tool_calls=tuple(_tool_calls_from(data)),
            usage=_usage_from(data),
            stop_reason=_stop_reason(data.get("stop_reason")),
            timestamp=timestamp,
            metadata=metadata,
        )
    if role == "tool_result":
        return ToolResultMessage(
            tool_call_id=_required_str(data, "tool_call_id"),
            tool_name=_required_str(data, "tool_name"),
            content=_required_str(data, "content"),
            is_error=_required_bool(data, "is_error"),
            timestamp=timestamp,
            metadata=metadata,
        )
    raise ValueError(f"unsupported message role: {role!r}")


# ---- 序列化辅助 ----


def _usage_to_dict(usage: Usage) -> dict[str, Any]:
    return {
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
        "cache_read_tokens": usage.cache_read_tokens,
        "cache_write_tokens": usage.cache_write_tokens,
        "reasoning_tokens": usage.reasoning_tokens,
        "cost_usd": usage.cost_usd,
    }


def _usage_from(data: Mapping[str, Any]) -> Usage | None:
    value = data.get("usage")
    if value is None:
        return None
    usage = _mapping(value)
    return Usage(
        input_tokens=_required_int(usage, "input_tokens"),
        output_tokens=_required_int(usage, "output_tokens"),
        cache_read_tokens=_optional_int(usage, "cache_read_tokens", 0),
        cache_write_tokens=_optional_int(usage, "cache_write_tokens", 0),
        reasoning_tokens=_optional_int(usage, "reasoning_tokens", 0),
        cost_usd=_optional_number(usage, "cost_usd"),
    )


def _tool_calls_from(data: Mapping[str, Any]) -> list[ToolCall]:
    value = data.get("tool_calls")
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError("tool_calls 必须为列表")
    result: list[ToolCall] = []
    for item in value:
        tc = _mapping(item)
        result.append(
            ToolCall(
                id=_required_str(tc, "id"),
                name=_required_str(tc, "name"),
                arguments=dict(_required_mapping(tc, "arguments")),
            )
        )
    return result


def _stop_reason(value: Any) -> StopReason:
    if value is None:
        return "stop"
    if value not in ("stop", "tool_use", "length", "error", "aborted"):
        raise ValueError(f"unsupported stop reason: {value!r}")
    return value


# ---- 严格类型校验辅助 ----


def _mapping(value: Any) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError("期望一个对象")
    return value


def _required_mapping(data: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    return _mapping(data.get(key))


def _required_str(data: Mapping[str, Any], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str):
        raise ValueError(f"{key} 必须为字符串")
    return value


def _optional_str(data: Mapping[str, Any], key: str) -> str | None:
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{key} 必须为字符串或 null")
    return value


def _required_bool(data: Mapping[str, Any], key: str) -> bool:
    value = data.get(key)
    if not isinstance(value, bool):
        raise ValueError(f"{key} 必须为布尔值")
    return value


def _required_number(data: Mapping[str, Any], key: str) -> float:
    value = data.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{key} 必须为数值")
    return float(value)


def _optional_number(data: Mapping[str, Any], key: str) -> float | None:
    value = data.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{key} 必须为数值或 null")
    return float(value)


def _required_int(data: Mapping[str, Any], key: str) -> int:
    value = data.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{key} 必须为整数")
    return value


def _optional_int(data: Mapping[str, Any], key: str, default: int) -> int:
    value = data.get(key)
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{key} 必须为整数或 null")
    return value
