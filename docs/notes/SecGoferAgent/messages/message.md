---
tags: [messages, design, core]
所属模块: src/sec/messages/message.py
---

# 消息类型设计

> 对应源码：`src/sec/messages/message.py`

## 职责（先看这个）

**消息 = 对话里的「一句话」**，按说话人分六种角色，统一用 `Message` 门面构造：

```python
Message.system("你是助手")                    # → SystemMessage
Message.user("北京几度？")                     # → UserMessage
Message.assistant(text="我来查", tool_uses=(...))  # → AssistantMessage
Message.tool(tool_use_id="c1", content="23度")    # → ToolResultMessage
Message.summary("前文摘要...")                   # → SummaryMessage（压缩产物）
Message.evidence("检索证据...")                   # → EvidenceMessage（临时，不落盘）
```

六种角色是**独立的 dataclass**（不是带 role 字段的单一类），所以「assistant 才有 usage」「tool 才有结果」在类型层面就保证了。

## 核心抽象（重点代码 + 说明）

### 1. 六个角色类：`role` 用 `Literal` 固定

```python
@dataclass(frozen=True, slots=True)
class AssistantMessage:
    role: Literal["assistant"] = field(default="assistant", init=False)  # role 固定
    content: tuple[Content, ...] = ()   # 内容块列表（见 [[content]]）
    usage: Usage | None = None          # token 用量
    stop_reason: StopReason = "stop"    # 结束原因（驱动 loop）
    timestamp: float = ...
    metadata: dict = ...
```

**设计要点**：`role` 用 `Literal + init=False` 固定，外部**无法传错角色**（编译期杜绝）。`content` 是内容块列表（[[content]]），`usage`/`stop_reason` 是 assistant 专属。

### 2. 统一入口 `Message`（门面）

`Message` 是门面工厂，类似「一句话入口」——调用方只记 `Message.xxx()`，拿到类型精确的对象：

```python
class Message:
    @classmethod
    def system(cls, content: str) -> SystemMessage: ...   # str 自动包成 TextContent
    @classmethod
    def assistant(cls, text=None, thinking=None, tool_uses=(), ...) -> AssistantMessage: ...
```

### 3. 统一访问属性

每个角色类都有 `text` / `reasoning` / `tool_uses` / `has_tool_use()`，让 [[loop]] 统一遍历：

```python
m.text           # 拼接 TextContent 块
m.reasoning      # 拼接 ThinkingContent 块（assistant 专属）
m.has_tool_use() # 是否有工具调用
```

### 4. 严格类型校验的序列化

```python
message_to_dict(m) -> dict      # 序列化（content 块按 type 分发）
message_from_dict(d) -> AnyMessage  # 反序列化，逐字段类型断言
```

## 关键决策

### 决策 1：独立角色类 + 门面，而非单一 Message + 枚举

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. 单一类 + Role 枚举 | 一个类，role 区分 | 一个类 | assistant 才有 usage，validate 约束复杂 | 低 |
| B. 独立角色类 + 门面 | 四个类 + 工厂 | 类型精确 | 类数量多 | 高 |

**选择 B**。assistant 才有 `usage`、tool 才有结果块，独立类类型层面杜绝错配。

### 决策 2：所有消息 content 统一块列表

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. 纯 str | content 就是字符串 | 最简单 | 无法标记 thinking/多模态 | 低 |
| B. 块列表 | content 是 [[content]] 块 | 可标记性质 | str 需包 TextContent | 高 |

**选择 B**。`str` 仅作门面便捷输入，内部统一 `TextContent`。

### 决策 3：usage / stop_reason 入 AssistantMessage

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. 入消息 | 字段直接挂消息上 | `complete()` 直接返回 | 字段仅 assistant 有意义 | 高 |
| B. ModelResponse 包装 | 独立响应对象 | 消息纯粹 | 多一层解包 | 低 |

**选择 A**。`base.complete()` 直接返回 `AssistantMessage`，无需额外包装。

### 决策 4：Usage 拆出，StopReason 留本模块

- `Usage`（运行时类，被多模块引用）拆到 [[usage]]，独立叶子模块
- `StopReason`（Literal 别名，主要作字段标注）留在本模块，与消息内聚

## 参考分析（开源框架）

| 框架 | 消息建模 | 借鉴点 |
| --- | --- | --- |
| **OpenAI API** | role 字符串 + content | 角色划分 |
| **Anthropic Claude API** | system 独立字段 + 交替角色 | 角色语义 |
| **LangChain** | BaseMessage 抽象基类 + 子类 | 独立消息类型 |

本设计采用「独立角色类 + 统一门面」：既保留类型精确（LangChain 式子类），又提供便捷入口（门面工厂）。

## 对应实现

> `src/sec/messages/message.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 69 | `class SystemMessage` | 系统指令消息。 |
| 94 | `class UserMessage` | 用户输入消息。 |
| 119 | `class AssistantMessage` | 助手响应消息，携带内容块、用量与结束原因。 |
| 146 | `class ToolResultMessage` | 工具执行结果消息。 |
| 179 | `class SummaryMessage` | 历史对话摘要消息（context 压缩产物）。 |
| 204 | `class EvidenceMessage` | 检索证据消息（检索注入的证据，临时上下文，不落盘）。 |
| 238 | `class Message` | 统一消息入口，工厂方法返回独立的角色类型。 |
| 305 | `def message_to_dict` | 将消息序列化为可 JSON 编码的字典。 |
| 320 | `def message_from_dict` | 按角色还原消息，并对每个字段做严格类型校验。 |

## 相关

- [[content]]（content 块类型）
- [[usage]]（Usage 类型）
- [[loop]]（遍历消息、用 stop_reason 驱动）
- [[base]]（complete 返回 AssistantMessage）
- [[消息总览]]
- [[消息总览]]
