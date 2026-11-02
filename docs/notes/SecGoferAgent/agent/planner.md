---
tags: [agent, design, planner]
所属模块: src/sec/agent/planner.py
---

# 规划策略设计

> 对应源码：`src/sec/agent/planner.py`

## 职责

定义任务规划接口，提供多种规划策略，供主循环决定「下一步做什么」。

## 核心抽象（重点代码 + 说明）

```python
@dataclass(frozen=True, slots=True)
class PlanStep:
    """一个规划步。"""
    id: str
    description: str       # 干什么
    depends_on: tuple[str, ...] = ()  # 依赖的 step id（串行依赖）

@dataclass(frozen=True, slots=True)
class Plan:
    steps: tuple[PlanStep, ...]

class Planner(Protocol):
    """规划策略：决定「下一步做什么」。"""
    async def plan(self, state: Any, history: Sequence[AnyMessage]) -> Plan: ...
```

## 关键决策

### 决策 1：单步 vs 多步（策略可插拔）

| 策略 | 思路 | 适用 |
| --- | --- | --- |
| 单步（ReAct） | 模型直接决定下一步，不预拆解 | 对话式、短任务 |
| 多步拆解 | 先拆子任务（Plan），再逐步执行 | 复杂多步任务 |
| 反思式 | 失败后基于反馈重规划 | 失败恢复 |

**选择**：三种都作为「策略」实现，通过工厂/注册表切换；默认单步（对齐 [[loop]] 的 ReAct）。

### 决策 2：Plan 只含依赖（DAG），不含执行逻辑

`PlanStep.depends_on` 表达「串行依赖」（无依赖的 step 可并行），执行交给 [[loop]] / [[agent]]。Planner 只负责「拆解」，不负责「执行」。

## 参考分析

| 框架 | 规划 | 借鉴点 |
| --- | --- | --- |
| **LangGraph** | 图节点 + 边（plan-and-execute） | DAG 依赖表达 |
| **OpenAI Agents SDK** | planner 注入 | 可插拔策略 |

## 依赖与关系

- 依赖：[[base]]（推理）、[[message]]（上下文）
- 被调用：[[loop]]、[[agent]]

## 相关

- [[运行总览]]
- [[运行总览]]
