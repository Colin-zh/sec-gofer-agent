---
tags: [messages, design, core]
所属模块: src/sec/messages/message.py
---

# 消息类型设计

> 对应源码：`src/sec/messages/message.py`（P1 已实现）

## 定位

这是 SDK 的「**共同语言**」。所有模块——`llm`、`agent/loop`、`tools`、未来的 `storage`——都通过同一种消息结构交换数据，从而屏蔽 OpenAI / Anthropic 等厂商的消息格式差异。

**设计原则**：不可变、类型安全、可序列化、与厂商解耦。

## 核心类型设计

### 角色枚举 `Role`

```python
class Role(StrEnum):
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"
```

> `StrEnum`（Python 3.11+）：既类型安全，又能直接当字符串用，便于序列化。

### 工具调用 `ToolCall`（assistant 发出的「我要调这个工具」）

```python
@dataclass(frozen=True, slots=True)
class ToolCall:
    id: str                    # 本次调用唯一标识，关联后续 tool 结果
    name: str                  # 工具名
    arguments: dict[str, Any]  # 已解析参数（内部统一用 dict，不存 JSON 串）
```

### 消息 `Message`

```python
@dataclass(frozen=True, slots=True)
class Message:
    role: Role
    content: str | None = None              # 文本内容，可空
    tool_calls: tuple[ToolCall, ...] = ()   # 仅 assistant 角色使用
    tool_call_id: str | None = None         # 仅 tool 角色使用，回指 ToolCall.id
    name: str | None = None                 # 仅 tool 角色使用，工具名
```

## 工厂方法（推荐构造方式）

```python
Message.system("你是助手")                       # system 消息
Message.user("北京今天多少度？")                   # user 消息
Message.assistant("答案是 23 度")                # 纯文本回答
Message.assistant(tool_calls=(tc,))             # 纯工具调用（content 为 None）
Message.tool(tool_call_id=tc.id, name="weather", content='{"temp": 23}')
```

> 工厂方法保证**构造即合法**，构造时通过 `__post_init__` 自动校验。

## 序列化（P2 持久化使用）

```python
def to_dict(self) -> dict[str, Any]: ...                    # → 可 JSON 化的纯 dict
@classmethod
def from_dict(cls, data: dict[str, Any]) -> "Message": ...  # 反向还原，带校验
```

## 厂商格式转换（P1 实现 OpenAI）

```python
def to_openai(self) -> dict[str, Any]: ...      # 内部 Message → OpenAI 消息 dict
@classmethod
def from_openai(cls, msg: dict[str, Any]) -> "Message": ...  # 反向解析

# Anthropic 转换 P1 后置，P2 补
```

转换关键映射（本模块最核心的「翻译」逻辑）：

| 概念 | 内部表示 | OpenAI | Anthropic |
| --- | --- | --- | --- |
| 工具参数 | `dict` | JSON 字符串 | `input` 字段 dict |
| 工具调用 | `ToolCall` | `tool_calls[].function` | `content` 里的 `tool_use` 块 |
| 工具结果 | `Message(role=TOOL)` | `role="tool"` + `tool_call_id` | `tool_result` 块 |

## 设计决策与理由

| 决策 | 理由 |
| --- | --- |
| `frozen=True`（不可变） | 消息在循环中反复传递，不可变避免被意外篡改；可哈希 → 可缓存/去重；线程安全 |
| `slots=True` | 消息对象大量创建，省内存 |
| `content` 可为 `None` | assistant 发纯工具调用时没有文本（OpenAI 也允许 `content=null`） |
| `arguments` 存 `dict` 而非 JSON 串 | 内部操作参数方便；JSON 串只在出站到厂商时临时转换 |
| `ToolCall` 独立成类型 | assistant 可一次发起多个并行工具调用，需结构化承载 |
| `tool_calls` 用 `tuple` | 与不可变原则一致 |

## 边界条件与约束

- **合法组合**（`validate()` 保证）：
  - `role=TOOL` → 必须同时有 `tool_call_id` 和 `name`
  - 非 tool 角色 → `tool_call_id` 必须为 `None`
  - 非 assistant 角色 → `tool_calls` 必须为空
- **不做**：对话序列的顺序校验（如 tool 消息必须紧跟对应 assistant 调用）——这是 [[loop]] 的职责，`Message` 只管单条消息自身合法性。

## 与其他模块的关系

| 模块 | 如何使用本类型 |
| --- | --- |
| [[base]] | `chat(messages)` 的入参/出参类型 |
| [[openai_provider]] | 调 `to_openai()` / `from_openai()` 做翻译 |
| [[loop]] | 用 `list[Message]` 维护对话历史，逐步 append |
| [[models]]（P2） | 用 `to_dict()` 落库 |

## 相关

- [[通用Agent SDK架构]]
- [[项目目录结构]]
- [[context]]
- [[tool]]
