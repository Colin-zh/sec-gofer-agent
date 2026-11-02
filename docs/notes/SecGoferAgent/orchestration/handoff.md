---
tags: [orchestration, design, handoff]
所属模块: src/sec/orchestration/handoff.py
---

# Agent 交接设计

> 对应源码：`src/sec/orchestration/handoff.py`

## 职责

实现多个 [[agent]] 之间的任务交接与上下文传递，支持路由式协作。

## 核心抽象（重点代码 + 说明）

```python
@dataclass(frozen=True, slots=True)
class Handoff:
    """交接包：任务 + 上下文摘要 + 目标 Agent。"""
    task: str                # 交接的任务
    summary: str             # 上下文摘要（浓缩，非全量历史）
    target: str              # 目标 Agent 标识
    trace_id: str | None = None

class HandoffRouter:
    async def handoff(self, source: Agent, handoff: Handoff, context: AgentContext) -> AgentResult: ...
    # 路由到目标 Agent，传递浓缩上下文，记录交接链
```

## 关键决策

### 决策 1：浓缩传递，而非全量历史

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 全量历史 | 交接传完整对话 | 无信息丢失 | 上下文爆炸 |
| B. 浓缩摘要 | 只传「任务 + 关键上下文摘要」 | 轻量、聚焦 | 需摘要（可复用 [[context]] 压缩） |

**选择 B**。交接不是「复制会话」，而是「浓缩关键信息」；摘要复用 [[context]] 的压缩能力。

### 决策 2：交接链记录（可回溯）

每次交接记录「源 Agent → 目标 Agent + 摘要 + trace_id」，供 [[tracing]] 追踪完整协作路径（谁交接给谁、为什么）。

## 参考分析

| 框架 | 交接 | 借鉴点 |
| --- | --- | --- |
| **OpenAI Agents SDK** | Agent handoffs | 交接对象 + 路由 |

## 依赖与关系

- 依赖：[[agent]]、[[subagent]]、[[message]]
- 关联：[[workflow]]（作为其边的一种实现）

## 相关

- [[编排总览]]
- [[编排总览]]
