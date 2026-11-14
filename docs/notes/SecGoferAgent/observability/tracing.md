---
tags: [observability, design, tracing]
所属模块: src/sec/observability/tracing.py
---

# 调用链追踪

> 对应源码：`src/sec/observability/tracing.py`。

## 职责（先看这个）

**事件消费者**：把成对的 start/end 事件翻译成 span 树，回答「**这一次** run 的时间去哪了」。

```python
from sec import EventBus, attach

bus = EventBus()
attach(bus)                           # 一行挂上 metrics + tracing
await run(..., bus=bus)

print(bus.tracing.render_tree())
```

输出：

```
trace (3217ms)
└── run  3217ms
    └── turn #1  3217ms  stop=stop
        ├── chat (deepseek-v4-pro)  1475ms  in=922 out=55
        ├── ls  2ms  ok
        └── chat (deepseek-v4-pro)  1738ms  in=1044 out=99
```

## 与 metrics 的分工

| | metrics | tracing |
| --- | --- | --- |
| 看什么 | **聚合**（100 次调用的 p50） | **单次**（这一次的时间线） |
| 回答 | 「LLM 平均 2 秒」 | 「这次：LLM 1.5s → 工具 2ms → LLM 1.7s」 |
| 类比 | 体检统计报告 | 单次就诊记录 |

## 核心抽象（重点代码 + 说明）

```python
@dataclass(frozen=True, slots=True)
class Span:
    name: str
    kind: str            # run / turn / llm / tool / retrieve / custom
    start_ms: float      # 相对 trace 起点的偏移
    duration_ms: float
    status: str = "ok"
    attrs: dict[str, Any] = field(default_factory=dict)
    children: tuple[Span, ...] = ()

class TraceRecorder:
    def __init__(self, *, capture_args: bool = True, max_arg_chars: int = 200): ...

    @property
    def span(self) -> Span | None: ...      # 根（run）
    def render_tree(self) -> str: ...
    def handle(self, event: Any) -> None: ...   # 状态机入口

def _attach_tracing(bus: EventBus, recorder: TraceRecorder) -> None: ...
# 用户入口：`attach(bus, tracing=recorder)`（见 [[metrics]] 的 attach 统一挂载）
```

### 事件 → span 映射（全部是已有事件，零新增打点）

| 事件 | 动作 | span |
| --- | --- | --- |
| `agent_start` | 开根 | `run` |
| `turn_start` | 关上一个 turn，开新 turn | `turn #N` |
| `model_call` | 直接建叶子（`start = timestamp - latency`），**工具内调用时挂到该 tool 下** | `llm` |
| `tool_execution_start/end` | `tool_use_id` 配对；**记录入参**（脱敏 + 截断） | `tool` |
| `retrieve_started/completed` | 用事件自带 `latency` | `retrieve` |
| `span_start` / `span_end` | 用户自定义（`span_id` 配对 + `parent_id` 挂载） | `custom` |
| `turn_end` / `agent_end` | 关 span | — |

**关键**：叶子 span 的耗时都是**现成的**——`model_call.latency_ms`、`retrieve_completed.latency`，不需要计时器。

### 工具入参：默认记录，三层保护

```
└── lookup({"key": "A123", "api_key": "sk-live-xxx"})  12ms  ok
```

| 保护 | 参数/行为 |
| --- | --- |
| 默认 | **原样记录**（不脱敏、不截断）—— trace 是调试工具，遮蔽会破坏复现 |
| 关闭 | `TraceRecorder(capture_args=False)`（敏感场景） |
| 脱敏 | `TraceRecorder(redact=True)`（需要把 trace 外传/落盘时） |
| 截断 | `TraceRecorder(max_arg_chars=200)`（超大 payload） |

用途：**问题复现**（看到入参才知道当时传了什么）。trace 默认只在内存，不落盘。

### 复现信息一览（tracing 记录什么）

| span | 记录的信息 | 用于排查 |
| --- | --- | --- |
| `run` / `turn` | 耗时、`stop_reason` | 整体/单轮耗时、为什么停 |
| `llm` | provider、model、in/out tokens、**attempts**、latency | 模型慢 / 429 重试 / 成本 |
| **`tool`** | 名称、**完整入参**、耗时、状态、**结果或错误摘要** | 参数对不对 / 为什么失败 |
| `retrieve` | source、命中数、**top_score**、状态 | 检索质量（分数低 → 召回差） |
| **`compact`** | **压缩前后 token** | 上下文为何被压缩、压缩效果 |
| `custom` | 名称、自定义 attrs、耗时 | 业务内部哪一段慢 |

真实输出：

```text
trace (0ms)
└── run  0ms
    └── turn #1  0ms  stop=stop
        ├── chat (deepseek-v4-pro)  2100ms  in=1200 out=300  attempts=3
        ├── retrieve memory  45ms  2 hits  top=0.92  ok
        ├── bash({"command": "cat missing.txt"})  0ms  error: cat: missing.txt: No such file or directory
        └── compact  12000 → 3200 tokens
```

