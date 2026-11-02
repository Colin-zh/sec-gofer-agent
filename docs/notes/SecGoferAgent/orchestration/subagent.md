---
tags: [orchestration, design]
所属模块: src/sec/orchestration/subagent.py
---

# 子 Agent 委托设计

> 对应源码：`src/sec/orchestration/subagent.py`

## 职责

将子任务委派给独立 [[agent]] 执行并回收结果，支持并行与隔离上下文。

## 核心抽象（重点代码 + 说明）

```python
@dataclass(frozen=True, slots=True)
class SubTask:
    task: str                  # 子任务描述
    tools: tuple[ToolSpec, ...] = ()  # 子任务可用工具（最小权限）

class SubagentRunner:
    async def delegate(
        self, subtasks: Sequence[SubTask], *, parallel: bool = True, budget: SubagentBudget | None = None
    ) -> tuple[AgentResult, ...]:
        # 并行/串行委派给独立子 Agent，隔离 session，回收结果
```

## 关键决策

### 决策 1：隔离上下文（子 Agent 独立 session）

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 共享 session | 子 Agent 用主会话 | 上下文连续 | 子任务中间过程污染主会话 |
| B. 独立 session | 每个子 Agent 独立会话 | 隔离、可并行 | 需显式回收结果 |

**选择 B**。子任务的「中间推理」不污染主会话；只回收「最终结果」。

### 决策 2：并行 + 预算控制

- 无依赖的子任务并行执行（asyncio.gather），有依赖串行
- 每个子 Agent 限制步数/token（SubagentBudget），防止失控

## 参考分析

| 框架 | 委派 | 借鉴点 |
| --- | --- | --- |
| **pi** | subagent（委派子任务） | 隔离上下文、并行 |
| **OpenAI Agents SDK** | Agent as tool | 子 Agent 封装为工具 |

## 依赖与关系

- 依赖：[[agent]]、[[runner]]、[[session]]
- 被调用：[[workflow]]、[[handoff]]

## 相关

- [[编排总览]]
- [[编排总览]]
