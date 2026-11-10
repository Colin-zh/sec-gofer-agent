---
tags: [runtime, design, plan]
所属模块: src/sec/runtime/plan.py
status: implemented
---

# 计划数据结构（plan）

> 对应源码：`src/sec/runtime/plan.py`（39 行）

## 职责

**纯数据结构**：表达「要做什么、谁依赖谁」。**不含任何规划算法**。

```python
@dataclass(frozen=True, slots=True)
class PlanStep:
    id: str
    description: str                    # 自然语言（交给模型或代码）
    depends_on: tuple[str, ...] = ()    # 依赖的步骤 id
    agent: str | None = None            # 指定执行者（Agent.name）

@dataclass(frozen=True, slots=True)
class Plan:
    steps: tuple[PlanStep, ...] = ()

    def ready(self, completed: frozenset[str]) -> tuple[PlanStep, ...]:
        """依赖均已完成的步骤（可并行执行）。"""

    def is_complete(self, completed: frozenset[str]) -> bool: ...
```

## 关键决策

### 决策 1：只有数据结构，没有执行器

| 方案 | 问题 |
| --- | --- |
| A. `Plan` 自己跑（`plan.execute(agent)`） | 计划策略（顺序/并行/重规划）要写进 SDK，而这是**应用层职责** |
| **B. 纯数据 + `ready()` / `is_complete()`** | ✅ 应用决定怎么跑，SDK 只提供结构 |

对齐「编排归应用」的原则（见 [[编排总览]]）：

```
应用调用模型 → 生成 Plan
应用按 plan.ready() 决定下一批
应用把每个 step 交给 Agent / subagent 执行
应用把完成的 id 加进 completed
```

**SDK 不替你做规划**，因为规划策略千差万别（ReAct / Plan-and-Execute / 人工审核）。

### 决策 2：`depends_on` 用 id 而不是对象引用

```python
PlanStep(id="a", description="读代码")
PlanStep(id="b", description="写测试", depends_on=("a",))    # 用 id
```

| 方案 | 问题 |
| --- | --- |
| A. `depends_on: tuple[PlanStep, ...]` | 循环引用无法序列化；比较时递归 |
| **B. `depends_on: tuple[str, ...]`** | ✅ 可序列化、可比较、`ready()` 是集合运算 |

### 决策 3：`ready()` 返回「可并行的全部」，不是「第一个」

```python
def ready(self, completed: frozenset[str]) -> tuple[PlanStep, ...]:
    return tuple(
        step for step in self.steps
        if step.id not in completed and all(dep in completed for dep in step.depends_on)
    )
```

**为什么返回多个**：无依赖的步骤（或依赖都满足的）可以并发跑——由调用方决定是
`asyncio.gather` 还是串行。

**`completed` 用 `frozenset`**：调用方传集合，SDK 内部用成员测试（O(1)）。

### 决策 4：`agent` 是可选的执行者提示

```python
PlanStep(id="review", description="审查", agent="reviewer")
```

**语义**：建议由哪个 Agent 执行。`None` = 当前 Agent。

**SDK 不校验这个名字存在**——那是编排层（`AgentRegistry`）的职责。

## 典型用法

```python
plan = Plan(steps=(
    PlanStep("read", "读 loop.py"),
    PlanStep("analyze", "分析异常处理", depends_on=("read",)),
    PlanStep("report", "出报告", depends_on=("analyze",)),
))

completed: set[str] = set()
while not plan.is_complete(frozenset(completed)):
    batch = plan.ready(frozenset(completed))
    if not batch:
        raise RuntimeError("plan has a dependency cycle")
    results = await asyncio.gather(*(run_step(s) for s in batch))
    completed.update(s.id for s in batch)
```

## 参考分析

| 框架 | 计划结构 | 借鉴点 | 差异 |
| --- | --- | --- | --- |
| **LangGraph** | 显式图（节点 + 边） | 依赖即边 | 它是执行引擎，我们只有数据 |
| **AutoGen** | `GroupChat` 发言顺序 | 顺序由 manager 决定 | 无显式依赖 |
| **Plan-and-Execute**（论文） | 计划列表 | 先规划后执行 | 无依赖图概念 |
| **Temporal / Airflow** | DAG | 依赖 + 可并行判定 | 它们是调度器，我们是给 Agent 用的轻量结构 |

**结论**：SDK 只提供「依赖图 + ready 判定」，执行与调度留给应用或编排层。

## 对应实现

> `src/sec/runtime/plan.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 15 | `class PlanStep` | 一个计划步骤。 |
| 25 | `class Plan` | 一组带依赖关系的步骤。 |

## 相关

- [[编排总览]]（多 Agent 协作的四种模式）
- [[runtime/loop]]（单个 step 由一次 `run()` 执行）
- [[orchestration/subagent]]（step 的执行者可以是子 Agent）
