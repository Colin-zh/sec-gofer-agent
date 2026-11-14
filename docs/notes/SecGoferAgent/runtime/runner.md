---
tags: [runtime, design, runner]
所属模块: src/sec/runtime/runner.py
status: implemented
---

# 运行入口（runner）

> 对应源码：`src/sec/runtime/runner.py`（578 行）
> 下游：[[runtime/loop]]、[[runtime/assembly]]

## 职责

**一次运行的生命周期**：准备环境 → 调 `run_loop` → 收尾 → 组装 `RunResult`。

```
run()/run_definition()（本文件）
   ├── 校验参数（user_id / procedural_context / threshold）
   ├── 构造 provider + store + context_manager
   ├── 加载或创建 session（含归属校验）
   ├── 注册维护监听（memory / procedural）
   ├── run_loop（turn/step 循环）
   └── 收尾：session 终态 + 关闭自建 provider + 组装 RunResult
```

**不负责**：模型—工具策略（[[runtime/loop]]）、资源解析（[[runtime/assembly]]）、
技能正文加载（[[cognition/procedural/skills/技能总览]]）。

## 两个入口

### `run()` —— 底层门面（16 参数）

```python
async def run(
    settings: Settings,
    registry: ToolRegistry,        # 已装配好的工具
    system_prompt: str,            # 已确定的 instructions
    task: str,
    max_steps: int | None = None,
    bus: EventBus | None = None,
    provider: ModelProvider | None = None,
    session_id: str | None = None,
    store: SessionStore | None = None,
    context_manager: ContextManager | None = None,
    cognition: Cognition | None = None,          # 认知层唯一组件入口
    procedural_context: ProceduralContext | None = None,
    user_id: str = "local",
    corpora: tuple[str, ...] | None = None,
    memory_maintenance_threshold: int | None = None,
    procedural_maintenance_threshold: int | None = None,
    cancel: Any = None,
) -> RunResult: ...
```

### 参数分层（为什么没有 `memory=` / `procedural=`）

| 层 | 参数 | 说明 |
| --- | --- | --- |
| **组件** | `cognition` | 唯一入口。`Cognition` 内部组合 memory / knowledge / procedural |
| **本次调用** | `procedural_context` / `corpora` / `user_id` / `session_id` | 每次 run 不同 |
| **基础设施** | `settings` / `store` / `bus` / `provider` / `context_manager` | 部署级 |
| **策略** | `max_steps` / `*_maintenance_threshold` / `cancel` | 本次运行的开关 |

**曾经的三个组件入口**（`cognition` / `memory` / `procedural`）已收敛：
`memory=` 是 P3 时代 `Memory` 作唯一门面时的遗留，`procedural=` 是因为
`Procedural` 不碰数据库、纯技能场景组不进 `Cognition`。

**现在**：`Cognition.memory` 变可选（`can_retrieve` 表达「会不会检索」），
`Agent._compose()` 把 `skills` 派生的 procedural 合进去，所以 `run()` 只需要 `cognition=`。
代价是「只有 procedural」的实例是个**不会检索的 Cognition**——见 [[cognition/api]] 决策 2。

### `run_definition()` —— 从可序列化定义直接跑（18 参数）

```python
async def run_definition(
    definition: AgentDefinition,   # 纯数据（可存 DB）
    task: str,
    *,
    settings: Settings,
    resolver: ToolResolver,        # 引用 → Tool
    host: HostResources | None = None,   # skills source
    builtins: tuple[Tool, ...] = (),
    extra_tools: tuple[Tool, ...] = (),
    # ... 其余同 run()
) -> RunResult: ...
```

**它做的事**：

```python
resolved = assemble(definition, resolver=resolver, host=host, builtins=builtins)
# 定义绑定的技能 → 预加载（仅当 memory.procedural 存在）
if resolved.selected_skills and has_procedural:
    procedural_context = replace(..., selected_skills=resolved.selected_skills)
# 定义绑定的知识库 → 检索范围（优先于调用方传的）
corpora = resolved.corpora or corpora
return await run(settings, resolved.registry, resolved.instructions, task, ...)
```

