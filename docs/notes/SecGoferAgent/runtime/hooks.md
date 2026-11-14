---
tags: [runtime, design, hooks]
所属模块: src/sec/runtime/hooks.py
status: implemented
---

# 事件总线（hooks）

> 对应源码：`src/sec/runtime/hooks.py`（589 行）
> 消费方：[[metrics]]、[[tracing]]、[[guardrails/guard]]、[[runtime/progress]]、[[attach]]

## 职责

**运行时唯一的横切机制**：循环在关键位置 `dispatch` 事件，任何观察者 `on` 订阅。

```
run_loop / runner / executor
    │ dispatch(event)
    ▼
EventBus ──┬── 观测（metrics / tracing / logging）
           ├── 护栏（validator 拦截 + 替换）
           ├── 审批（ToolCallApproval 挂起）
           └── 进度（attach_progress）
```

**设计原则**：

| 原则 | 含义 |
| --- | --- |
| **零打点** | 观测器不改业务代码，只订阅 |
| **不侵入** | 没有订阅者时，`dispatch` 是 no-op（`_handlers` 空 → 直接返回 None） |
| **可干预** | `actionable` 型事件可以返回 `Block` 或替换值 |

## 三个核心类型

### `Event` —— 24 个工厂方法 / 26 个事件类

```python
Event.agent_start()                    # notify：只通知，无返回值
Event.tool_call(...)                   # actionable：可返回 Block / 改写参数
Event.message_end(message=...)         # notify
```

分两类（源码里用注释分节）：

| 类型 | 数量 | 返回值语义 |
| --- | --- | --- |
| **notify** | 7 | 忽略返回值（观测、日志、计数） |
| **actionable** | 10 | `None` = 放行；`Block` = 拦截；其它 = 替换值 |

### `Block` —— 拦截决策

```python
@dataclass(frozen=True, slots=True)
class Block:
    reason: str = ""
    replacement: Any = None
    refrain: bool = False
```

| `refrain` | 语义 | 例子 |
| --- | --- | --- |
| `False`（默认） | 拦截**单条**，模型可重试 | 输出格式不合规 → reject |
| `True` | 停止整个 run | 检出提示注入 / 有毒内容 |

**为什么分两种**：格式错误该让模型改，安全问题必须立即停——同一个 `Block` 类型，
两种语义靠一个布尔区分，比两个异常类轻。

### `HookContext` —— handler 的运行时上下文

```python
@dataclass(frozen=True, slots=True)
class HookContext:
    session: Any = None      # 当前 Session（审批挂起时改状态）
    progress: Any = None     # 进度 sink（预留）
    cancel: Any = None       # 中断标志
    store: Any = None        # SessionStore（审批写库）
    trace_id: str | None = None   # 一次 run 的唯一标识
```

`trace_id` 在 `EventBus.__init__` 时自动生成（若未给），`set_context` 时保留旧的
——保证「同一个 bus 内的所有事件共享一个 trace」。

## `EventBus`

```python
class EventBus:
    def __init__(self, context: HookContext | None = None) -> None: ...
    def on(self, event_name: str, handler: Any = None) -> ...: ...   # 支持装饰器
    async def dispatch(self, event: Any) -> Any: ...
    def set_context(self, context: HookContext) -> None: ...
    @property
    def context(self) -> HookContext: ...
    # 观测器挂载点（E1 融合后的产物）
    metrics: Any = None
    tracing: Any = None
```

### `on()` 支持两种写法

```python
# ① 直接注册（返回 unsubscribe）
off = bus.on(Event.TURN_END, my_handler)

# ② 装饰器
@bus.on(Event.TOOL_CALL)
async def guard(event, context): ...
```

### `dispatch()` 的语义

```python
async def dispatch(self, event):
    handlers = self._handlers.get(event.type)
    if not handlers:
        return None                  # 无订阅者：零开销
    result = None
    for handler in handlers:
        out = await handler(event, self._context) if is_async(handler) else handler(event, self._context)
        if isinstance(out, Block):
            return out               # 立即短路：后面的 handler 不再执行
        if out is not None:
            result = out             # actionable：保留替换值
    return result
```

