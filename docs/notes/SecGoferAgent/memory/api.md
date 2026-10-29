---
tags: [memory, design, rag]
所属模块: src/sec/memory/api.py
---

# 记忆门面设计

> 对应源码：`src/sec/memory/api.py`（P3 实现）

## 职责（先看这个）

**Memory = 记忆的统一入口（门面）**：封装内部组件（[[gate]] + [[retriever]] + [[semantic]] + [[episodic]]），调用方只认这一个对象。

```python
memory = Memory(embedder, db, provider)
result = await memory.retrieve(query)     # gate 门控 → 并行检索 → 聚合
await memory.remember(messages)           # consolidator 提取 → 写入（后置）
```

## 核心抽象（重点代码 + 说明）

```python
class Memory:
    def __init__(self, embedder, db, provider):
        # 内部组装：semantic / episodic / gate / retriever

    async def retrieve(self, query: str, top_k: int = 5) -> MemoryResult:
        # 1. gate.decide(query) → 要不要检索 + 提炼 query
        # 2. retriever.retrieve(query) → 并行检索 semantic + episodic
        # 3. 返回聚合结果

    async def remember(self, messages) -> ...:   # 后置：consolidator 提取写入
```

## 关键决策

### 决策：门面（一个对象），而非组件组装暴露给调用方

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 组件组装 | 调用方自己组装 gate+retriever+store | 灵活 | 调用方繁琐，暴露内部 |
| B. 门面（LangChain/OpenAI/ADK） | 一个 Memory 对象封装内部 | 调用方简单 | 内部封装 |

**选择 B**。「记忆」对调用方是整体能力；组件可插拔是框架内部的事（门面内部换组件，调用方无感）。

## 参考分析

| 框架 | 门面 | 借鉴点 |
| --- | --- | --- |
| **LangChain** | `memory=` 一个 Memory 对象 | 门面 |
| **OpenAI Agents SDK** | `memory=` MemoryABC | 门面 |
| **Google ADK** | MemoryService | 服务门面 |

## 相关

- [[gate]]（门控，内部组件）
- [[retriever]]（检索器，内部组件）
- [[semantic]] / [[episodic]]（存储，内部组件）
- [[记忆总览]]（架构导航）
- [[项目目录结构]]
