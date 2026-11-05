---
tags: [agent, design, hooks]
所属模块: src/sec/agent/hooks.py
---

# Hook 设计（统一事件系统）

> 对应源码：`src/sec/agent/hooks.py`

## 职责（先看这个）

**hook = 在 Agent 运行的关键节点「挂一段你自己的逻辑」**。比如「每次调用工具前做个审批」「每次模型输出后记个日志」。

最小示例，10 秒看懂：

```python
@bus.on(Event.TOOL_CALL)          # 订阅「工具调用」事件
def approve(event, ctx):
    if event.name == "bash":       # 危险工具要审批
        return Block(reason="需人工确认")   # 拦截
```

就这么简单：**`on` 订阅，`dispatch` 广播，handler 收事件、返回决策**。

## 核心抽象（重点代码 + 说明）

### 1. 事件对象：`type` + 数据

事件对象回答「**发生了什么**」（`type` 字段，固定）和「**这件事的细节**」（数据字段）：

```python
@dataclass(frozen=True, slots=True)
class ToolCallEvent:
    type: Literal["tool_call"] = field(default="tool_call", init=False)  # 名，固定
    tool_use_id: str      # 数据：哪个调用
    name: str             # 数据：工具名
    arguments: dict       # 数据：参数
    timestamp: float = field(default_factory=time.time)  # 时间戳（tracing 算耗时）
```

`type` 用 `Literal` 固定，和 [[message]] 的 `role` 一个思路——**类型层面杜绝「名和数据错配」**。

每个事件对象带 `timestamp`（自动填充）——为将来 tracing 算「耗时」预留（如 `ToolExecutionEnd.timestamp - ToolExecutionStart.timestamp`）。现在不加，将来加可观测性就要改所有事件结构。

### 1.1 TTFT / TTFR（`MessageEndEvent`）

`MessageEndEvent` 额外携带两个延迟字段：

| 字段 | 含义 | 采集 |
| --- | --- | --- |
| `ttft_ms` | 首个 `TextDelta` 延迟（用户可见 token） | loop 用 `time.monotonic()` 算差值 |
| `ttfr_ms` | 首个 `ReasoningDelta` 延迟（思维链首 token） | 同上 |

- **用 monotonic 算、存毫秒**：避免 wall clock 跳变影响差值。
- **同时写 `message.metadata`**：`ttft_ms`/`ttfr_ms` 随消息落盘（可回放）。
- **为什么放 `message_end` 而非 `message_start`**：TTFT 是「调用结果」不是「请求输入」，且 `message_end` 是唯一必然发生的终态事件（流式中断/空响应时仍可表达 `None`）。

### 2. Event 门面：统一入口

`Event` 门面统一管理「事件名常量」和「工厂方法」，类似 `Message.system`：

```python
Event.TOOL_CALL                                    # 常量 "tool_call"（订阅用）
Event.tool_call(tool_use_id=..., name=..., ...)     # 工厂 → ToolCallEvent（派发用）
```

**21 个事件** = 11 个通知型（只读）+ 10 个干预型（handler 能返回决策）。

压缩相关三个事件（对齐 pi 的 compaction 事件生命周期）：

| 事件 | 类型 | 能力 |
| --- | --- | --- |
| `session_before_compact` | 干预型 | 可 Block 取消 / 自定义摘要 |
| `session_after_compact` | 通知型 | 携带压缩前/后 token 数（可观测） |
| `session_compact_failed` | 通知型 | 携带失败原因（telemetry 配对） |

### 3. EventBus：on 订阅 / dispatch 派发

```python
class EventBus:
    def on(self, event_name, handler): ...      # 订阅：外部注册 handler
    async def dispatch(self, event): ...        # 派发：从 event.type 取事件名，广播
```

**关键理解**：`dispatch` 是 **loop/runner 内部预留的插槽**（运行到关键节点就广播），`on` 是**外部订阅注册**（挂 handler 监听）。这对应 pi 的机制。

### 4. 决策：Block 与替换

handler 的返回值就是「决策」：

| 返回 | 含义 |
| --- | --- |
| `Block(reason, replacement=None)` | 拦截（短路，后续 handler 不再执行），可带替代结果 |
| 非 None 值 | 替换（末位获胜） |
| `None` | 放行 |

