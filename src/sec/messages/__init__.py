"""messages 包 —— 消息与内容块。

对外导出：内容块（7 类）、消息类型（5 类 + 门面）、用量、序列化。
"""

from sec.messages.content import (
    Content,
    EvidenceContent,
    FileContent,
    ImageContent,
    SummaryContent,
    TextContent,
    ThinkingContent,
    ToolResultContent,
    ToolUseContent,
    content_from_dict,
    content_to_dict,
)
from sec.messages.message import (
    AnyMessage,
    AssistantMessage,
    EvidenceMessage,
    Message,
    StopReason,
    SummaryMessage,
    SystemMessage,
    ToolResultMessage,
    UserMessage,
    message_from_dict,
    message_to_dict,
)
from sec.messages.usage import SessionTotals, Usage

__all__ = [
    "Content",
    "EvidenceContent",
    "FileContent",
    "ImageContent",
    "SummaryContent",
    "TextContent",
    "ThinkingContent",
    "ToolResultContent",
    "ToolUseContent",
    "content_from_dict",
    "content_to_dict",
    "AnyMessage",
    "AssistantMessage",
    "EvidenceMessage",
    "Message",
    "StopReason",
    "SummaryMessage",
    "SystemMessage",
    "ToolResultMessage",
    "UserMessage",
    "message_from_dict",
    "message_to_dict",
    "Usage",
    "SessionTotals",
]
