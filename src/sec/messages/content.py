"""内容块类型定义。

定义消息内容块（独立 dataclass + type 判别 + Union），区分文本（text）、
思维链（thinking）、图像（image）、文件（file）、工具调用（tool_use）与
工具结果（tool_result）。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal


@dataclass(frozen=True, slots=True)
class TextContent:
    """普通文本内容块。"""

    type: Literal["text"] = field(default="text", init=False)
    text: str


@dataclass(frozen=True, slots=True)
class ThinkingContent:
    """模型推理（思维链）内容块。"""

    type: Literal["thinking"] = field(default="thinking", init=False)
    thinking: str
    signature: str | None = None
    redacted: bool | None = None


@dataclass(frozen=True, slots=True)
class ImageContent:
    """图像内容块（data URL 或 HTTPS 地址）。"""

    type: Literal["image"] = field(default="image", init=False)
    url: str  # data URL 或 HTTPS 地址
    data_type: str  # MIME 类型（image/png 等）


@dataclass(frozen=True, slots=True)
class FileContent:
    """文件内容块（data URL 或 HTTPS 地址）。"""

    type: Literal["file"] = field(default="file", init=False)
    url: str  # data URL 或 HTTPS 地址
    data_type: str  # MIME 类型（application/pdf 等）


@dataclass(frozen=True, slots=True)
class ToolUseContent:
    """模型发起的一次工具调用。"""

    type: Literal["tool_use"] = field(default="tool_use", init=False)
    id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ToolResultContent:
    """工具执行结果。"""

    type: Literal["tool_result"] = field(default="tool_result", init=False)
    tool_use_id: str
    content: str
    is_error: bool = False


@dataclass(frozen=True, slots=True)
class SummaryContent:
    """历史对话摘要内容块（context 压缩产物）。"""

    type: Literal["summary"] = field(default="summary", init=False)
    text: str


@dataclass(frozen=True, slots=True)
class EvidenceContent:
    """检索证据内容块（检索注入的证据，临时上下文，不落盘）。"""

    type: Literal["evidence"] = field(default="evidence", init=False)
    text: str


type Content = (
    TextContent
    | ThinkingContent
    | ImageContent
    | FileContent
    | ToolUseContent
    | ToolResultContent
    | SummaryContent
    | EvidenceContent
)


def content_to_dict(content: Content) -> dict[str, Any]:
    """将内容块序列化为含 type 判别字段的字典。"""
    result: dict[str, Any] = {"type": content.type}
    if isinstance(content, TextContent):
        result["text"] = content.text
    elif isinstance(content, ThinkingContent):
        result["thinking"] = content.thinking
        if content.signature is not None:
            result["signature"] = content.signature
        if content.redacted is not None:
            result["redacted"] = content.redacted
    elif isinstance(content, ImageContent):
        result["url"] = content.url
        result["data_type"] = content.data_type
    elif isinstance(content, FileContent):
        result["url"] = content.url
        result["data_type"] = content.data_type
    elif isinstance(content, ToolUseContent):
        result["id"] = content.id
        result["name"] = content.name
        result["arguments"] = dict(content.arguments)
    elif isinstance(content, ToolResultContent):
        result["tool_use_id"] = content.tool_use_id
        result["content"] = content.content
        result["is_error"] = content.is_error
    elif isinstance(content, SummaryContent):
        result["text"] = content.text
    elif isinstance(content, EvidenceContent):
        result["text"] = content.text
    else:  # pragma: no cover - 防御性分支
        raise ValueError(f"unsupported content type: {type(content).__name__!r}")
    return result


def content_from_dict(data: Mapping[str, Any]) -> Content:
    """按 type 字段还原内容块，严格类型校验，未知类型显式报错。"""
    kind = _required_str(data, "type")
    if kind == "text":
        return TextContent(text=_required_str(data, "text"))
    if kind == "thinking":
        return ThinkingContent(
            thinking=_required_str(data, "thinking"),
            signature=_optional_str(data, "signature"),
            redacted=_optional_bool(data, "redacted"),
        )
    if kind == "image":
        return ImageContent(
            url=_required_str(data, "url"),
            data_type=_required_str(data, "data_type"),
        )
    if kind == "file":
        return FileContent(
            url=_required_str(data, "url"),
            data_type=_required_str(data, "data_type"),
        )
    if kind == "tool_use":
        return ToolUseContent(
            id=_required_str(data, "id"),
            name=_required_str(data, "name"),
            arguments=dict(_required_mapping(data, "arguments")),
        )
    if kind == "tool_result":
        return ToolResultContent(
            tool_use_id=_required_str(data, "tool_use_id"),
            content=_required_str(data, "content"),
            is_error=_required_bool(data, "is_error"),
        )
    if kind == "summary":
        return SummaryContent(text=_required_str(data, "text"))
    if kind == "evidence":
        return EvidenceContent(text=_required_str(data, "text"))
    raise ValueError(f"unsupported content type: {kind!r}")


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


def _optional_bool(data: Mapping[str, Any], key: str) -> bool | None:
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, bool):
        raise ValueError(f"{key} 必须为布尔值或 null")
    return value


def _required_bool(data: Mapping[str, Any], key: str) -> bool:
    value = data.get(key)
    if not isinstance(value, bool):
        raise ValueError(f"{key} 必须为布尔值")
    return value


def _required_mapping(data: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    value = data.get(key)
    if not isinstance(value, Mapping):
        raise ValueError(f"{key} 必须为对象")
    return value