**两个细节**：

| 行为 | 为什么 |
| --- | --- |
| `Block` 短路 | 安全问题不该被后续 handler 覆盖 |
| 非 `Block` 的返回值**不短路** | 多个 handler 都想改参数时，最后一个生效 |

### `bind_run_session` / `_current_run_session`（session_id 自动注入）

多数事件工厂不传 `session_id`（20 多个工厂 + 几十个调用点，漏一个就丢 span），
`dispatch` 用 contextvar `_current_run_session` 在派发前自动补：

```python
_current_run_session: ContextVar[str] = ContextVar("current_run_session", default="")

@contextmanager
def bind_run_session(session_id: str):
    token = _current_run_session.set(session_id)
    try:
        yield
    finally:
        _current_run_session.reset(token)
```

`bind_run_session` 是 task-local：子 run（`as_tool`）嵌套时会覆盖父的、结束后恢复，
并行子 run 各看各的。**坑**：`agent_start` / `input` / `before_agent_start` 发生在
主循环的 `bind_run_session` 之前，不裹就会拿到空 session_id，和 `turn_start` /
`tool_*` 分到 recorder 的两个 state（见 [[runtime/runner]] 决策 6）。

## 事件清单（按阶段）

### 运行级（agent）

| 事件 | 类型 | 何时 |
| --- | --- | --- |
| `agent_start` | notify | 运行开始 |
| `agent_before_settle` | notify | 收尾前（写最终结果之前） |
| `agent_end` | notify | 运行结束 |

### turn 级

| 事件 | 类型 | 何时 |
| --- | --- | --- |
| `turn_start(turn=N)` | notify | 每轮开始 |
| `turn_end(stop_reason=...)` | notify | 每轮结束 |

### 输入 / 上下文（actionable）

| 事件 | 可做什么 |
| --- | --- |
| `input(...)` | 改写用户输入 |
| `before_agent_start(system_prompt=, tools=)` | 改写 system prompt / 工具集 |
| `context(messages=)` | 改写发给模型的视图（不改树） |

### 模型（provider）

| 事件 | 类型 | 何时 |
| --- | --- | --- |
| `before_provider_request(...)` | actionable | 请求前，可拦截（护栏） |
| `provider_stream(kind=, data=)` | notify | 流式增量（text / reasoning） |
| `message_start` / `message_end(message=)` | notify | 消息边界（**TTFT 挂这里**） |
| `model_call(record)` | notify | 一次 LLM 调用完成（含 usage） |

### 工具

| 事件 | 类型 | 可做什么 |
| --- | --- | --- |
| `tool_call(tool_use_id=, name=, arguments=, annotations=)` | actionable | **拦截或替换参数** |
| `tool_result(...)` | actionable | 改写工具结果 |
| `tool_execution_start` / `tool_execution_end(is_error=, result_preview=)` | notify | 执行边界（tracing span） |

**`tool_call` 是护栏的核心挂载点**：`ToolCallApproval` 在这里返回 `Block`
或替换 `arguments`（用户采纳了建议参数）。

### 检索

| 事件 | 类型 | 何时 |
| --- | --- | --- |
| `retrieve_started(query_hash=)` | notify | 门控通过、开始检索 |
| `retrieve_completed(status=, result_ids=, scores=, scopes=)` | notify | 检索完成 |

**query 只记 hash**：`query_hash` 而非原文，避免敏感问题进日志。

### 压缩

| 事件 | 类型 | 何时 |
| --- | --- | --- |
| `before_compact(messages=, tokens_before=, reason=)` | actionable | 压缩前，可拦截 |
| `after_compact(...)` | notify | 压缩完成 |
| `compact_failed(reason=)` | notify | 压缩失败（不中断 run） |

### 自定义 span

| 事件 | 用途 |
| --- | --- |
| `span_start(span_id=, name=, parent=, ...)` | 工具内部自己打点（同步工具也能用） |
| `span_end(...)` | 配对 |

