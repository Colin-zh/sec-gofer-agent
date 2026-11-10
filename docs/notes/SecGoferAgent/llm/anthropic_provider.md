---
tags: [llm, design, provider]
所属模块: src/sec/llm/anthropic_provider.py
---

# Anthropic 适配器设计

> 对应源码：`src/sec/llm/anthropic_provider.py`（已实现）

## 职责（先看这个）

**anthropic_provider = 把 Anthropic Messages API 适配成 [[base]] 统一协议**。与 OpenAI 的差异集中在消息格式与字段命名。

## 核心抽象（重点代码 + 说明）

### 1. system 提取到独立字段

Anthropic 的 system 不在 messages 里，而是独立的 `system` 字段：

```python
system, wire_messages = _to_anthropic_messages(messages)
# SystemMessage 提取到 system 字段（多个用换行拼接），其余消息转 wire 格式
```

### 2. 角色交替合并

EvidenceMessage 按 user 文本块发送，参与相邻 user 合并，不加入独立 system 字段；证据仍为临时上下文，不写入 Session。其类型转换已通过本地回归测试；不据此宣称真实 Anthropic 服务已验收。

Anthropic 要求消息**角色交替**（不能连续同角色），需合并相邻同角色消息：

```python
# 相邻 user 合并、相邻 assistant 合并，满足对话序列要求
```

### 3. 字段命名差异

| Anthropic | OpenAI |
| --- | --- |
| `input_schema` | `parameters` |
| `stop_reason`（end_turn/max_tokens/tool_use） | `finish_reason` |
| `cache_read_input_tokens` | `cached_tokens` |

### 4. thinking 入站保留（非流式）

Anthropic 的 thinking 在 final message 的 content 块里（**非流式**，与 OpenAI 的 `reasoning_content` 流式不同），入站保留为 `ThinkingContent`：

```python
# 入站：response.content 的 thinking 块 → ThinkingContent
# 出站：assistant 的 ThinkingContent → {"type": "thinking", ...}
```

### 5. 错误分类三档（与 [[openai_provider]] 一致）

连接错误 → `RetryableProviderError`，429/5xx → `RetryableProviderError`，格式错误 → `ProviderProtocolError`。重试由 SDK 层 `max_retries` 承接。

## 关键决策

### 决策 1：system 提取到独立字段

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. system 作为消息 | 像 OpenAI 放 messages | 统一 | Anthropic 要求独立字段 | 低 |
| B. 提取到独立字段 | 从 messages 抽出 | 符合协议 | 转换逻辑 | 高 |

**选择 B**。

### 决策 2：角色交替合并

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. 不合并 | 原样转换 | 简单 | 违反角色交替要求 | 低 |
| B. 合并相邻同角色 | 连续同角色合并 | 符合协议 | 合并逻辑 | 高 |

**选择 B**。

### 决策 3：错误分类三档（与 openai 一致）

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. 统一错误 | 所有错误一个类型 | 简单 | 无法区分可重试 | 低 |
| B. 三档分类 | 连接可重试/状态按 HTTP/协议不可重试 | 重试决策有据 | 分类逻辑 | 高 |

**选择 B**。与 [[openai_provider]] 保持一致。

## 参考分析（开源框架）

| 框架 | 参考点 |
| --- | --- |
| **Anthropic Messages API**（官方文档） | system 独立字段、角色交替、content 块结构 |

## 对应实现

> `src/sec/llm/anthropic_provider.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 47 | `class AnthropicProvider` | Anthropic Messages 适配器。 |

## 相关

- [[base]]
- [[message]]
- [[usage]]
- [[模型总览]]
- [[模型总览]]
