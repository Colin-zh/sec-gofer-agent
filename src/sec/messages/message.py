"""消息类型定义。

定义按角色区分的独立消息数据类，并通过统一入口 Message 提供工厂方法，
屏蔽不同模型厂商消息格式的差异，作为内部流转的标准载体。

本模块职责边界：
- 角色由各数据类的 Literal 字段固定（无运行时枚举）
- 所有消息的 content 统一为内容块列表（tuple[Content, ...]）
- 工具调用/结果也作为内容块（ToolUseContent / ToolResultContent）
- 内容块见 messages/content.py；Usage 见 messages/usage.py
- 厂商格式转换（to_openai 等）不在此模块，归属 provider 层
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from .content import (
    Content,
    EvidenceContent,
    SummaryContent,
    TextContent,
    ThinkingContent,
    ToolResultContent,
    ToolUseContent,
    content_from_dict,
    content_to_dict,
)
from .usage import Usage

type StopReason = Literal[
    "stop",  # 正常结束
    "tool_use",  # 还需调用工具（loop 继续）
    "length",  # 达到长度上限被截断
    "error",  # 出错
    "aborted",  # 被中止
]


def _text_of(content: tuple[Content, ...]) -> str:
    """拼接所有文本内容（TextContent / ToolResultContent / SummaryContent / EvidenceContent）。"""
    parts: list[str] = []
    for b in content:
        if isinstance(b, TextContent):
            parts.append(b.text)
        elif isinstance(b, ToolResultContent):
            parts.append(b.content)
        elif isinstance(b, SummaryContent):
            parts.append(b.text)
        elif isinstance(b, EvidenceContent):
            parts.append(b.text)
    return "".join(parts)


def _reasoning_of(content: tuple[Content, ...]) -> str:
    """拼接所有 ThinkingContent 块。"""
    return "".join(b.thinking for b in content if isinstance(b, ThinkingContent))


def _tool_uses_of(content: tuple[Content, ...]) -> list[ToolUseContent]:
    """提取所有 ToolUseContent 块。"""
    return [b for b in content if isinstance(b, ToolUseContent)]


@dataclass(frozen=True, slots=True)
class SystemMessage:
    """系统指令消息。"""

    role: Literal["system"] = field(default="system", init=False)
    content: tuple[Content, ...] = ()
    timestamp: float = field(default_factory=time.time)
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def text(self) -> str:
        return _text_of(self.content)

    @property
    def reasoning(self) -> str:
        return ""

    @property
    def tool_uses(self) -> list[ToolUseContent]:
        return []

    def has_tool_use(self) -> bool:
        return False


@dataclass(frozen=True, slots=True)
class UserMessage:
    """用户输入消息。"""

    role: Literal["user"] = field(default="user", init=False)
    content: tuple[Content, ...] = ()
    timestamp: float = field(default_factory=time.time)
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def text(self) -> str:
        return _text_of(self.content)

    @property
    def reasoning(self) -> str:
        return ""

    @property
    def tool_uses(self) -> list[ToolUseContent]:
        return []

    def has_tool_use(self) -> bool:
        return False


@dataclass(frozen=True, slots=True)
class AssistantMessage:
    """助手响应消息，携带内容块、用量与结束原因。"""

    role: Literal["assistant"] = field(default="assistant", init=False)
    content: tuple[Content, ...] = ()  # 内容块（含 ToolUseContent）
    usage: Usage | None = None
    stop_reason: StopReason = "stop"
    timestamp: float = field(default_factory=time.time)
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def text(self) -> str:
        return _text_of(self.content)

    @property
    def reasoning(self) -> str:
        return _reasoning_of(self.content)

    @property
    def tool_uses(self) -> list[ToolUseContent]:
        return _tool_uses_of(self.content)

    def has_tool_use(self) -> bool:
        return bool(_tool_uses_of(self.content))


@dataclass(frozen=True, slots=True)
class ToolResultMessage:
    """工具执行结果消息。"""

    role: Literal["tool_result"] = field(default="tool_result", init=False)
    content: tuple[Content, ...] = ()  # 内容块（含 ToolResultContent）
    timestamp: float = field(default_factory=time.time)
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def text(self) -> str:
        return _text_of(self.content)

    @property
    def reasoning(self) -> str:
        return ""

    @property
    def tool_use_id(self) -> str | None:
        """首个 ToolResultContent 的 tool_use_id（供 loop 匹配工具调用）。"""
        for b in self.content:
            if isinstance(b, ToolResultContent):
                return b.tool_use_id
        return None

    @property
    def tool_uses(self) -> list[ToolUseContent]:
        return []

    def has_tool_use(self) -> bool:
        return False


@dataclass(frozen=True, slots=True)
class SummaryMessage:
    """历史对话摘要消息（context 压缩产物）。"""

    role: Literal["summary"] = field(default="summary", init=False)
    content: tuple[Content, ...] = ()  # 内容块（含 SummaryContent）
    timestamp: float = field(default_factory=time.time)
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def text(self) -> str:
        return _text_of(self.content)

    @property
    def reasoning(self) -> str:
        return ""

    @property
    def tool_uses(self) -> list[ToolUseContent]:
        return []

    def has_tool_use(self) -> bool:
        return False


@dataclass(frozen=True, slots=True)
class EvidenceMessage:
    """检索证据消息（检索注入的证据，临时上下文，不落盘）。"""

    role: Literal["evidence"] = field(default="evidence", init=False)
    content: tuple[Content, ...] = ()  # 内容块（含 EvidenceContent）
    timestamp: float = field(default_factory=time.time)
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def text(self) -> str:
        return _text_of(self.content)

    @property
    def reasoning(self) -> str:
        return ""

    @property
    def tool_uses(self) -> list[ToolUseContent]:
        return []

    def has_tool_use(self) -> bool:
        return False


type AnyMessage = (
    SystemMessage
    | UserMessage
    | AssistantMessage
    | ToolResultMessage
    | SummaryMessage
    | EvidenceMessage
)


class Message:
    """统一消息入口，工厂方法返回独立的角色类型。"""

    @classmethod
    def system(cls, content: str) -> SystemMessage:
        """构造 system 消息；str 包装为 TextContent。"""
        return SystemMessage(content=(TextContent(text=content),))

    @classmethod
    def user(cls, content: str) -> UserMessage:
        """构造 user 消息；str 包装为 TextContent。"""
        return UserMessage(content=(TextContent(text=content),))

    @classmethod
    def assistant(
        cls,
        text: str | None = None,  # 包装为 TextContent
        thinking: str | None = None,  # 包装为 ThinkingContent
        tool_uses: tuple[ToolUseContent, ...] = (),
        usage: Usage | None = None,
        stop_reason: StopReason = "stop",
    ) -> AssistantMessage:
        """构造 assistant 消息；text/thinking/tool_uses 组装为内容块。"""
        blocks: list[Content] = []
        if thinking is not None:
            blocks.append(ThinkingContent(thinking=thinking))
        if text is not None:
            blocks.append(TextContent(text=text))
        blocks.extend(tool_uses)
        return AssistantMessage(
            content=tuple(blocks),
            usage=usage,
            stop_reason=stop_reason,
        )

    @classmethod
    def tool(
        cls,
        tool_use_id: str,
        content: str,
        is_error: bool = False,
    ) -> ToolResultMessage:
        """构造 tool 结果消息；包装为 ToolResultContent。"""
        return ToolResultMessage(
            content=(
                ToolResultContent(
                    tool_use_id=tool_use_id,
                    content=content,
                    is_error=is_error,
                ),
            )
        )

    @classmethod
    def summary(cls, text: str) -> SummaryMessage:
        """构造摘要消息；str 包装为 SummaryContent。"""
        return SummaryMessage(content=(SummaryContent(text=text),))

    @classmethod
    def evidence(cls, text: str) -> EvidenceMessage:
        """构造检索证据消息；str 包装为 EvidenceContent。"""
        return EvidenceMessage(content=(EvidenceContent(text=text),))


# ---- 序列化 ----


def message_to_dict(message: AnyMessage) -> dict[str, Any]:
    """将消息序列化为可 JSON 编码的字典。"""
    data: dict[str, Any] = {
        "role": message.role,
        "content": [content_to_dict(b) for b in message.content],
        "timestamp": message.timestamp,
        "metadata": dict(message.metadata),
    }
    if isinstance(message, AssistantMessage):
        if message.usage is not None:
            data["usage"] = _usage_to_dict(message.usage)
        data["stop_reason"] = message.stop_reason
    return data


def message_from_dict(data: Mapping[str, Any]) -> AnyMessage:
    """按角色还原消息，并对每个字段做严格类型校验。"""
    role = _required_str(data, "role")
    content = _content_blocks_from(data)
    timestamp = _required_number(data, "timestamp")
    metadata = dict(_required_mapping(data, "metadata"))

    if role == "system":
        return SystemMessage(
            content=content,
            timestamp=timestamp,
            metadata=metadata,
        )
    if role == "user":
        return UserMessage(
            content=content,
            timestamp=timestamp,
            metadata=metadata,
        )
    if role == "assistant":
        return AssistantMessage(
            content=content,
            usage=_usage_from(data),
            stop_reason=_stop_reason(data.get("stop_reason")),
            timestamp=timestamp,
            metadata=metadata,
        )
    if role == "tool_result":
        return ToolResultMessage(
            content=content,
            timestamp=timestamp,
            metadata=metadata,
        )
    if role == "summary":
        return SummaryMessage(
            content=content,
            timestamp=timestamp,
            metadata=metadata,
        )
    if role == "evidence":
        return EvidenceMessage(
            content=content,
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
        "attempts": usage.attempts,
    }


def _usage_from(data: Mapping[str, Any]) -> Usage | None:
    value = data.get("usage")
    if value is None:
        return None
    usage = _mapping(value)
    return Usage(
        input_tokens=_optional_int(usage, "input_tokens"),
        output_tokens=_optional_int(usage, "output_tokens"),
        cache_read_tokens=_optional_int(usage, "cache_read_tokens"),
        cache_write_tokens=_optional_int(usage, "cache_write_tokens"),
        reasoning_tokens=_optional_int(usage, "reasoning_tokens"),
        cost_usd=_optional_number(usage, "cost_usd"),
        attempts=_optional_int(usage, "attempts"),
    )


def _content_blocks_from(data: Mapping[str, Any]) -> tuple[Content, ...]:
    value = data.get("content")
    if value is None:
        return ()
    if not isinstance(value, list):
        raise ValueError("content 必须为列表")
    return tuple(content_from_dict(_mapping(item)) for item in value)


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


def _optional_int(data: Mapping[str, Any], key: str, default: int | None = None) -> int | None:
    value = data.get(key)
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{key} 必须为整数或 null")
    return value