### 5. HookContext：handler 的运行时上下文

handler 签名 `handler(event, ctx)`，`ctx` 是最小必要注入：

```python
@dataclass(frozen=True, slots=True)
class HookContext:
    session: Any = None     # 会话（后续审批/查询用）
    progress: Any = None    # 进度上报
    cancel: Any = None      # 取消信号
    trace_id: str | None = None  # 一次 run 的唯一标识（tracing 关联 span）
    # 后续扩展：ui、executeTool（对齐 pi 的 ExtensionContext）
```

`trace_id` 由 EventBus 构造时自动生成，贯穿一次 run 的所有事件——将来 tracing 靠它把多次 turn、多次工具调用串成一个 trace，不用改事件结构。

## 关键决策

### 决策 1：统一事件系统，而非观察/干预分离

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. 观察/干预分离 | 事件流 + Hooks 对象两套 | 各司其职 | 两套机制，概念重复 | 中 |
| B. 统一事件系统 | 一个总线，事件自声明能力 | 一套机制 | 事件需声明能力 | 高 |

**选择 B**。观察和干预是「同一个事件，能力不同」，不是两套东西。

### 决策 2：事件对象 + 门面，而非分散的常量和数据

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. 名和数据分散 | 字符串常量 + dataclass 分开 | 简单 | 名和数据错配风险 | 低 |
| B. 事件对象 + 门面 | 对象自带 type + Event 工厂 | 统一管理，类似 Message | 多一个门面 | 高 |

**选择 B**。`type` 用 `Literal` 固定，门面保证「构造即正确」。

### 决策 3：handler 签名 (event, ctx)

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. handler(data) | 只收数据 | 简单 | 后续需 ctx 时破坏性变更 | 低 |
| B. handler(event, ctx) | 收事件对象 + 上下文 | 可扩展 | 多一个参数 | 高 |

**选择 B**。现在定下签名，后续加 `ui`/`executeTool` 不改接口。

## 参考分析（开源框架）

| 框架 | hook 机制 | 借鉴点 |
| --- | --- | --- |
| **pi**（开源，github.com/earendil-works/pi） | 统一 `pi.on(event, handler)`，41 个事件自声明能力（notify / transform / block / decision） | 事件自声明能力、字符串事件名、`(event, ctx)` 签名 |
| **LangChain** | Callback 体系（`on_llm_start` / `on_tool_start`） | 观察型 hook 的成熟范例 |
| **OpenAI Agents SDK** | Agent hooks（`before_model` / `after_tool` 等） | 干预型 hook 的钩子点命名 |

本设计以 **pi** 为主要参考：事件自声明能力、`(event, ctx)`、字符串事件名一一对齐。

## 事件时序全景（pi 41 事件 + 检索 2 事件，标本 SDK 是否采用）

> 列说明：**Pi** = pi 的事件能力标记（✏️ 可干预 / 空 通知 / — pi 无此事件）；**Sec** = 本 SDK 采用状态（✓ 已采用 / — 未采用/后置）。

### 阶段 1：加载与信任

| # | 事件 | 类型 | 功能 | Pi | Sec |
| --- | --- | --- | --- | --- | --- |
| 1 | `project_trust` | 加载/信任 | 项目信任决策 | ✏️ | — |
| 2 | `resources_discover` | 加载/资源 | 资源发现 | ✏️ | — |

### 阶段 2：会话生命周期

| # | 事件 | 类型 | 功能 | Pi | Sec |
| --- | --- | --- | --- | --- | --- |
| 3 | `session_start` | 会话 | 会话启动 | | — |
| 4 | `session_info_changed` | 会话 | 会话信息变化 | | — |
| 5 | `session_before_switch` | 会话 | 切换会话前 | ✏️ | — |
| 6 | `session_before_fork` | 会话 | fork 前 | ✏️ | — |
| 7 | `session_before_tree` | 会话 | 树导航前 | ✏️ | — |
| 8 | `session_tree` | 会话 | 树导航完成 | | — |
| 9 | `session_before_compact` | 会话 | 压缩前 | ✏️ | ✓ |
| 10 | `session_compact` | 会话 | 压缩完成 | | ✓（命名 `session_after_compact`） |
| 11 | `session_compact_failed` | 会话 | 压缩失败 | | ✓ |
| 12 | `mcp_servers_change` | 会话 | MCP server 增减 | | — |
| 13 | `session_shutdown` | 会话 | 会话关闭 | | — |

