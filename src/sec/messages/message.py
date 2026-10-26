"""消息类型定义。

定义 system / user / assistant / tool 等统一消息结构，
屏蔽不同模型厂商消息格式的差异，作为内部流转的标准载体。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class Role(StrEnum):
    """消息角色。"""

    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"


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
class Message:
    """统一消息类型，是 SDK 内部各模块交换数据的标准载体。

    Attributes:
        role: 消息角色。
        content: 文本内容；assistant 发起纯工具调用时可为 None。
        tool_calls: assistant 发起的工具调用（可多个并行）。
        tool_call_id: tool 角色回指 ToolCall.id。
        name: tool 角色的工具名称。
    """

    role: Role
    content: str | None = None
    tool_calls: tuple[ToolCall, ...] = ()
    tool_call_id: str | None = None
    name: str | None = None

    # ---- 工厂方法 ----

    @classmethod
    def system(cls, content: str) -> Message:
        """构造 system 消息。"""
        return cls(role=Role.SYSTEM, content=content)

    @classmethod
    def user(cls, content: str) -> Message:
        """构造 user 消息。"""
        return cls(role=Role.USER, content=content)

    @classmethod
    def assistant(
        cls,
        content: str | None = None,
        tool_calls: tuple[ToolCall, ...] = (),
    ) -> Message:
        """构造 assistant 消息，可携带并行工具调用。"""
        return cls(role=Role.ASSISTANT, content=content, tool_calls=tool_calls)

    @classmethod
    def tool(cls, tool_call_id: str, name: str, content: str) -> Message:
        """构造 tool 结果消息，回指一次 ToolCall。"""
        return cls(
            role=Role.TOOL,
            content=content,
            tool_call_id=tool_call_id,
            name=name,
        )

    # ---- 校验 ----

    def __post_init__(self) -> None:
        """构造后自动校验，非法时抛出 ValueError。"""
        self.validate()

    def validate(self) -> None:
        """校验单条消息自身合法性，非法时抛出 ValueError。"""
        if self.role == Role.TOOL:
            if self.tool_call_id is None or self.name is None:
                raise ValueError("tool 消息必须同时包含 tool_call_id 和 name")
        elif self.tool_call_id is not None:
            raise ValueError("非 tool 消息的 tool_call_id 必须为 None")

        if self.role != Role.ASSISTANT and self.tool_calls:
            raise ValueError("只有 assistant 消息可以携带 tool_calls")

    # ---- 序列化 ----

    def to_dict(self) -> dict[str, Any]:
        """转为可 JSON 化的纯 dict（arguments 浅拷贝，避免共享可变引用）。"""
        data: dict[str, Any] = {"role": self.role.value, "content": self.content}
        if self.tool_calls:
            data["tool_calls"] = [
                {
                    "id": tc.id,
                    "name": tc.name,
                    "arguments": dict(tc.arguments),
                }
                for tc in self.tool_calls
            ]
        if self.tool_call_id is not None:
            data["tool_call_id"] = self.tool_call_id
        if self.name is not None:
            data["name"] = self.name
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Message:
        """从 dict 还原 Message（构造时自动校验）。"""
        tool_calls = tuple(
            ToolCall(
                id=tc["id"],
                name=tc["name"],
                arguments=dict(tc.get("arguments", {})),
            )
            for tc in data.get("tool_calls", [])
        )
        return cls(
            role=Role(data["role"]),
            content=data.get("content"),
            tool_calls=tool_calls,
            tool_call_id=data.get("tool_call_id"),
            name=data.get("name"),
        )

    # ---- 厂商格式转换 ----

    def to_openai(self) -> dict[str, Any]:
        """转换为 OpenAI Chat Completions 消息格式。"""
        result: dict[str, Any] = {"role": self.role.value}

        if self.role == Role.TOOL:
            result["tool_call_id"] = self.tool_call_id
            result["content"] = self.content or ""
            return result

        if self.role == Role.ASSISTANT and self.tool_calls:
            result["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {
                        "name": tc.name,
                        "arguments": json.dumps(tc.arguments, ensure_ascii=False),
                    },
                }
                for tc in self.tool_calls
            ]
            if self.content is not None:
                result["content"] = self.content
            return result

        result["content"] = self.content or ""
        return result

    @classmethod
    def from_openai(cls, msg: dict[str, Any]) -> Message:
        """从 OpenAI 消息 dict 解析为 Message。"""
        role = Role(msg["role"])

        if role == Role.TOOL:
            return cls.tool(
                tool_call_id=msg["tool_call_id"],
                name=msg.get("name") or "",
                content=msg.get("content") or "",
            )

        if role == Role.ASSISTANT:
            tool_calls = tuple(
                ToolCall(
                    id=tc["id"],
                    name=tc["function"]["name"],
                    arguments=json.loads(tc["function"].get("arguments") or "{}"),
                )
                for tc in msg.get("tool_calls", [])
            )
            return cls.assistant(
                content=msg.get("content"),
                tool_calls=tool_calls,
            )

        return cls(role=role, content=msg.get("content"))
