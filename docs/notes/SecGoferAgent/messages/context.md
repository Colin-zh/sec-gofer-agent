---
tags: [messages, design, context]
所属模块: src/sec/messages/context.py
---

# 上下文窗口管理设计

> 对应源码：`src/sec/messages/context.py`

## 职责

负责 token 估算、上下文窗口裁剪、历史压缩与摘要。

## 与 message 的边界（职责分离）

> 针对 `sec-main` 消息协议中「消息与内容块纠缠」的冗余，本版强制单向依赖。

| 层 | 职责 | 明确不做什么 |
| --- | --- | --- |
| [[message]] | **数据载体**：谁在何时说了什么 | 不含 token 计算、窗口裁剪、压缩 |
| context（本模块） | **管理逻辑**：token / 窗口 / 压缩 | 不定义任何消息角色/类型 |

**依赖方向**：`context → message`（单向）。`message` 不感知 `context` 的存在。

## 核心设计要点

- **token 估算**：无精确 tokenizer 时启发式估算，或按模型 tokenizer 精确计算
- **窗口裁剪**：超限时按策略裁剪（保留 system + 最近消息 + 关键工具结果）
- **压缩/摘要**：对过早历史做摘要，减少信息损失
- **预算控制**：结合 [[settings]] 的 token 预算与 [[metrics]] 统计

## 压缩摘要的承载方式

压缩摘要是本模块的**产出**，但**不新增消息角色**：

1. context 只负责「**计算**」：判断何时触发压缩、生成摘要文本
2. 「摘要如何进入对话」由 [[loop]] 决定（如作为 `SystemMessage` / `UserMessage` 注入）
3. ❌ 不引入 `CompactionSummaryMessage` 独立角色（规避 sec-main 的角色膨胀）

## 内容块（content blocks）未来引入的边界

若未来 [[message]] 的 `content` 需支持多模态/思维链（块列表），约束如下：

- 块类型定义在**独立 `content` 模块**，仅作为 `content` 字段的取值类型
- 块**不承载消息角色语义**（不出现「工具调用块」与独立消息双形态）
- 与 context 仍保持**单向依赖**：context 消费块做估算，块不调用 context

## 依赖与关系

- 依赖：[[message]]、[[settings]]
- 被调用：[[loop]]、[[short_term]]、[[anthropic_provider]]（长上下文场景）

## 相关

- [[通用Agent SDK架构]]
- [[项目目录结构]]
- [[message]]
- [[short_term]]