### 阶段 3：run 输入与启动

| # | 事件 | 类型 | 功能 | Pi | Sec |
| --- | --- | --- | --- | --- | --- |
| 14 | `input` | 输入 | 用户输入（可改） | ✏️ | ✓ |
| 15 | `before_agent_start` | agent | 运行前（可改 prompt/tools） | ✏️ | ✓ |
| 16 | `agent_start` | agent | 运行开始 | | ✓ |

### 阶段 4：turn 循环（模型调用 + 检索）

| # | 事件 | 类型 | 功能 | Pi | Sec |
| --- | --- | --- | --- | --- | --- |
| 17 | `turn_start` | turn | turn 开始 | | ✓ |
| 18 | `context` | 上下文 | 转换消息 | ✏️ | ✓ |
| 19 | `context_with_system` | 上下文 | 完整 transcript | ✏️ | — |
| 20 | `model_select` | 模型 | 模型选择 | | — |
| 21 | `thinking_level_select` | 模型 | 思考级别选择 | | — |
| 22 | `before_provider_request` | provider | 请求前（可改） | ✏️ | ✓ |
| 23 | `before_provider_headers` | provider | 请求 headers（只读） | | — |
| 24 | `provider_stream_event` | provider | 流式事件（只读） | | ✓ |
| 25 | `after_provider_response` | provider | 响应后 | | — |
| 26 | `message_start` | message | 消息开始 | | ✓ |
| 27 | `message_update` | message | 消息更新 | | — |
| 28 | `message_end` | message | 消息结束（可替换） | ✏️ | ✓ |
| 29 | `retrieve_started` | 检索 | 检索开始（source / query_hash / filters / corpus_version） | — | ✓ P3-2 |
| 30 | `retrieve_completed` | 检索 | 检索完成（result_ids / scores / latency / result_count / scopes） | — | ✓ P3-2 |
| 31 | `model_call` | 计量 | 一次 LLM 调用（kind / provider / model / usage / latency_ms） | — | ✓ P0-4 |

> **调用计量事件**：`model_call` 由 provider 的 `on_call` 回调触发，主对话（`chat`）与辅助调用（`context.summarize` / `memory.extract` / …）统一走这一条，见 [[calls]] 与 [[metering]]。
>
> **检索事件链（每 turn 前，memory 传入时）**：一次检索 = `started → completed`。`source` 区分记忆/知识（默认 memory）；记 ID / 哈希 / 摘要，不复制全文；query 只存 `query_hash`（脱敏）；`completed.scopes` 记录本次归属范围（多租户审计：可复核「谁查了谁的数据」）。
>
> 后置：`evidence.selected`（证据选择）+ `answer.completed`（引用追踪）。
>
> **写入事件（P4 后置，与事件持久化一起落地）**：`memory.candidate_extracted` / `memory.write_succeeded` / `memory.superseded` / `memory.deleted`（见 [[consolidation]] 可观测性）。

### 阶段 5：工具执行

| # | 事件 | 类型 | 功能 | Pi | Sec |
| --- | --- | --- | --- | --- | --- |
| 32 | `tool_call` | 工具 | 工具调用（可 block/改） | ✏️ | ✓ |
| 33 | `tool_execution_start` | 工具 | 执行开始 | | ✓ |
| 34 | `tool_execution_update` | 工具 | 执行更新 | | — |
| 35 | `tool_execution_end` | 工具 | 执行结束 | | ✓ |
| 36 | `tool_result` | 工具 | 工具结果（可改） | ✏️ | ✓ |

### 阶段 6：turn 收尾

| # | 事件 | 类型 | 功能 | Pi | Sec |
| --- | --- | --- | --- | --- | --- |
| 37 | `turn_end` | turn | turn 结束（可 continue） | ✏️ | ✓ |

