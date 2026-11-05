---
tags: [agent, design, progress]
所属模块: src/sec/agent/progress.py
---

# 运行进度

> 对应源码：`src/sec/agent/progress.py`。

## 职责（先看这个）

给**应用层**提供「Agent 正在做什么」的实时视图。

```python
async def on_progress(p: AgentProgress):
    print(f"[{p.agent}] {p.kind} {p.detail}")

attach_progress(bus, agent="researcher", sink=on_progress)
await agent.run(settings, "研究 X 市场", bus=bus)
```

输出：

```
[researcher] start
[researcher] turn 1
[researcher] tool web_search
[researcher] message 找到 3 条关键数据（1250 tokens）
[researcher] end
```

## 核心抽象（重点代码 + 说明）

```python
@dataclass(frozen=True, slots=True)
class AgentProgress:
    agent: str              # Agent.name（handoff 后会变化）
    kind: str               # start / turn / tool / message / end
    detail: str = ""        # 消息摘要（截断 200 字）
    turn: int | None = None
    tool: str | None = None
    tokens: int | None = None
    timestamp: float = field(default_factory=time.time)

class ProgressSink(Protocol):
    async def emit(self, progress: AgentProgress) -> None: ...

def attach_progress(bus: EventBus, *, agent: str, sink: ProgressSink) -> None:
    """订阅关键事件 → 转成 AgentProgress。"""
```

### 事件映射

| 事件 | kind | 字段 |
| --- | --- | --- |
| `agent_start` | `start` | agent |
| `turn_start` | `turn` | turn |
| `tool_execution_start` | `tool` | tool |
| `message_end` | `message` | detail（文本摘要）+ tokens |
| `agent_end` | `end` | agent |

## 关键决策（含方案对比）

### 决策 1：只做转发，不新增打点

数据全部来自已有 hooks 事件——与 logging / metrics / tracing 同构（第四个消费者）。

| 方案 | 问题 |
| --- | --- |
| agent 内部显式 `sink.emit(...)` | 侵入 loop，每加一个进度点就改运行时 |
| **订阅事件转发** | 零侵入，新增事件自动可用 |

### 决策 2：`ProgressSink` 是应用层回调，不是「给模型看」

进度**不能**喂给模型——工具调用对父 agent 是原子操作（模型看到的是「工具执行中」，看不到子步骤）。

所以 `ProgressSink` 的消费者是 **UI / CLI / 日志**，不是 agent。

### 决策 3：subagent 与 handoff 用不同通道

| 模式 | 机制 | 原因 |
| --- | --- | --- |
| **subagent** | 子 `EventBus` + `attach_progress` 转发 | 子 agent 独立 bus（独立 trace），父看不到内部事件 |
| **handoff** | 同一 bus，事件带 `agent` 字段 | 控制权转移但仍在同一 session / 同一 bus |

```python
# subagent
tool = as_tool(researcher, settings=settings, progress=on_progress)

# handoff
attach_progress(bus, agent="dynamic", sink=on_progress)   # agent 名来自事件
```

### 决策 4：进度异常不影响运行

```python
try:
    await sink.emit(progress)
except Exception:
    get_logger(__name__).debug("progress sink failed", exc_info=True)
```

与 `on_call` 回调（[[calls]]）同策略：观测是旁路。

### 决策 5：默认不启用

`attach_progress` 需要显式调用。不开时零开销（没有任何订阅）。

## 与 tracing 的分工

| | progress | tracing |
| --- | --- | --- |
| 时机 | **实时**（事件发生即推） | **事后**（span 结束后成树） |
| 形态 | 事件流（线性） | 树（层级 + 耗时） |
| 用途 | 进度条 / 实时日志 | 性能分析 / 排查 |

两者互补：进度看「在做什么」，trace 看「时间花在哪」。

## 待实现（P4）

| 内容 | 状态 |
| --- | --- |
| `AgentProgress` / `ProgressSink` / `attach_progress` | ✅ 已实现 |
| `as_tool(..., progress=...)` 接入 | 🔨 随 subagent 实现 |
| handoff 场景的 agent 名切换 | 🔨 随 handoff 实现（loop 需记录当前 agent） |
| tracing 嵌套（子 trace 挂父） | ⏸ 后置 |

## 参考分析（只引开源框架）

| 框架 | 借鉴点 |
| --- | --- |
| **LangGraph** | `stream_mode="updates"` / `"custom"`：节点级进度流 |
| **AutoGen** | 消息流可见（每个 agent 的发言实时推送） |
| **CrewAI** | task 级进度回调 |
| **OpenAI Agents SDK** | 无独立进度 API，靠 tracing 事后查看 |

## 相关

- [[hooks]]（事件数据源）
- [[subagent]]（子 agent 进度转发）
- [[handoff]]（同一 bus 的 agent 切换）
- [[tracing]]（事后视角）
- [[运行总览]]（导航）
