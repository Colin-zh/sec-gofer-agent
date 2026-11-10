---
tags: [messages, design, content]
所属模块: src/sec/messages/content.py
---

# 内容块设计

> 对应源码：`src/sec/messages/content.py`

## 职责（先看这个）

**内容块 = 给消息内容加「性质标记」**。一条消息的 `content` 不是裸字符串，而是若干「块」，每块标记自己是什么——普通文本、思维链、图片、工具调用……

```python
content = (
    ThinkingContent(thinking="让我想想..."),   # 思维链块
    TextContent(text="答案是 23 度"),          # 文本块
    ToolUseContent(id="c1", name="weather", arguments={"city": "bj"}),  # 工具调用块
)
```

好处：一条消息能**混合多种内容**（先说思路、再给答案、同时调工具），且每块的类型在编译期就确定。

## 核心抽象（重点代码 + 说明）

### 1. 八类内容块：独立 dataclass + `type` 判别

```python
@dataclass(frozen=True, slots=True)
class TextContent:
    type: Literal["text"] = field(default="text", init=False)   # type 固定
    text: str

@dataclass(frozen=True, slots=True)
class ToolUseContent:
    type: Literal["tool_use"] = field(default="tool_use", init=False)
    id: str            # 调用 id，关联后续 tool 结果
    name: str          # 工具名
    arguments: dict    # 参数
```

八类：`TextContent` / `ThinkingContent` / `ImageContent` / `FileContent` / `ToolUseContent` / `ToolResultContent` / `SummaryContent`（摘要）/ `EvidenceContent`（检索证据）。

**设计要点**：`type` 用 `Literal` 固定（类似 [[message]] 的 `role`），块类型用 `isinstance` 判断——比「统一类 + kind 字符串」更类型安全。

### 2. 联合类型 `Content`

```python
type Content = (
    TextContent | ThinkingContent | ImageContent
    | FileContent | ToolUseContent | ToolResultContent
    | SummaryContent | EvidenceContent
)
```

### 3. 序列化：按 `type` 分发 + 严格校验

```python
def content_to_dict(content: Content) -> dict: ...      # {"type": "text", "text": "..."}
def content_from_dict(data) -> Content: ...             # 按 type 分发，未知类型报错
```

`from_dict` 对每个字段做严格类型断言，坏数据在入口就报错，而非延迟到下游。

## 关键决策

### 决策 1：独立 dataclass + type，而非统一类 + kind

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. 统一类 + kind | `ContentBlock(text, kind)` | 一个类 | 不同块字段各异，kind 字符串判断不类型安全 | 低 |
| B. 独立 dataclass + type | 每类一个类 | 类型精确，isinstance 判断 | 类数量多 | 高 |

**选择 B**。不同块字段差异大（`TextContent.text` vs `ImageContent.url`），独立类类型更精确。

### 决策 2：工具进内容块，消除双形态

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. 工具用顶层字段 | `tool_calls` 字段 + 独立消息 | 工具与内容分离 | 顺序语义丢失 | 低 |
| B. 工具进内容块 | ToolUseContent / ToolResultContent | 保留顺序，单一表示 | 需从块提取 | 高 |

**选择 B**。工具调用/结果只以块形式存在，无「顶层字段 + 内容块」双形态。

### 决策 3：严格类型校验

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. 宽松解析 | `data.get()` 容错 | 简单 | 坏数据延迟到下游报错 | 低 |
| B. 严格校验 | 逐字段类型断言 | 入口拦截坏数据 | 辅助函数多 | 高 |

**选择 B**。

## 参考分析（开源框架）

| 框架 | 内容块机制 | 借鉴点 |
| --- | --- | --- |
| **Anthropic Claude API** | content 是块数组（`text` / `tool_use` / `thinking` 块） | 独立块 + type 判别 |
| **OpenAI API** | 消息 content 支持文本 / 多模态 / tool_calls | 工具调用作为内容的一部分 |

本设计借鉴 Anthropic 的「独立块 + type 判别」，但**去掉了工具块与独立消息的双形态**（工具只以块存在）。

## 对应实现

> `src/sec/messages/content.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 16 | `class TextContent` | 普通文本内容块。 |
| 24 | `class ThinkingContent` | 模型推理（思维链）内容块。 |
| 34 | `class ImageContent` | 图像内容块（data URL 或 HTTPS 地址）。 |
| 43 | `class FileContent` | 文件内容块（data URL 或 HTTPS 地址）。 |
| 52 | `class ToolUseContent` | 模型发起的一次工具调用。 |
| 62 | `class ToolResultContent` | 工具执行结果。 |
| 72 | `class SummaryContent` | 历史对话摘要内容块（context 压缩产物）。 |
| 80 | `class EvidenceContent` | 检索证据内容块（检索注入的证据，临时上下文，不落盘）。 |
| 99 | `def content_to_dict` | 将内容块序列化为含 type 判别字段的字典。 |
| 133 | `def content_from_dict` | 按 type 字段还原内容块，严格类型校验，未知类型显式报错。 |

## 相关

- [[message]]（消息的 content 用本模块的块）
- [[tool]]（ToolUseContent 是工具调用的载体）
- [[消息总览]]