### 阶段 7：run 收尾

| # | 事件 | 类型 | 功能 | Pi | Sec |
| --- | --- | --- | --- | --- | --- |
| 38 | `agent_before_settle` | agent | 收尾前（可 continue） | ✏️ | ✓ |
| 39 | `agent_settled` | agent | 已收尾 | | — |
| 40 | `agent_end` | agent | 运行结束 | | ✓ |

### 阶段 8：辅助

| # | 事件 | 类型 | 功能 | Pi | Sec |
| --- | --- | --- | --- | --- | --- |
| 41 | `ui_prompt_start` | UI | UI 提示开始 | | — |
| 42 | `ui_prompt_end` | UI | UI 提示结束 | | — |
| 43 | `user_bash` | 输入 | 用户 bash（可拦截） | ✏️ | — |
| 44 | `cache_warming_decision` | 缓存 | 缓存预热决策 | ✏️ | — |

### 阶段 9：可观测扩展（自定义 span）

| # | 事件 | 类型 | 功能 | Pi | Sec |
| --- | --- | --- | --- | --- | --- |
| 45 | `span_start` | 观测 | 自定义 span 开始（span_id / name / parent_id / attrs） | | ✓ |
| 46 | `span_end` | 观测 | 自定义 span 结束（span_id / is_error） | | ✓ |

> **为什么单独成组**：前 8 组是「框架生命周期事件」（loop/runner 派发），这一组是「用户业务打点」（`span()` 派发）。
>
> - **不进日志白名单**：用户可能在热路径打点，进日志会刷屏。
> - **parent 三级解析**：自定义 span 栈 > 当前工具（`bind_current_tool`）> 当前 turn。
> - 消费者：[[tracing]]（`TraceRecorder` 配对成树）。
> - 用法见 [[tracing]]「使用方式速查」。
## 事件与 span：一次工具调用的完整对照

> 这一节从零讲清「事件」「工具」「span」三者的关系，用一个可运行案例贯穿。

### 1. 先看一次 run 的事件时间轴

agent 跑一次，会按顺序发出这些事件（真实日志，只留关键字段）：

```text
t=0.004s  agent_start
t=0.004s  turn_start   turn=1
t=0.025s  （模型流式返回）
t=0.046s  （模型流式返回）
t=0.047s  tool_execution_start   name="lookup"     ← 开始执行工具
t=0.099s  tool_execution_end     name="lookup"     ← 工具执行完
t=0.120s  （模型流式返回）
t=0.141s  agent_end
```

**注意 0.047s → 0.099s 这 52ms：中间什么都没有。**

### 2. `tool` 是什么

```python
@tool(read_only=True)
async def lookup(key: str) -> str:
    data = await api.fetch(key)      # 调外部 API
    return parse(data)               # 解析
```

`tool` = **你自己写的 async 函数**，被模型「要求」调用。谁调用它？**loop**：

```text
loop 收到模型消息：「我要调用 lookup」
    ↓
loop.dispatch(tool_execution_start)          ← 发事件
    ↓
loop 调用你的函数 lookup(...)                 ← 你的代码在这里跑
    ↓
loop.dispatch(tool_execution_end)            ← 发事件
```

### 3. tracing 只是把「两个事件」画成一个矩形

`TraceRecorder` 的逻辑：

```python
elif kind == "tool_execution_start":
    self._tools[tool_use_id] = {"start": timestamp, "name": name}   # 记开始

elif kind == "tool_execution_end":
    span = {name, duration: end - start}                           # 算差值
```

所以它画出：

```text
└── lookup  52ms  ok
```

**span 不是新东西，就是「两个事件之间的时间差 + 一个名字」。**

### 4. 工具内部是黑盒

```text
t=0.047s  tool_execution_start        ┐
          ┌───────────────────────┐   │
          │  lookup 内部：         │   │  tracing 知道的
          │  ??? 52ms              │   │  只有这个框
          └───────────────────────┘   │
t=0.099s  tool_execution_end          ┘
```

`lookup` 里面**没有 emit 任何事件**——就是普通 Python 代码。框架不知道你在里面干了什么（HTTP、数据库、另一个 LLM、纯计算）。

