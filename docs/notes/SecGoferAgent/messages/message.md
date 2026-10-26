---
tags: [messages, design, core]
所属模块: src/sec/messages/message.py
---

# 消息类型设计

> 对应源码：`src/sec/messages/message.py`
> 当前状态：**v3 设计已实现（统一入口 Message + 独立角色 dataclass）**

## 设计取向

> 决策时间：2026-10-26。**不照搬 sec-main**，在「统一入口」与「类型安全」之间取平衡。

**核心形态**：`Message` 是**统一入口（门面工厂）**，每个工厂方法返回**独立的角色 dataclass**。

```python
Message.system("你是助手")    # -> SystemMessage
Message.user("北京几度？")     # -> UserMessage
Message.assistant(...)        # -> AssistantMessage
Message.tool(...)             # -> ToolResultMessage
```

调用方只需记住 `Message.xxx()` 一个入口；拿到的是**类型精确**的独立对象（assistant 才有 `usage`，tool 才有 `is_error`），类型安全且不臃肿。

## 核心类型设计

### 角色 dataclass（四个独立类）

```python
@dataclass(frozen=True, slots=True)
class SystemMessage:
    role: Literal["system"] = field(default="system", init=False)
    content: str
    timestamp: float = field(default_factory=time.time)
    metadata: dict[str, Any] = field(default_factory=dict)

@dataclass(frozen=True, slots=True)
class UserMessage:
    role: Literal["user"] = field(default="user", init=False)
    content: str
    timestamp: float = field(default_factory=time.time)
    metadata: dict[str, Any] = field(default_factory=dict)

@dataclass(frozen=True, slots=True)
class AssistantMessage:
    role: Literal["assistant"] = field(default="assistant", init=False)
    content: str | None = None
    tool_calls: tuple[ToolCall, ...] = ()
    usage: Usage | None = None          # 方案 A：用量入消息
    stop_reason: StopReason = "stop"    # 方案 A：结束原因入消息
    timestamp: float = field(default_factory=time.time)
    metadata: dict[str, Any] = field(default_factory=dict)

@dataclass(frozen=True, slots=True)
class ToolResultMessage:
    role: Literal["tool_result"] = field(default="tool_result", init=False)
    tool_call_id: str
    tool_name: str
    content: str
    is_error: bool = False
    timestamp: float = field(default_factory=time.time)
    metadata: dict[str, Any] = field(default_factory=dict)
```

> `role` 用 `Literal[...] + field(init=False)` **由类型固定**，外部无法传错角色。

### 工具调用 `ToolCall`

```python
@dataclass(frozen=True, slots=True)
class ToolCall:
    id: str                    # 调用唯一标识，关联后续 tool 结果
    name: str                  # 工具名
    arguments: dict[str, Any]  # 已解析参数（内部 dict，出站才 JSON 化）
```

### 用量 `Usage` 与结束原因 `StopReason`

- `Usage`：独立拆分至 [[usage]]（`src/sec/messages/usage.py`），本模块通过 `from .usage import Usage` 引用。
- `StopReason`：定义在本模块（`message.py`），作为 `AssistantMessage.stop_reason` 的 `Literal` 字段类型。

