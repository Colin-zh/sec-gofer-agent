---
tags: [orchestration, design, workflow]
所属模块: —（规划中，代码未建）
status: planned
---

# 工作流编排设计

> **⏸ 规划中，代码未建。** 为避免空占位文件（只有 docstring 的 `.py`），源码位置暂不建文件；实现时按本文契约落地。

> 对应源码：`src/sec/orchestration/workflow.py`

**状态：目标设计，当前脚本占位。** 原先 DAG 与可循环状态图混用的描述在此明确：Workflow 是显式状态图，DAG 是可验证的无环子集。

## 职责

用 DAG/状态机定义多步骤流程，支持条件分支、循环与串并行组合。

## 目标状态与代码讲解

```python
from dataclasses import dataclass
from typing import Literal

@dataclass(frozen=True, slots=True)
class NodeState:
    node_id: str
    status: Literal["pending", "running", "waiting", "succeeded", "failed"]
    action_id: str | None
    output_ref: str | None
    iteration: int

@dataclass(frozen=True, slots=True)
class WorkflowState:
    definition_revision: str
    nodes: tuple[NodeState, ...]
    transition_count: int
    max_transitions: int
```

此代码是目标数据契约。定义版本固定流程结构，节点动作 ID 与 [[runtime/actions]] 关联，输出通过稳定引用定位，不把 Python 对象存入检查点。迭代序号区分有环流程的不同执行，转移预算保证可停止。

条件边引用注册的条件 ID，而不是 `eval` 模型或用户提供的字符串。执行前检查节点引用、起点、终点、不可达节点与循环退出约束；DAG 模式额外检查无环后才使用拓扑排序。并发节点分别持有动作状态，汇合点在所有必需输入成功后执行。

失败必须保存失败节点和原因；恢复复用已有节点动作，不重跑已成功节点。流程状态与 checkpoint 通过同一提交契约保存，tracing 只是观察。验证循环预算、汇合重复唤醒、节点执行后提交前崩溃、条件失败、取消与审批等待；目标通用恢复见 [[runtime/运行总览]]。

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
    # 原始接口草图；目标改为接收 runtime 的运行依赖并返回 RunResult。
    # 拓扑排序：无依赖节点并行，有依赖串行；条件分支按结果路由；循环带退出条件
```

## 关键决策

### 决策 1：DAG 而非硬编码流程

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 硬编码流程 | 代码写死顺序 | 简单 | 不可配置、难复用 |
| B. DAG 定义 | 节点 + 边（依赖/条件） | 可配置、可并行 | 需拓扑排序 |

目标选择显式状态图；节点是 Agent/工具/子流程。只有 DAG 子集用拓扑排序，循环由状态转移与预算驱动。

### 决策 2：状态追踪交给 [[state]] / [[tracing]]

目标 Workflow 拥有节点执行状态与转移规则，整体生命周期交给 [[runtime/state]]，持久恢复交给 [[runtime/checkpoint]]；tracing 不替代节点状态。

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