所以 tracing 只能说：

```text
turn #1
└── lookup  52ms  ok      ← 52ms 花在哪？不知道
```

### 5. `span()` = 在工具内部补一对事件

```python
async def run(self, arguments, context):
    async with span("http_request"):        # ← 发出 span_start
        await api.fetch(...)
                                            # ← 退出时发出 span_end
    async with span("parse_result"):        # ← 再发一对
        return parse(...)
```

实际发生的事件：

```text
t=0.047s  tool_execution_start
t=0.048s  span_start   name="http_request"   parent=<tool span>
t=0.089s  span_end     name="http_request"
t=0.090s  span_start   name="parse_result"   parent=<tool span>
t=0.098s  span_end     name="parse_result"
t=0.099s  tool_execution_end
```

tracing 现在能画了：

```text
turn #1
└── lookup  52ms  ok
    ├── http_request  41ms      ← 一眼看出：外部请求是大头
    └── parse_result  11ms
```

**同一份代码的唯一区别**：

| | 不加 span | 加 span |
| --- | --- | --- |
| 事件流 | `tool_start` → （52ms 空白）→ `tool_end` | `tool_start` → `span_start` × 2 → `span_end` × 2 → `tool_end` |
| trace 树 | `lookup 52ms` | `lookup 52ms ├─ http_request 41ms └─ parse_result 11ms` |
| 能回答 | 「lookup 慢」 | 「**慢在 http_request**」 |

### 6. `span()` 里的 `bus` 从哪来

```python
async with span("http_request"):    # 没传 bus
```

它怎么找到 bus？**`run()` 开始时把 bus 存进了 contextvar**：

```python
# runner.py
with bind_bus(bus):                  # ← 存进去
    messages = await run_loop(...)   # 工具在 run_loop 内部执行
```

```python
# tracing.py 的 span()
target = bus or _CURRENT_BUS.get()   # ← 取出来
```

| 你在哪写 span | 需要传 bus 吗 | 原因 |
| --- | --- | --- |
| `run()` 内部的工具里 | ❌ | `bind_bus` 已存好 |
| `run()` 外面（启动前预热等） | ✅ `span("x", bus=bus)` | 没人在 contextvar 里存过 |

**这就是为什么不需要改 loop、不需要改 bus**：`run()` 里加了一次 `bind_bus(bus)`，之后 run 内执行的所有代码（含工具）都能自动找到。

### 7. 完整可运行案例（一套覆盖三类场景）

下面这份代码同时包含三种打点场景，跑一次就能看清「该打 / 可选 / 不该打」的区别。

```python
import asyncio
import json

from sec import EventBus, attach, span
from sec.agent.hooks import Event
from sec.agent.runner import run
from sec.config.settings import Settings
from sec.llm.base import Completed
from sec.messages.content import ToolUseContent
from sec.messages.message import Message
from sec.tools.registry import ToolRegistry
from sec.tools.tool import Tool, ToolAnnotations, ToolResultContent, ToolSpec


class LookupExecutor:
    """工具：内部三种耗时，只有前两种值得打 span。"""

    async def run(self, arguments, context):
        # ✅ 场景 1：外部调用 —— 框架看不见，必打
        async with span("http_request"):
            await asyncio.sleep(0.04)              # 真实代码：await http_get(url)
            records = [{"v": i} for i in range(10)]

        # ⚠️ 场景 2：纯计算 —— 量大才打（这里 20ms）
        async with span("aggregate"):
            await asyncio.sleep(0.02)              # 真实代码：sum/聚合
            total = sum(r["v"] for r in records)

        # ❌ 不该打：几毫秒的序列化，没有诊断价值
        payload = json.dumps({"total": total})

        return ToolResultContent(tool_use_id=context.tool_use_id or "", content=payload)


async def prefetch_on_request(event, context):
    """场景 3：hook 里加的活（预取上下文），框架看不见。"""

    async with span("prefetch_context"):
        await asyncio.sleep(0.01)                  # 真实代码：检索/缓存预热


class DemoProvider:
    """假模型：第 1 轮要求调工具，第 2 轮给最终回答。"""

    def __init__(self):
        self.turn = 0

    async def complete(self, *args, **kwargs):
        raise NotImplementedError

    async def stream(self, messages, tools=(), options=None):
        self.turn += 1
        if self.turn == 1:
            msg = Message.assistant(
                tool_uses=(ToolUseContent(id="c1", name="lookup", arguments={"key": "x"}),),
                stop_reason="tool_use",
            )
        else:
            msg = Message.assistant("查到了。")
        yield Completed(msg)

    async def aclose(self):
        pass


async def main():
    bus = EventBus()
    recorder = TraceRecorder()
    attach(bus)                  # 挂 tracing（旁听）

    bus.on(Event.BEFORE_PROVIDER_REQUEST, prefetch_on_request)   # ← 场景 3 的挂载

    registry = ToolRegistry()
    registry.register(Tool(
        spec=ToolSpec(name="lookup", description="查资料", parameters={"type": "object"}),
        executor=LookupExecutor(),
        annotations=ToolAnnotations(read_only=True, destructive=False),
    ))

    settings = Settings.from_env(provider="openai", openai_api_key="x", log_level="CRITICAL")
    await run(settings, registry, "你是助手", "查一下 x", provider=DemoProvider(), bus=bus)

    print(recorder.render_tree())


asyncio.run(main())
```

