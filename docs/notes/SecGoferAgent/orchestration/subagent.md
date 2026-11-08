---
tags: [orchestration, design, subagent]
所属模块: src/sec/orchestration/subagent.py
---

# 子代理（Subagent）

> 对应源码：`src/sec/orchestration/subagent.py`（🔨 P4 待实现）。

## 目标接口与代码讲解

以下为目标契约，不代表当前可调用：

```python
from dataclasses import dataclass
from typing import Literal

@dataclass(frozen=True, slots=True)
class SubagentInvocation:
    parent_run_id: str
    parent_action_id: str
    child_run_id: str
    target_agent_revision: str
    task: str

@dataclass(frozen=True, slots=True)
class SubagentOutcome:
    child_run_id: str
    status: Literal["succeeded", "failed", "cancelled", "waiting_approval"]
    output: str | None
    error_code: str | None
```

父动作先保存确定的 `child_run_id`，重放时读取同一子任务，而不是再创建一份。目标版本在启动前解析，子任务以独立历史执行；共享 store 可承载不同 session，隔离靠身份和状态边界，不靠强制复制数据库。

子任务预算受父级授权和剩余预算限制；配置 `read_only=True` 必须有能力约束，不能用一个标签掩盖子 Agent 的写工具。取消向子任务传播，已完成外部副作用不因取消而自动撤销。子任务待审批不是成功的空输出，应让父动作进入等待状态。

### 错误与验证

工具适配可将可预期任务失败转换为明确的 `is_error` 结果；身份错误、存储损坏和恢复冲突不能用 broad catch 转成普通文本。用量以子 run 为来源记账，父聚合去重，不重复计入父消息累计。

验证：父进程崩溃后不重复启动子任务、共享 store 下双子会话隔离、取消传播、审批等待与恢复、子预算耗尽、输出错误结构、跨 run 用量不重复。恢复契约见 [[runtime/运行总览]]。

## 职责（先看这个）

把 Agent 包装成**工具**（agent as tool）：主 agent 调用 → 子 agent 独立执行 → 返回结果。**控制权不转移**。

```python
researcher = Agent(name="researcher", instructions="研究市场数据", tools=(web_search,))

supervisor = Agent(
    name="supervisor",
    instructions="分派任务给专家并汇总",
    tools=[as_tool(researcher, settings=settings, read_only=True)],
)
```

### 执行语义

```
主 agent 调用 researcher(task="研究 X 市场")
  → 新建独立 session
  → await researcher.run(settings, task)
  → 返回 result.final.text 作为 ToolResultContent
  → 主 agent 继续（控制权没变，模型以为只是调了个工具）
```

## 核心抽象（重点代码 + 说明）

```python
def as_tool(
    agent: Agent,
    *,
    settings: Settings,
    name: str | None = None,             # 默认 agent.name
    description: str | None = None,      # 默认 agent.instructions 摘要
    read_only: bool = False,             # True → 并行 + 免审批
    progress: ProgressSink | None = None,  # 实时进度
    store: SessionStore | None = None,   # 默认 in_memory（隔离 + 无锁竞争）
) -> Tool: ...
```

## 关键决策（含方案对比）

### 决策 1：子 agent 用独立 session，store 可共享

| 方案 | 问题 |
| --- | --- |
| 共享 session | 子 agent 的历史污染主子对话；上下文爆炸 |
| 共享 store、独立 session/run | 可以隔离；数据库写并发由后端管理，不是必然乐观锁冲突 |
| 独立 in_memory store | 适合本地临时任务，不满足持久父子任务恢复 |

原先“每子任务独立 store”的倾向由目标替代：隔离历史与状态，但允许共享基础设施。平台恢复任务必须使用持久 store。

### 决策 2：子 agent 用独立 EventBus（独立 trace）

| 方案 | 结果 |
| --- | --- |
| 共享 bus | 子 agent 的 turn/span 混入父 trace 树，层级错乱 |
| **独立 bus** | 父只看到「工具调用」这一层；子内部通过 `progress` 转发 |

### 决策 3：`read_only` 必须显式暴露，默认 False

loop 的并行判定是 `tool.annotations.read_only`（`loop.py:428`），`ToolAnnotations.read_only` 默认 False。

| `as_tool` 默认 | 后果 |
| --- | --- |
| `read_only=False`（**选**） | 串行 + 需审批（保守、安全） |
| `read_only=True` | 并行 + 免审批（只对**纯分析型**专家安全） |

> 默认 False 是「默认安全」：专家内部可能有写操作。纯分析专家由调用方显式设 True 换取并行。

### 决策 4：失败返回 `is_error=True` 的工具结果

不抛异常——让模型看到错误并自行恢复（与普通工具一致）。

### 决策 5：用量不进父 `session_totals`

子 agent 独立 session，其 `usage` 记在子 session。跨 agent 汇总属后续「非消息用量 entry」范畴。

## 进度可见性

```python
async def on_progress(p: AgentProgress):
    print(f"[{p.agent}] {p.kind} {p.detail}")

tool = as_tool(researcher, settings=settings, progress=on_progress)
```

实现：子 `EventBus` + [[progress]] 的 `attach_progress` 转发。见 [[progress]]。

## 参考分析（只引开源框架）

| 框架 | 借鉴点 |
| --- | --- |
| **OpenAI Agents SDK** | Agent as tool：`agent.as_tool()`，返回子 agent 的最终输出 |
| **LangGraph** | 子图（subgraph）作为节点；状态隔离 + 结果合并 |
| **Microsoft Agent Framework** | Agent 节点可嵌在 Workflow 中，输入输出约定共享 |

## 相关

- [[agent]]（Agent 配置对象）
- [[handoff]]（控制权转移，与 subagent 语义不同）
- [[progress]]（子 agent 进度）
- [[编排总览]]（四种模式对照）