**为什么要有它**：这是「服务重启后 Agent 不丢」的最后一环——从 DB 读出的
`AgentDefinition` 一路跑到 `RunResult`，不需要调用方手工搬 4 个参数。

### `RunResult` 的 9 个字段

| 字段 | 用途 |
| --- | --- |
| `messages` | 本次完整消息列表 |
| `final` | 最后一条 assistant 消息（**可能为 None**） |
| `session_id` | 续跑时传回 `run(session_id=)` |
| `memory_maintenance` | 自动维护报告 |
| `procedural_maintenance` | 程序记忆维护报告 |
| `approval_pending` | 是否停在 `WAITING_INPUT` 等人工审批 |
| `model_calls` | 全部 LLM 调用记录（含主对话 + 辅助） |
| `session_totals` | 跨 run 累计用量（DB 持久化） |
| `cancelled` | 是否被外部中断 |

`aux_usage` property：`model_calls` 里排除 `kind="chat"` 的部分（摘要/抽取/门控/护栏）。

### 审批续跑（`approve` 之后必须再调 `run()`）

SDK 的 `approve()` **只做三件事**：执行这一个工具、写 `tool_result`、状态改 `RUNNING`。
它**不会**继续跑——续跑靠再调一次 `run()`，命中这段判断：

```python
resume_turn = (...) or (
    session.status == SessionStatus.RUNNING
    and session.pending_turn_start() is not None
    and _last_is_tool_result(session)
)
```

**三个坑（都已修，有回归测试）**：

1. `approve()` 已把状态改成 `RUNNING` → `run()` 里不能再无条件
   `session.transition(RUNNING)`（`running → running` 非法），必须幂等
2. `ask` 挂起时 `dispatch` **不能**写 `[blocked]` 结果（见 [[runtime/dispatch]] 的 `suspended`）
3. `loop` 看到 `outcome.suspended` 要**立刻 break**（否则模型绕过审批继续答）

回归测试：`tests/test_approval_resume.py`。

## 关键决策

### 决策 1：`user_id` 是唯一身份入口

```python
if not user_id.strip():
    raise ValueError("user_id must be nonempty")
if procedural_context is not None:
    if procedural_context.user_id not in (None, user_id):
        raise ValueError("ProceduralContext.user_id is derived from run(user_id=...)")
    procedural_context = replace(procedural_context, user_id=user_id)
```

**一个参数驱动四处隔离**：

| 隔离 | 机制 |
| --- | --- |
| 会话归属 | `store.load(session_id, user_id=)` |
| 记忆 scope | `memory.retrieve(scopes=(user_id,))` |
| procedural 用户 | `replace(ctx, user_id=user_id)` |
| 审计事件 | `retrieve_completed.scopes` |

**为什么删掉了旧 `memory_scope` 参数**：它和 `user_id` 重复，还要 `raise` 校验两者相等
——「需要断言两个参数相等」本身就说明它们不该分开。

### 决策 2：会话加载的三态，绝不覆盖他人数据

```python
snapshot = await store.load(session_id, user_id=user_id)
if snapshot is not None:
    return Session.from_snapshot(snapshot)      # ① 有权 → 恢复
if await store.load(session_id) is not None:
    raise ValueError(f"session {session_id!r} is not available")   # ② 存在但无权
session = Session(id=session_id)                # ③ 不存在 → 创建同 id
```

| 状态 | 行为 |
| --- | --- |
| 有权 | 恢复 |
| 真的不存在 | 用传入 id 创建（支持预分配 uuid） |
| 存在但属于别人 | **报错，绝不覆盖** |

**②的文案不区分「不存在」和「无权」**——避免通过 `session_id` 探测他人数据。

### 决策 3：自建 provider 由 runner 关闭（跨 loop 安全）

```python
owns_provider = provider is None
provider = provider or _build_provider(settings, on_call=_on_call)
...
if owns_provider:
    await provider.aclose()      # 主路径
# 早退点走 _finish_early()，同样关闭
```