实测输出：

```text
trace (85ms)
└── run  85ms
    └── turn #1  85ms  stop=stop
        ├── prefetch_context  11ms      ← 场景 3：第 1 次 LLM 前的 hook
        ├── lookup  62ms  ok
        │   ├── http_request  40ms      ← 场景 1：外部调用（必打）
        │   └── aggregate  21ms         ← 场景 2：纯计算（量够才打）
        └── prefetch_context  10ms      ← 场景 3：第 2 次 LLM 前的 hook
```

### 工具入参记录在哪

| 消费者 | 记录入参？ | 形态 |
| --- | --- | --- |
| **logging** | ✅ 默认 | `"arguments": {"key": "A123", "api_key": "[REDACTED]"}` |
| **tracing** | ✅ 默认（脱敏 + 截断） | `lookup({"key": "A123", "api_key": "[REDACTED]"})  52ms  ok` |
| **metrics** | ❌ | 只有 `tool="lookup"` 标签 |
| **metering** | — | 不涉及工具 |

日志里的真实输出（`arguments` 递归脱敏：PII 走文本正则，敏感字段名整体遮蔽）：

```json
{"msg": "tool_execution_start", "tool_use_id": "c1", "name": "lookup",
 "arguments": {"key": "A123", "api_key": "[REDACTED]", "phone": "[REDACTED]"}}
```

tracing 默认**原样记录**工具入参（不脱敏、不截断），渲染成 `name(args)`：

```text
└── lookup({"key": "A123", "api_key": "sk-live-xxx"})  12ms  ok
```

> **为什么不脱敏**：tracing 的用途是**复现问题**。参数被遮蔽后就无法重现当时的调用。
> trace 数据默认只在内存（`render_tree()` 打印），不落盘、不外传。

需要时可通过构造参数控制：

```python
TraceRecorder()                          # 默认：原样记录（调试友好）
TraceRecorder(capture_args=False)        # 不记入参（敏感场景）
TraceRecorder(redact=True)               # 脱敏（要外传/落盘时）
TraceRecorder(max_arg_chars=200)         # 截断（超大 payload）
```

> 自定义 span 的 attrs **不脱敏**（同上理由），只有 `redact=True` 时整体走 `redact_mapping`。

三个 span 的归属一目了然：

| span | 场景 | parent | 说明 |
| --- | --- | --- | --- |
| `http_request` | 1 外部调用 | tool | 框架看不见，必打 |
| `aggregate` | 2 纯计算 | tool | 20ms 是真实大头，值得 |
| `prefetch_context` | 3 hook 内的活 | **turn** | hook 里没有 `bind_current_tool` |

注意 `json.dumps` 那几毫秒**没有 span**——它不影响找瓶颈。

> 想看「不加 span」的效果：把 `LookupExecutor` 里两个 `async with span(...)` 删掉，
> 树就只剩 `lookup 62ms`。