> 拆分理由：`Usage` 是运行时类，被 provider 构造、metrics 读取等多模块引用，独立成叶子模块；`StopReason` 是 `Literal` 类型别名，运行时即字符串，主要作标注用，与消息协议内聚，故留在本模块。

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
        content: str | None = None,
        tool_calls: tuple[ToolCall, ...] = (),
        usage: Usage | None = None,
        stop_reason: StopReason = "stop",
    ) -> AssistantMessage: ...

    @classmethod
    def tool(
        cls,
        tool_call_id: str,
        tool_name: str,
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

> 用于类型标注（如 `chat(messages: Sequence[AnyMessage])`）。`Message` 名被门面占用，故联合类型叫 `AnyMessage`。

## 统一访问属性（每个角色类都实现）

```python
@property
def text(self) -> str: ...        # 纯文本（assistant 取 content 或 ""）
@property
def reasoning(self) -> str: ...   # 思维链；P1 恒 ""，接 ThinkingContent 后实现
@property
def tool_uses(self) -> list[ToolCall]: ...  # assistant 返回 list(tool_calls)，其余 []
def has_tool_use(self) -> bool: ...
```

> 让 [[loop]] 统一遍历 `m.text` / `m.has_tool_use()`，无需按类型分支。

## 序列化（严格类型校验）

```python
def message_to_dict(message: AnyMessage) -> dict[str, Any]: ...        # 协议序列化
def message_from_dict(data: Mapping[str, Any]) -> AnyMessage: ...      # 按 role 分发 + 严格校验

# 模块级私有辅助：_required_str / _optional_str / _required_bool / _optional_number / _required_list
```

`from_dict` 按 role 分发到具体类，并对每个字段做运行时类型断言，坏数据在入口报错。

## 模块划分

| 项 | 位置 |
| --- | --- |
| 四个角色 dataclass + `ToolCall` + `Message` 门面 + `AnyMessage` | `messages/message.py` |
| `Usage` | `messages/usage.py` |
| `ToolResult`（工具执行原始返回） | `tools/tool.py` |
| `to_openai` / `from_openai`（厂商格式转换） | `llm/openai_provider.py` |

> `base.chat()` 直接返回 `AssistantMessage`（自带 usage + stop_reason），无需额外 `ModelResponse` 包装。

## 冗余规避原则

### 原则 1：工具调用/结果的单一表示
- 工具调用 = `AssistantMessage.tool_calls`（顶层字段）
- 工具结果 = `ToolResultMessage`（独立类）
- ❌ 不引入 `ToolUseContent` / `ToolResultContent` 内容块双形态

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
| 统一入口 + 独立角色类 | 入口易用（`Message.xxx()`）+ 类型精确（assistant 才有 usage） |
| `usage`/`stop_reason` 入 `AssistantMessage` | 方案 A；独立类下不臃肿，`base.chat()` 直接返回 |
| `Usage` 拆到 `messages/usage.py` | 运行时被多模块构造/读取，独立叶子模块 |
| `role` 用 `Literal` 固定 | 独立类下无需运行时枚举，类型层面杜绝错传 |
| `frozen` + `slots` | 消息高频创建/传递，不可变 + 省内存 |
| `timestamp` / `metadata` 统一 | 排序、审计、[[tracing]] 时序；扩展容器 |
| `is_error` / `tool_name` | 区分工具成败；语义无歧义 |
| `arguments` 存 dict | 内部操作方便，出站才 JSON 化 |
| 严格类型校验 | 坏数据在反序列化入口报错 |

## 边界条件

- `AssistantMessage` 纯工具调用：`content=None` + `tool_calls` 非空（合法）
- `ToolResultMessage`：`tool_call_id` + `tool_name` 必填，`is_error` 标记成败
- `from_openai` 须区分「字段缺失 / null / 空串」，保留 `None` 语义（约束在 provider 层）

## 与其他模块的关系

| 模块 | 关系 |
| --- | --- |
| [[base]] | `chat(messages) -> AssistantMessage`（返回自带 usage/stop_reason） |
| [[openai_provider]] | 内部做「内部消息 ↔ OpenAI 格式」转换（本模块不参与） |
| [[loop]] | 遍历消息，用 `has_tool_use()` 决定是否执行工具 |
| [[context]] | 消费消息序列做 token 估算/裁剪（单向依赖） |
| [[models]]（P2） | 用 `message_to_dict()` 落库 |
| [[tool]] | 工具执行返回 `ToolResult`，由 [[loop]] 包装为 `ToolResultMessage` |

## 演进 roadmap（P1 后置）

| 特性 | 引入时机 |
| --- | --- |
| content 块列表（多模态/思维链） | P2~P3；块放独立 `content` 模块，仅作 content 取值类型 |
| `UsageCost` 分项成本 | P3~P4，扩展 `Usage` |
| `StopReason` 的 `pending`/`deferred` | P4 接异步 Provider |
| `ThinkingContent`（reasoning 实现） | 接 extended-thinking 模型时 |
| `diagnostics` | P4 可观测性 |

## 相关

- [[通用Agent SDK架构]]
- [[项目目录结构]]
- [[usage]]
- [[context]]
- [[tool]]
- [[loop]]
- [[base]]
