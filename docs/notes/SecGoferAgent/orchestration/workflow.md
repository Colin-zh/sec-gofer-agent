---
tags: [orchestration, design, workflow]
所属模块: src/sec/orchestration/workflow.py
---

# 工作流编排设计

> 对应源码：`src/sec/orchestration/workflow.py`

## 职责

用 DAG/状态机定义多步骤流程，支持条件分支、循环与串并行组合。

## 核心抽象（重点代码 + 说明）

```python
@dataclass(frozen=True, slots=True)
class WorkflowNode:
    id: str
    kind: Literal["agent", "tool", "subflow"]  # 节点类型
    agent: str | None = None      # kind=agent 时的目标 Agent
    tool: str | None = None       # kind=tool 时的工具名

@dataclass(frozen=True, slots=True)
class WorkflowEdge:
    source: str                   # 上游节点 id
    target: str                   # 下游节点 id
    condition: str | None = None  # 条件分支（按上游结果路由）

class Workflow:
    nodes: tuple[WorkflowNode, ...]
    edges: tuple[WorkflowEdge, ...]
    async def run(self, context: AgentContext) -> AgentResult: ...
    # 拓扑排序：无依赖节点并行，有依赖串行；条件分支按结果路由；循环带退出条件
```

## 关键决策

### 决策 1：DAG 而非硬编码流程

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 硬编码流程 | 代码写死顺序 | 简单 | 不可配置、难复用 |
| B. DAG 定义 | 节点 + 边（依赖/条件） | 可配置、可并行 | 需拓扑排序 |

**选择 B**。节点是 Agent/工具/子流程，边定义依赖与条件分支；无依赖节点并行（拓扑排序）。

### 决策 2：状态追踪交给 [[state]] / [[tracing]]

Workflow 只负责「调度」（排序/并行/分支），整体进度与轨迹由 [[state]]（进度）与 [[tracing]]（轨迹）记录，不内置进度状态机。

## 参考分析

| 框架 | 工作流 | 借鉴点 |
| --- | --- | --- |
| **LangGraph** | 图节点 + 边（StateGraph） | DAG + 条件边 |
| **pi** | workflow | 多步流程编排 |

## 依赖与关系

- 依赖：[[subagent]]、[[agent]]、[[state]]
- 被调用：SDK 顶层编排入口

## 相关

- [[编排总览]]
- [[编排总览]]