### 8. span 该用在哪：判断口诀

> **框架已经发过事件的，不要重复打 span。**

现有自动 span（零打点）：`run` / `turn` / `llm call` / `tool call` / `retrieve`。

手动 span 的唯一价值：**给「框架不知道你在干什么」的代码段打点**。

| 场景 | 用 span？ | 原因 |
| --- | --- | --- |
| 工具内调 HTTP / DB / 文件 / 第三方 SDK | ✅ **该用** | 框架看不见，只有你知道 |
| 工具内通过 `provider.complete()` 再调 LLM | ❌ **不用** | `model_call` 已自动产生 llm span |
| 工具内纯计算（几毫秒） | ⚠️ 可选 | 打点反而增加噪音 |
| 「工具调用花了多久」 | ❌ 不用 | `tool_execution_start/end` 已有 |
| 「turn 花了多久」 | ❌ 不用 | `turn_start/end` 已有 |
| hook 回调内（`bind_current_tool` 未生效） | ⚠️ 挂 turn，不是 tool | 见下方「parent 归属」 |
| `run()` 之前（即使传 `bus`） | ❌ **会被丢弃** | 见下方「踩坑」 |
| 多次 `agent.run()` 之间的应用层编排 | ❌ 目前不可用 | 每次 run 是独立 trace，跨 run 无共同根 |

### 9. 从案例看判断标准

上面那套代码里，三个 span 分别对应三种判断：

#### 9.1 ✅ 必打：`http_request`（外部调用）

```python
async with span("http_request"):        # ← 框架不知道你调了哪个 URL、花了多久
    raw = await http_get(arguments["url"])
```

**判断依据**：外部调用（HTTP / DB / 第三方 SDK）天然慢且不可控，框架零信息。

**这类不用犹豫，直接打。**

#### 9.2 ⚠️ 可选：`aggregate`（纯计算）

```python
async with span("aggregate"):           # ← 20ms 的聚合，量够才打
    total = sum(r["value"] for r in records if r["valid"])
```

**判断依据**：先量一次。

| 耗时 | 打不打 |
| --- | --- |
| < 10ms | ❌ 不打（树里全是 0ms 噪音） |
| 10–100ms 且是瓶颈 | ⚠️ 打 |
| > 100ms | ✅ 打（一定值得） |

**规则**：打点后如果每次都是 0ms/1ms，说明**不该打**，删掉。

#### 9.3 ⚠️ 可选：`prefetch_context`（hook 回调里的活）

```python
async def prefetch_on_request(event, context):
    async with span("prefetch_context"):     # ← 你加的活，框架不知道
        await prefetch(event.messages[-1].text)

bus.on(Event.BEFORE_PROVIDER_REQUEST, prefetch_on_request)
```

**判断依据**：hook 里做的都是「你加的活」——注入 RAG、权限校验、审计写盘。这些耗时框架完全不知道。

**注意两点**：

1. **parent 是 turn，不是 tool**（`bind_current_tool` 只在工具执行期间生效）
2. **高频 hook 禁止打点**，例如 `provider_stream_event`（每个 token 一次）——树会爆炸

#### 9.4 ❌ 不打：`json.dumps`（几毫秒）

```python
payload = json.dumps({"total": total})      # ← 不打，没有诊断价值
```

如果给它加 span，树里会多一个 `0ms` 的节点，只增加噪音。

#### 三类对比（案例总结）

| 场景 | 值得打？ | 判断依据 | parent |
| --- | --- | --- | --- |
| 工具内 HTTP/DB/第三方 SDK | ✅ **必打** | 外部调用天然慢且不可控 | tool |
| 工具内纯计算 | ⚠️ 看耗时 | 量一次，>10ms 且是瓶颈才打 | tool |
| hook 回调里加的活 | ⚠️ 看耗时 | 同上 | turn / run |
| 工具内调 `provider.complete()` | ❌ **不打** | `model_call` 已自动产生 | — |
| 高频 hook（每 token 一次） | ❌ **禁止** | 树会爆炸 | — |
| 几毫秒的序列化/转换 | ❌ 不打 | 无诊断价值 | — |