**为什么必须有**：`run_sync` 每次 `asyncio.run()` 新建事件循环。provider 的
`AsyncClient` 连接池绑定创建它的循环——不关闭的话，第二次调用会报
`Event loop is closed`（实测：连续 3 次 `run_sync` 必现）。

**边界**：调用方传入的 provider **不关**（可能在同一 loop 内复用）；
`run_sync` 通过 `_run_and_cleanup` 包装，在 loop 销毁前兜底关闭。

### 决策 4：`corpora` 从哪来

```
运行时不带定义:  run(corpora=("handbook",))            ← 调用方直接给
运行时带定义:    run_definition(definition)            ← 用 bindings.knowledge 推出的
两者都有:        resolved.corpora or corpora           ← 定义优先
```

**为什么定义优先**：知识库绑定是 Agent 的能力边界，调用方不该临时扩大范围。

### 决策 5：维护是监听器，不是循环内调用

```python
if memory_maintenance_threshold is not None:
    # 监听 turn_end，按「未整理的完整 turn」计数
    listeners.enter_context(bus.on(Event.TURN_END, maintain_on_end))
```

**为什么挂在事件上**：维护只在 `stop_reason == "stop"` 的 turn 之后做——
被拦/失败的 turn 不该写进长期记忆。写进循环体就得在循环里判断 6 种结束原因。

### 决策 6：早事件也要裹 `bind_run_session`（否则 trace 只剩 run）

`EventBus.dispatch` 对缺 `session_id` 的事件用 `_current_run_session`（由
`bind_run_session` 设置）自动补；`TraceRecorder` 按事件的 `session_id` 分 run
状态。**`agent_start` 发生在主循环的 `with bind_run_session(session.id)` 之前**，
不裹的话：

| 事件 | session_id | recorder 落到哪 |
| --- | --- | --- |
| `agent_start` | `""`（空，子 run 是父的 session） | 建根 span |
| `turn_start` / `tool_*` | `session.id`（在 bind 内） | 另一个 state，`root is None` → 丢弃 |

结果 trace 只剩 `run` 一个 span（事件日志齐全，但树是空的）。`input` /
`before_agent_start` 触发的护栏事件同理——它们也在 bind 之前，得和
`agent_start` 落在同一个 state，否则「input 护栏」span 也挂不上根。

**修复**：把 `input` / `before_agent_start` / `agent_start` 整段裹进
`with bind_run_session(session.id):`。回归测试：`tests/test_trace_session_id.py`。

## 参考分析

| 框架 | 运行入口 | 借鉴点 | 差异 |
| --- | --- | --- | --- |
| **OpenAI Agents SDK** | `Runner.run(agent, input)` / `run_sync` | 同步包装 + 一次性结果对象 | 它的 `RunResult` 无 `aux_usage` / `session_totals` |
| **pydantic-ai** | `agent.run(...)` + `run_sync` | run 级参数覆盖模型 | 它把 model 放 agent，我们放 Settings |
| **LangGraph** | `graph.invoke(state)` | 显式状态进出 | 它是图执行，无「身份」概念 |
| **Claude Code** | CLI 入口 | 会话续跑（`--resume`） | 无多租户 |

**共同点**：都有同步 + 异步两个入口（我们在 `Agent` 层做，`run()` 保持纯异步）。

## 对应实现

> `src/sec/runtime/runner.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 57 | `class RunResult` | 一次运行的最终结果。 |
| 80 | `async def run` | 组装并执行一次完整运行。 |
| 469 | `async def approve` | 批准待审批工具调用；arguments 非空时按修改后参数执行（采纳建议）。 |
| 491 | `async def deny` | 拒绝待审批工具调用：写 [denied] 结果 + WAITING_INPUT → RUNNING。 |
| 554 | `async def run_definition` | 从**可序列化的 `AgentDefinition`** 直接跑一次（装配 + 执行）。 |

## 相关

- [[runtime/loop]]（循环细节）
- [[runtime/assembly]]（`run_definition` 用的装配）
- [[agent/definition]]（可序列化定义）
- [[session]]（三态加载与归属）
- [[runtime/hooks]]（`turn_end` 上的维护监听）
