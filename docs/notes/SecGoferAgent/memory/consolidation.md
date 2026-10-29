---
tags: [memory, design, rag]
所属模块: src/sec/memory/consolidation.py
---

# 记忆整合设计

> 对应源码：`src/sec/memory/consolidation.py`（P3-3 后置实现）

## 职责（先看这个）

**MemoryConsolidator = 从对话提取事实**：遍历消息，从「用户明确陈述」提取稳定事实写入 [[semantic]]，区分来源（origin）。

```python
consolidator = MemoryConsolidator(provider, semantic)
result = await consolidator.consolidate(messages)   # → 提取事实写入 semantic
```

## 核心抽象（待实现，P3-3）

```python
class MemoryConsolidator:
    def __init__(self, provider: ModelProvider, semantic: SemanticStore): ...
    async def consolidate(self, messages) -> MemoryConsolidationResult:
        # 遍历消息：user message 抽取事实（origin=user）
        #          assistant message 抽取推断（origin=assistant）
        # 写入 semantic（幂等去重）
```

## 关键决策（预留）

- **只提「明确陈述」**：从 user 消息提事实，从 assistant 消息提推断（区分 origin），不全自动提取
- **幂等**：向量相似度去重（见 [[semantic]] 决策 2），重复提取不重复写

## 相关

- [[semantic]]（写入目标）
- [[记忆总览]]（P3-3 定位）
- [[记忆总览]]
