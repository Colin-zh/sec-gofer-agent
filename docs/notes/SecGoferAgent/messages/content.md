---
tags: [messages, design, content]
所属模块: src/sec/messages/content.py
---

# 内容块设计

> 对应源码：`src/sec/messages/content.py`
> 参考 sec-main `_types/content.py` 的设计思路（独立 dataclass + type 判别 + Union），**仅作思路参考，不照搬**。

## 职责

定义消息内容块，区分文本（text）、思维链（thinking）、图像（image）、文件（file）、工具调用（tool_use）、工具结果（tool_result）。

## 设计取向

采用 sec-main 的「**独立 dataclass + type 判别 + Union**」，而非「统一类 + kind 字段」：

- 不同内容块字段不同（`TextContent.text` vs `ImageContent.url/data_type`），独立类类型更精确
- `type` 字段用 `Literal + init=False` 固定，类型层面杜绝错传
- 用 `isinstance` 判断块类型，比 `kind` 字符串比较更类型安全

## 核心类型

### TextContent

```python
@dataclass(frozen=True, slots=True)
class TextContent:
    type: Literal["text"] = field(default="text", init=False)
    text: str
```

### ThinkingContent

```python
@dataclass(frozen=True, slots=True)
class ThinkingContent:
    type: Literal["thinking"] = field(default="thinking", init=False)
    thinking: str
    signature: str | None = None   # 签名（如 Anthropic thinking_signature）
    redacted: bool | None = None   # 是否脱敏
```

### ImageContent

```python
@dataclass(frozen=True, slots=True)
class ImageContent:
    type: Literal["image"] = field(default="image", init=False)
    url: str          # data URL 或 HTTPS 地址
    data_type: str    # MIME 类型（image/png 等）
```

### FileContent

```python
@dataclass(frozen=True, slots=True)
class FileContent:
    type: Literal["file"] = field(default="file", init=False)
    url: str          # data URL 或 HTTPS 地址
    data_type: str    # MIME 类型（application/pdf 等）
```

### ToolUseContent

```python
@dataclass(frozen=True, slots=True)
class ToolUseContent:
    type: Literal["tool_use"] = field(default="tool_use", init=False)
    id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)
```

### ToolResultContent

```python
@dataclass(frozen=True, slots=True)
class ToolResultContent:
    type: Literal["tool_result"] = field(default="tool_result", init=False)
    tool_use_id: str
    content: str
    is_error: bool = False
```

### 联合类型

```python
Content = (
    TextContent | ThinkingContent | ImageContent | FileContent
    | ToolUseContent | ToolResultContent
)
```

## 边界（工具单一表示）

content 块承载全部内容，**包括工具**，且工具只以 content 块形式存在（无顶层字段双形态）：

- 工具调用 = `ToolUseContent`（在 `AssistantMessage.content` 中）
- 工具结果 = `ToolResultContent`（在 `ToolResultMessage.content` 中）
- ✅ 单一表示：无 `tool_calls` 顶层字段、无独立 `is_error`/`tool_name` 字段

## 序列化（按 type 分发）

```python
def content_to_dict(content: Content) -> dict[str, Any]: ...
def content_from_dict(data: Mapping[str, Any]) -> Content: ...
# 按 type 字段分发，未知类型显式报错
```

可选字段（`signature` / `redacted`）仅在非 None 时序列化。

## 使用范围

所有消息的 `content` 统一为块列表（`tuple[Content, ...]`）；`str` 仅作为工厂方法的便捷输入，内部包装为 `TextContent`。

## 演进 roadmap

| 特性 | 时机 |
| --- | --- |
| 多模态工具结果附件 | P3 工具返回图片时 |

## 相关

- [[message]]
- [[通用Agent SDK架构]]
- [[项目目录结构]]
