---
tags: [messages, design, core]
所属模块: src/sec/messages/message.py
---

# 消息类型设计

> 对应源码：`src/sec/messages/message.py`
> 当前状态：**v6 已实现（工具调用/结果进 content 块，统一块列表）**

## 设计取向（v3 → v6）

| 决策点 | 结论 |
| --- | --- |
| 内容标记 | 引入 [[content]]（独立内容块类：TextContent / ThinkingContent / ImageContent / FileContent / ToolUseContent / ToolResultContent） |
| 工具表示 | 工具调用/结果也进 content 块（ToolUseContent / ToolResultContent），无顶层字段双形态 |
| 块范围 | 所有消息 content 统一块列表；`str` 仅作工厂方法便捷输入 |

**核心形态**：`Message` 是统一入口（门面工厂），返回独立的角色 dataclass。

```python
Message.system("你是助手")        # -> SystemMessage
Message.user("北京几度？")         # -> UserMessage
Message.assistant(text="我来查", tool_uses=(...))  # -> AssistantMessage
Message.tool(tool_use_id="c1", content="23度")    # -> ToolResultMessage
```

## 核心类型设计

### 内容块 `Content`

定义于 [[content]]（`messages/content.py`），独立 dataclass + type 判别 + Union，含 6 类：

```python
TextContent | ThinkingContent | ImageContent | FileContent
| ToolUseContent | ToolResultContent
```

### 角色 dataclass（四个独立类）

```python
@dataclass(frozen=True, slots=True)
class SystemMessage:
    role: Literal["system"] = field(default="system", init=False)
    content: tuple[Content, ...] = ()
    timestamp: float = field(default_factory=time.time)
    metadata: dict[str, Any] = field(default_factory=dict)

@dataclass(frozen=True, slots=True)
class UserMessage:
    role: Literal["user"] = field(default="user", init=False)
    content: tuple[Content, ...] = ()
    timestamp: float = field(default_factory=time.time)
    metadata: dict[str, Any] = field(default_factory=dict)

@dataclass(frozen=True, slots=True)
class AssistantMessage:
    role: Literal["assistant"] = field(default="assistant", init=False)
    content: tuple[Content, ...] = ()  # 含 ToolUseContent（工具调用）
    usage: Usage | None = None
    stop_reason: StopReason = "stop"
    timestamp: float = field(default_factory=time.time)
    metadata: dict[str, Any] = field(default_factory=dict)

@dataclass(frozen=True, slots=True)
class ToolResultMessage:
    role: Literal["tool_result"] = field(default="tool_result", init=False)
    content: tuple[Content, ...] = ()  # 含 ToolResultContent（工具结果）
    timestamp: float = field(default_factory=time.time)
    metadata: dict[str, Any] = field(default_factory=dict)
```

> `role` 用 `Literal[...] + field(init=False)` 固定；工具调用/结果作为 content 块，消息类不再有 `tool_calls` / `tool_call_id` / `tool_name` / `is_error` 顶层字段。

### 用量 `Usage` 与结束原因 `StopReason`

- `Usage`：独立拆分至 [[usage]]（`messages/usage.py`）
- `StopReason`：定义在本模块，作为 `AssistantMessage.stop_reason` 的 `Literal` 字段类型

### 统一入口 `Message`（门面工厂）

```python
class Message:
    """统一消息入口，工厂方法返回独立角色类型。"""

    @classmethod
    def system(cls, content: str) -> SystemMessage: ...

    @classmethod
    def user(cls, content: str) -> UserMessage: ...

    @classmethod
    def assistant(
        cls,
        text: str | None = None,  # 包装为 TextContent
        thinking: str | None = None,  # 包装为 ThinkingContent
        tool_uses: tuple[ToolUseContent, ...] = (),
        usage: Usage | None = None,
        stop_reason: StopReason = "stop",
    ) -> AssistantMessage: ...

    @classmethod
    def tool(
        cls,
        tool_use_id: str,
        content: str,
        is_error: bool = False,
    ) -> ToolResultMessage: ...
```

### 联合类型 `AnyMessage`

```python
AnyMessage: TypeAlias = (
    SystemMessage | UserMessage | AssistantMessage | ToolResultMessage
)
```

## 统一访问属性（每个角色类都实现）

```python
@property
def text(self) -> str: ...        # 拼接 TextContent.text 与 ToolResultContent.content
@property
def reasoning(self) -> str: ...   # assistant 拼接 ThinkingContent；其余 ""
@property
def tool_uses(self) -> list[ToolUseContent]: ...  # assistant 提取 ToolUseContent；其余 []
def has_tool_use(self) -> bool: ...
```