## 关键决策

### 决策 1：一个总线，不是多个回调参数

| 方案 | 问题 |
| --- | --- |
| A. `run(on_tool=..., on_message=..., on_error=...)` | 参数爆炸；加一个观察点就要改签名 |
| **B. 单一 `EventBus`** | ✅ 零改签名；新观察点不改调用方 |

代价：`dispatch` 有字典查找开销（无订阅者时是 1 次 `dict.get`，可忽略）。

### 决策 2：`Block` 而不是抛异常

| 方案 | 问题 |
| --- | --- |
| A. 抛 `BlockedError` | 每层都要 `try/except`；控制流靠异常，难读 |
| **B. 返回 `Block`** | ✅ 显式返回值，调用方用 `isinstance(decision, Block)` 判断 |

现有代码里所有 actionable 型都是这个模式：

```python
decision = await bus.dispatch(Event.tool_call(...))
if isinstance(decision, Block):
    return Message.tool(id, f"[blocked] {decision.reason}", is_error=True)
arguments = tool_use.arguments if decision is None else decision
```

### 决策 3：观测器挂到 `EventBus` 字段（E1）

```python
bus.metrics   # MetricsRegistry | None
bus.tracing   # TraceRecorder | None
```

经由 `attach(bus)` 一次性装配。**为什么不做成 `Observers` 包装对象**：那会引入新概念，
而 `bus` 已经在所有地方传递。

### 决策 4：`trace_id` 由 bus 生成，不是 run 参数

```python
if ctx.trace_id is None:
    ctx = replace(ctx, trace_id=new_trace_id())
```

**为什么**：`trace_id` 是「一次运行的标识」，而 `run()` 可能被调多次（各自一个 bus）。
放在 bus 上，`set_context` 时还能保留——同一个 bus 内的所有事件天然共享。

## 参考分析

| 框架 | 事件机制 | 借鉴点 | 差异 |
| --- | --- | --- | --- |
| **pi** | extension events（`before_provider_request` / `tool_call`） | 事件名与语义（我们大量对齐） | 它的 extension 能注册工具，我们只有事件 |
| **Claude Code** | hooks（PreToolUse / PostToolUse） | 审批式拦截 | 它的 hook 是子进程，我们是 in-process 函数 |
| **LangChain** | CallbackHandler | 统一回调 | 它是「观察」，无「拦截」能力 |
| **Guardrails AI** | validator 链 | `on_fail` 分级 | 它只有护栏，我们是通用总线 + 护栏订阅 |

**结论**：**单一总线 + `Block` 返回值** 同时满足「观察」和「干预」，
比「观察用回调、干预用异常」的两套机制更统一。

## 对应实现

> `src/sec/runtime/hooks.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 32 | `def bind_current_tool` | 标记「当前正在执行哪个工具」，供工具内的 span() 挂到工具 span 下。 |
| 41 | `def current_tool` | — |
| 46 | `class Block` | 干预决策：拦截。可携带替代结果。 |
| 59 | `class HookContext` | handler 运行时上下文（最小必要注入，后续可扩展 ui / executeTool 等）。 |
| 73 | `class AgentStartEvent` | — |
| 79 | `class TurnStartEvent` | 进入外层用户 turn；turn 为本次 run 内的序号。 |
| 88 | `class ProviderStreamEvent` | — |
| 96 | `class MessageStartEvent` | — |
| 103 | `class ToolExecutionStartEvent` | — |
| 112 | `class ToolExecutionEndEvent` | — |
| 122 | `class AgentEndEvent` | — |
| 128 | `class AfterCompactEvent` | — |
| 137 | `class CompactFailedEvent` | — |
| 145 | `class RetrieveStartedEvent` | — |
| … | 另有 17 个 | 见源码 |

## 相关

- [[runtime/loop]]（谁 dispatch 这些事件）
- [[metrics]] / [[tracing]]（观测消费者）
- [[guardrails/guard]]（拦截消费者）
- [[runtime/progress]]（进度消费者）
- [[attach]]（一行装配观测）
