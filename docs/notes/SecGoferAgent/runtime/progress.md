---
tags: [runtime, design, progress]
所属模块: src/sec/runtime/progress.py
status: implemented
---

# 运行进度（progress）

> 对应源码：`src/sec/runtime/progress.py`（82 行）
> 数据来源：[[runtime/hooks]] 的 5 个事件

## 职责

把事件转成**人能看的进度**（UI / CLI / SSE）。

```python
attach_progress(bus, agent="reviewer", sink=my_sink)
# → sink.emit(AgentProgress(agent="reviewer", kind="turn", turn=1))
# → sink.emit(AgentProgress(agent="reviewer", kind="tool", tool="read"))
# → sink.emit(AgentProgress(agent="reviewer", kind="message", detail="...", tokens=118))
```

**只做转发，不新增打点**——数据全部来自已有事件。

## 核心抽象

```python
@dataclass(frozen=True, slots=True)
class AgentProgress:
    agent: str                # Agent.name（handoff 后会变化）
    kind: str                 # start / turn / tool / message / end
    detail: str = ""          # 消息文本前 200 字
    turn: int | None = None
    tool: str | None = None
    tokens: int | None = None
    timestamp: float = field(default_factory=time.time)

class ProgressSink(Protocol):
    async def emit(self, progress: AgentProgress) -> None: ...

def attach_progress(bus: EventBus, *, agent: str, sink: ProgressSink) -> None: ...
```

## 5 个事件 → 5 种进度

| 事件 | 产出 `kind` | 携带 |
| --- | --- | --- |
| `AGENT_START` | `start` | — |
| `TURN_START` | `turn` | `turn` |
| `TOOL_EXECUTION_START` | `tool` | `tool`（工具名） |
| `MESSAGE_END` | `message` | `detail`（前 200 字）+ `tokens` |
| `AGENT_END` | `end` | — |

**为什么不监听 `provider_stream`**：那是 token 级增量（每秒几十次），
推给 UI 会把通道打满。`message_end` 是「一段完整输出」，这个粒度对人有用。

## 关键决策

### 决策 1：`agent` 是 `attach_progress` 的参数，不是从事件读

```python
attach_progress(bus, agent=reviewer.name, sink=sink)
```

| 方案 | 问题 |
| --- | --- |
| A. 从 `event` 读 agent 名 | 事件里没有（`turn_start` 只有 `turn`） |
| **B. 装配时传入** | ✅ 零改事件；每个 bus 一个 agent 名 |

**这暗示**：多 Agent 场景（handoff / subagent）应该**各自一个 bus** 或**各自 attach 一次**。

### 决策 2：sink 异常被吞掉

```python
async def _emit(progress):
    try:
        await sink.emit(progress)
    except Exception:
        get_logger(__name__).debug("progress sink failed", exc_info=True)
```

**为什么**：进度展示是**辅助功能**。UI 的 WebSocket 断了不该让 Agent 挂掉。

对比：`metrics` / `tracing` 的消费者同样吞异常（观测不影响主流程），
而 `guardrails` 的 `Block` 必须影响主流程——**这是「观测」与「干预」的分界**。

### 决策 3：只推 5 种 kind，不做嵌套状态

```python
kind: str   # start / turn / tool / message / end
```

**没有**：
- `step`（内层的模型调用次数）→ 太细，前端不需要
- `compact`（压缩发生）→ 用 `metrics.sec.context.compactions` 看
- `retrieve`（检索）→ 用 tracing 看

**判据**：UI 上真的会显示的东西才推。

### 决策 4：不持久化

`AgentProgress` 是**瞬时视图**，不落库。

| 落库的 | 用途 |
| --- | --- |
| `session` 树（消息） | 续跑、审计 |
| `result.model_calls` | 成本分析 |
| **不落库**：`AgentProgress` | 只给「现在在干嘛」用 |

**为什么**：进度是「派生视图」，落库会产生第二份真相；
重启后从 `session` 树重新推导即可（当前 turn / 最后一条消息 / 是否结束）。

## 典型用法

```python
class SseSink:
    """推给前端的 SSE。"""
    def __init__(self, queue: asyncio.Queue):
        self._q = queue

    async def emit(self, progress: AgentProgress) -> None:
        await self._q.put({
            "agent": progress.agent,
            "kind": progress.kind,
            "detail": progress.detail,
            "turn": progress.turn,
            "tool": progress.tool,
        })


class Printer:
    """CLI 单行输出。"""
    async def emit(self, progress: AgentProgress) -> None:
        if progress.kind == "tool":
            print(f"  → {progress.tool}")
        elif progress.kind == "message":
            print(f"  {progress.detail}")
```

## 参考分析

| 框架 | 进度机制 | 借鉴点 | 差异 |
| --- | --- | --- | --- |
| **OpenAI Agents SDK** | 事件流（`RunItemStreamEvent`） | 细到 item 级 | 它的事件粒度更细（每个 tool call 一条） |
| **Claude Code** | TUI 实时渲染 | 工具调用显示为「读文件 / 搜索」 | 它直接渲染，无 sink 抽象 |
| **LangChain** | `astream_events` | 统一事件流 | 粒度到 token |
| **pi** | TUI + extension events | 复用事件总线 | 无独立 progress 模块 |

**结论**：`progress` 是「事件总线的一个消费者」，不是独立机制——
这防止了「观测有两套打点」。

## 对应实现

> `src/sec/runtime/progress.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 21 | `class AgentProgress` | 一条进度快照。 |
| 33 | `class ProgressSink` | 进度消费者（UI / CLI / 日志）。 |
| 39 | `def attach_progress` | 把 bus 上的关键事件转成 AgentProgress 推给 sink（观测失败不影响运行）。 |

## 相关

- [[runtime/hooks]]（事件来源）
- [[metrics]]（另一个消费者：跨 run 聚合）
- [[tracing]]（另一个消费者：单次时间线）
- [[编排总览]]（多 Agent 的进度可见性）