```python
# AssistantMessage 实现
def has_tool_use(self) -> bool:
    return any(isinstance(b, ToolUseContent) for b in self.content)
```

> 让 [[loop]] 统一遍历 `m.text` / `m.reasoning` / `m.has_tool_use()`，无需按类型分支。

## 序列化（严格类型校验）

```python
def message_to_dict(message: AnyMessage) -> dict[str, Any]: ...        # content 统一块序列化
def message_from_dict(data: Mapping[str, Any]) -> AnyMessage: ...      # 按 role 分发 + 严格校验

# 模块级私有辅助：_required_str / _optional_str / _required_bool / _required_number / _required_list
```

所有消息的 `content` 序列化为块列表：`[{"type": "tool_use", "id": ...}, ...]`，按 type 分发。

## 模块划分

| 项 | 位置 |
| --- | --- |
| 四个角色 dataclass + `Message` 门面 + `AnyMessage` + `StopReason` | `messages/message.py` |
| 六类内容块 + `Content` + 序列化 | `messages/content.py` |
| `Usage` | `messages/usage.py` |
| 厂商格式转换 | `llm/openai_provider.py` 等 |

> `base.complete()` 直接返回 `AssistantMessage`（自带 usage + stop_reason）。

## 冗余规避原则

### 原则 1：工具单一表示（content 块）
- 工具调用 = `ToolUseContent`（`AssistantMessage.content` 中）
- 工具结果 = `ToolResultContent`（`ToolResultMessage.content` 中）
- ✅ 无顶层 `tool_calls` / `is_error` / `tool_name` 字段双形态

### 原则 2：message 与 context 职责分离
| 层 | 职责 | 边界 |
| --- | --- | --- |
| [[message]] | 数据载体：谁在何时说了什么 | 不含 token 估算、裁剪、压缩 |
| [[context]] | 管理逻辑：token / 窗口 / 压缩 | 不定义消息角色/类型 |

单向依赖：`context → message`。

### 原则 3：摘要产物不进入消息角色体系
压缩摘要是 [[context]] 的产出，由 [[loop]] 决定注入方式，不新增 `CompactionSummaryMessage` 等扩展角色。

## 设计决策表

| 决策 | 理由 |
| --- | --- |
| 统一入口 + 独立角色类 | 入口易用 + 类型精确 |
| 独立内容块类 | 不同块字段不同，isinstance 判断更类型安全 |
| 工具进 content 块 | 对齐 sec-main 完整块体系，保留块顺序语义 |
| 所有消息统一块 | 统一内容表示，str 仅作工厂便捷输入 |
| `usage`/`stop_reason` 入 `AssistantMessage` | `base.complete()` 直接返回 |
| `Usage` 拆到 `usage.py` | 运行时被多模块引用，独立叶子模块 |
| `role` 用 `Literal` 固定 | 类型层面杜绝错传 |
| `frozen` + `slots` | 不可变 + 省内存 |
| 严格类型校验 | 坏数据在反序列化入口报错 |

## 边界条件

- `AssistantMessage` 纯工具调用：`content=(ToolUseContent, ...)` + `stop_reason="tool_use"`（合法）
- `AssistantMessage` 思考 + 回答：`content=(ThinkingContent, TextContent)`
- `ToolResultMessage`：`content` 含 `ToolResultContent`（`tool_use_id` + `content` + `is_error`）
- `from_openai` 须区分「字段缺失 / null / 空串」，保留 `None` 语义（约束在 provider 层）

## 与其他模块的关系

| 模块 | 关系 |
| --- | --- |
| [[base]] | `complete(messages) -> AssistantMessage`（返回自带 usage/stop_reason） |
| [[openai_provider]] | 内部做「内部消息 ↔ OpenAI 格式」转换（ToolUseContent → tool_calls 等） |
| [[loop]] | 遍历消息，用 `has_tool_use()` / `tool_uses` 执行工具 |
| [[context]] | 消费消息序列做 token 估算/裁剪（单向依赖） |
| [[models]]（P2） | 用 `message_to_dict()` 落库 |
| [[tool]] | 工具执行返回结果，由 [[loop]] 包装为 `ToolResultMessage` |

## 演进 roadmap（P1 后置）

| 特性 | 引入时机 |
| --- | --- |
| `UsageCost` 分项成本 | P3~P4 |
| `StopReason` 的 `pending`/`deferred` | P4 接异步 Provider |
| `diagnostics` | P4 可观测性 |

## 相关

- [[通用Agent SDK架构]]
- [[项目目录结构]]
- [[content]]
- [[usage]]
- [[context]]
- [[tool]]
- [[loop]]
- [[base]]