## 关键决策（含方案对比）

### 决策 1：消费者状态机，而非 contextvar span 栈

| 方案 | 打点 | 成本 | 能力 |
| --- | --- | --- | --- |
| **消费者状态机（选）** | 零 | ~200 行 | run/turn/llm/tool/retrieve/custom |
| contextvar span 栈 + loop 打点 | 改 loop 多处 | ~300 行 | 同 + 任意 step span |
| OTel SDK 接入 | 依赖 + 导出 | 高 | 完整生态 |

选状态机：与 logging / metrics 完全同构（第三个事件消费者），不改 loop、不改 runner。

### 决策 2：不实现 step span

「step span」（把一次 LLM + 工具归为一组）需要 loop 配合加边界事件。

现在 **run → turn → 叶子** 三层已能回答「时间去哪了」：

```
turn #1
├── chat 1.5s
├── ls 2ms
└── chat 1.7s      ← 不需要 step 分组，顺序已清晰传达
```

### 决策 3：`span()` 支持三种用法（显式 / 自动 / 降级）

```python
# ① 异步工具：async with
async with span("fetch_profile", case_id="A1"):
    ...

# ② 同步工具：with（同一个 API，两个协议）
with span("read_source", target=path):
    ...

# ③ 显式指定 bus（run 外）
with span("warmup", bus=bus):
    ...

# ④ 降级：既无 bus 也不在 run 内 → 静默 no-op
with span("orphan"):
    ...
```

**实现**：`span()` 返回 `_Span` 对象，同时实现 `__enter__/__exit__`（同步）和 `__aenter__/__aexit__`（异步）。
同步路径通过 `bind_bus` 时保存的事件循环引用，用 `run_coroutine_threadsafe` 把 dispatch 投递回主循环（实测不死锁）。

**为什么支持自动发现**：`span()` 在工具函数内部最有用（框架看不见工具内部），但工具只接收模型参数，拿不到 bus。

对标 LangGraph 的 `get_stream_writer()`：业务代码里零参数获取输出通道。

### 决策 4：`bus` 用 contextvar 绑定（`bind_bus`）

```python
# runner.py
with bind_bus(bus):
    messages = await run_loop(...)
```

```python
# tracing.py
_CURRENT_BUS: ContextVar[EventBus | None] = ContextVar("sec_current_bus", default=None)

@contextmanager
def bind_bus(bus: EventBus) -> Iterator[None]: ...

def current_bus() -> EventBus | None: ...
```

| 方案 | 问题 |
| --- | --- |
| 工具签名加 `context` 参数（框架注入） | 要改 `LocalExecutor` + schema 生成要排除该参数 |
| 闭包/全局变量 | 工具不再可复用；测试和并发下易错 |
| **contextvar 绑定** | 协程隔离、零签名改动；同步工具需 `copy_context`（已处理） |

### 决策 5：span 的 parent 三级解析

```python
parent_id = (
    stack[-1]              # ① 嵌套的自定义 span
    if stack
    else current_tool()    # ② 当前正在执行的工具（loop 设置）
)
```

`loop` 在工具执行前绑定 `bind_current_tool(tool_use.id)`，因此工具内的 span **和工具内发生的 llm 调用**都自动挂到工具 span 下：

```
turn #1
└── check_aml  73ms  ok          ← tool span
    ├── fetch_profile  51ms      ← 工具内 span（自动挂到 check_aml）
    └── chat (model)   900ms     ← 工具内调 LLM，也挂在这里
    └── rule_engine    21ms
```

recorder 侧收到 `parent_id` 时依次查自定义 span 表、工具 span 表：

```python
parent = self._custom.get(event.parent_id) or self._tools.get(event.parent_id)
```

### 决策 6：同步工具的 contextvar 传播

同步工具跑在 `asyncio.to_thread`，**contextvar 不会自动跨线程**：

```python
# tools/tool.py LocalExecutor.run
ctx = contextvars.copy_context()
result = await asyncio.to_thread(ctx.run, functools.partial(self._function, **arguments))
```

不这么做，同步工具内的 `span()` 会因 `current_bus()` 为 `None` 而静默失效（不报错，但没数据——更难排查）。

### 决策 7：`span_start/span_end` 不进日志白名单

用户可能在热路径打点，进日志会刷屏。tracing 消费即可。

### 决策 8：按 `session_id` 分 run 状态（`_state`）

`TraceRecorder._runs` 是 `session_id → _RunState`，`session_id` 由
`EventBus.dispatch` 在派发前从 `_current_run_session` 自动补（见
[[runtime/hooks]]）。子 run（`as_tool`）是独立 session，天然隔离。