#### 反面例子：重复打点

```python
async def run(self, arguments, context):
    async with span("summarize"):                 # ❌ 与下面的 chat 重复
        await provider.complete([Message.user("总结")])
```

实测（同一个调用出现两次）：

```text
└── lookup  32ms  ok
    ├── http_request  31ms            ← ✅ 有价值
    ├── summarize  0ms                ← ❌ 重复
    └── chat (demo)  0ms  in=50 out=10 ← 自动产生
```

删掉 `summarize` 那行，树才干净：

```text
└── lookup  32ms  ok
    ├── http_request  31ms
    └── chat (demo)  0ms  in=50 out=10
```

### 10. 踩坑：`run()` 之前打的 span 会消失

```python
async with span("warmup", bus=bus):     # ← 传了 bus，但 trace 里没有
    await ping_llm()

result = await run(..., bus=bus)        # 这里才建立 trace 根
```

原因：`TraceRecorder` 收到 `span_start` 时 `_root is None`（run 还没开始），直接丢弃。

| 想要的效果 | 可行做法 |
| --- | --- |
| run 前预热也要有 span | ❌ 当前不支持（等 workflow / 显式 trace 根） |
| 至少能看到日志 | ✅ `span_start` 事件仍会 dispatch，logging 白名单外的可自行订阅 |
| 把预处理挪进 run | ✅ 用 hook（`before_agent_start` 已建立上下文） |

### 11. span 的 parent 归属（实测）

| span 写在 | parent 是 | 原因 |
| --- | --- | --- |
| 工具内部（`executor.run`） | **tool span** | `bind_current_tool` 生效 |
| `tool_execution_start` 的 hook 回调 | **turn** | `bind_current_tool` 还没进入 |
| `turn_end` 的 hook 回调 | **run** | turn 已关闭 |
| `run()` 之前 | **丢弃** | 没有根节点 |
| 嵌套 span 内层 | **外层 span** | contextvar 栈顶优先 |

```text
trace (25ms)
└── run  25ms
    ├── turn #1  18ms  stop=stop
    │   ├── from_hook_on_tool_start  5ms      ← hook 里 → 挂 turn
    │   └── lookup  17ms  ok
    │       └── inside_tool  11ms              ← 工具内 → 挂 tool
    └── from_hook_on_turn_end  6ms             ← turn_end hook → 挂 run
```

### 12. 一句话总结

| 概念 | 是什么 |
| --- | --- |
| **事件** | 框架在关键时刻喊一声（`tool_execution_start` / `end` / `message_end` …） |
| **tracing** | 一个旁听者，把成对事件（start/end）画成矩形 |
| **tool** | 你自己写的 async 函数，loop 负责调用并发出 start/end 事件 |
| **span()** | 在你的代码里**手动补一对 start/end 事件**，让 tracing 能画出更细的框 |
| **bind_bus** | run 开始时把 bus 存进 contextvar，让深层的 `span()` 自动找到 |

**工具内部不用改框架，只加 `async with span("名字")`；不加也能跑，只是 trace 里看不到里面。**

**用之前先问一句：框架已经知道这段耗时了吗？** 知道 → 不打；不知道 → 打。


## 当前工具标记（`bind_current_tool`）

```python
from sec.agent.hooks import bind_current_tool, current_tool

# loop 在工具执行前绑定
with bind_current_tool(tool_use.id):
    result = await tool.run(arguments, context)

# 工具内的 span() 读它决定 parent
parent_id = current_tool()
```

用途：让工具内部的自定义 span 正确挂到「工具 span」下，而不是平铺在当前 turn 下。

```
turn #1
└── lookup  52ms
    ├── http_request  41ms
    └── parse_result  11ms
```

放在 hooks 而非 tracing，是为了让 `loop.py` 只依赖 hooks（避免 `agent → observability → agent.hooks` 的循环 import）。

## 相关

- [[loop]]（派发 turn/model/tool 级事件）
- [[runner]]（派发 run 级事件）
- [[tool]]（annotations 供审批判断）
- [[tracing]]（观察型 hook 消费事件）
- [[policy]]（guardrails 通过 tool_call 接入）
- [[运行总览]]