**坑**：`agent_start` 若在 `bind_run_session` 之外 dispatch（空 session_id），
会和 `turn_start` / `tool_*`（带 session.id）分到两个 state，后者 `root is None`
被丢弃 → trace 只剩 run 一个 span（见 [[runtime/runner]] 决策 6）。

### 决策 9：`run_starts()` —— 每根 run 自己的 `trace_start`

`freeze_all()` 里每个 `Span.start_ms` 都是相对**它自己那根 run** 的
`trace_start`（子 run 的 `agent_start` 时间）。落库转绝对时间时必须按 span
所属的 run 取各自基准——不能全用主 run 的 `started_at`，否则子 run 的 span
全被平移到主 run 起点（实测：子 run 的 `run` span 落在 off=0，而它的父
`agent:*` 在 off≈8s，时间线关系错位）。`run_starts()` 暴露
`session_id → trace_start`，`trace_store._flatten_entities` 给每个 span 打
`run_key`，`_write` 按 `run_key` 取各自基准。

### 决策 10：`_add` 挂到最内层自定义 span 下（`span()` 内部发生的 llm）

`TraceRecorder._add` 决定 llm / retrieve span 挂哪：之前只认
`current_tool() > turn > root`。但 maintenance 阶段（`span("maintenance ·
procedural")`）里发生的 `model_call`（`procedural.extract`）既不在工具里、也不在
turn 里，就被回落到 `root` —— 变成 maintenance span 的**兄弟**，树和时间线都对
不上（实测：maintenance span 的末端顶到 timeline 结尾，`procedural.extract` 却
排在它后面）。

修复：`_add` 里先看 `_CUSTOM_STACK`（`span()` 的 contextvar 栈）的最内层
span，优先级 `自定义 span > 当前工具 > turn > root`。回归测试：
`tests/test_trace_custom_span_nesting.py`。

### 决策 11：turn 的用户输入与 steer 要有结构化落点

之前只有根 run 的 `attrs.input`（来自 `agent_start.task`）有落点：follow-up
（turn #2 的 prompt）和 steer（turn 中途注入）都只在 LLM prompt 里顺带出现，
trace 里找不到（实测：session 三次用户输入，只看到第一个）。

修复：
- `turn_start` 事件带上 `input`（= 本轮 `turn_prompt`），recorder 写进 turn span
  的 `attrs.input` → follow-up 有着落。
- 新增 `turn_steering` 事件（loop 里 `_drain(user_messages)` 拿到 steer 时派发），
  recorder 追加到当前 turn span 的 `attrs.steering` 列表 → steer 有着落。

回归测试：`tests/test_trace_user_inputs.py`。

## 使用方式速查

| 场景 | 写法 |
| --- | --- |
| run 内（含工具） | `async with span("name", **attrs): ...` |
| run 外 | `async with span("name", bus=bus, **attrs): ...` |
| 无 bus（降级） | `async with span("name"): ...` → no-op |
| 嵌套 | 内层自动挂到外层 |
| 工具内 | 自动挂到当前工具 span 下 |

`span()` 参数：

```python
async def span(
    name: str,
    *,
    bus: EventBus | None = None,   # 缺省用 current_bus()
    **attrs: Any,                  # 任意业务属性（进 Span.attrs）
) -> AsyncIterator[str | None]: ...   # yield span_id（无 bus 时 yield None）d；降级时 None
```

## 未来演进

| 阶段 | 内容 |
| --- | --- |
| P2-9 | span 树映射 OTel（补 `traceparent` / `gen_ai.*` attributes） |
| P2-10 | 事件落盘 → 从 session 回放 trace（`span()` 的 `parent_id` 已就绪） |
| 后置 | step span（需要 loop 配合） |

## 参考分析（只引开源框架）

| 框架 | 借鉴点 |
| --- | --- |
| **OTel** | span = name + start/end + attributes + parent；trace/span id 规范 |
| **LangSmith / Langfuse** | run/generation 树 + 层级渲染 |
| **OpenAI Agents SDK** | `trace()` / `span()` 用户 API + `trace_include_sensitive_data` |
| **sleuth** | 观测数据随消息落盘，可回放（P2-10 目标） |

## 对应实现

> `src/sec/observability/tracing.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 30 | `class Span` | 一个时间区间（trace 树节点）。 |
| 65 | `class TraceRecorder` | 事件对配对器：start/end 事件 → span 树（单 recorder 对应一次 run）。 |
| 343 | `def bind_bus` | 把 bus 绑定到当前协程上下文（runner 在 run 内调用）。 |
| 362 | `def current_bus` | 当前 run 的 bus（不在 run 内时为 None）。 |
| 442 | `def span` | 给业务代码打点（显式 bus 或当前 run 的 bus）。 |

## 相关

- [[hooks]]（事件数据源：`span_start`/`span_end`）
- [[metrics]]（另一个事件消费者，聚合视角）
- [[logging]]（第三个消费者）
- [[id]]（`new_span_id` = uuid4[:16]）
- [[观测总览]]（导航）
