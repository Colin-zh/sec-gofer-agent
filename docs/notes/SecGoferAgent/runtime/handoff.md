---
tags: [orchestration, design, handoff]
所属模块: src/sec/runtime/signals.py, src/sec/runtime/handoff_tools.py, src/sec/runtime/dispatch.py
status: implemented
---

# 控制权转移（handoff）

> 对应源码：`src/sec/orchestration/handoff.py`（P4-3b 已实现）
> **实现位置**：`runtime/signals.py`（类型）+ `runtime/handoff_tools.py`（工具生成）
> + `runtime/dispatch.py`（捕获）+ `runtime/runner.py`（编排循环）
>
> 上游：[[agent/agent]]（`Agent.handoffs` → `registry()` 生成工具）、[[runtime/loop]]（`LoopResult`）、[[runtime/runner]]（编排循环）
> 姊妹篇：[[orchestration/subagent]]（委托并回收，本质相反）

## 职责

把**控制权**交给另一个 Agent，父 Agent 退出。

```python
billing = Agent(name="billing", instructions="处理账单问题。")
tech = Agent(name="tech", instructions="处理技术问题。")

triage = Agent(
    name="triage",
    instructions="判断问题类型，然后转给对应同事。",
    handoffs=(billing, tech),
)
result = await triage.run("我的账单被重复扣费了", settings=s, max_handoffs=3)
```

内部：`Agent.registry()` 把每个 `handoffs` 目标变成一个工具 `transfer_to_<name>`。

## 和 `as_tool` 的本质区别

从**模型视角**看两者都是工具调用；从**执行语义**看完全相反：

| | `as_tool` | `handoff` |
| --- | --- | --- |
| 工具返回什么 | 子 Agent 的回答 | **交接信号**（不是业务内容） |
| 谁继续 | 父 Agent（拿结果继续想） | **子 Agent**（父退出） |
| 控制流 | 函数调用 `call → return` | 状态转移 `goto` |
| session | 独立 | **共享**（历史延续） |
| system prompt | 父的不变 | 换成子的 |
| 子能看到父历史吗 | ❌ | ✅ |
| 最终回答是谁的 | 父的 | **子的** |
| LLM 调用 | 父 N + 子 M + 父再 K | 父 1 次决策 + 子 M |

**判据**：父 `max_steps=1` 时，`as_tool` 没有最终回答（父被截断），`handoff` 有（子的）。

## 关键决策

### 决策 1：交接后**替换** system prompt，不是追加

| 方案 | 问题 |
| --- | --- |
| **A. 替换** | 交接 = 换人。历史保留，但规则换成新 Agent 的 |
| B. 追加 | 两套 system prompt 并存 → 「不许退款」和「尽量满足用户」同时存在 |

**选 A**。语义清晰：**人在换，历史在延续**。

### 决策 2：交接消息的 role 是 `user`，不是 `assistant`

```python
Message.user(
    f"[handoff from {from_agent}] {task}",
    metadata={"sec.handoff": {"from": from_agent, "to": target.name}},
)
```

**为什么是 `user`**：下一个 Agent 的视角是「有人在请求我处理这件事」。
用 `assistant` 会让它误以为「我刚才说要处理这个」。

**`metadata.sec.handoff`** 让下游能区分「真用户说的」和「转过来的」。

### 决策 3：`max_steps` 是**全局预算**，不是 per-agent

```python
await triage.run(task, settings=s, max_steps=10, max_handoffs=3)
```

| 方案 | 问题 |
| --- | --- |
| A. per-agent | 3 个 Agent × 10 步 = 最多 30 步，成本失控 |
| **B. 全局** | 总共 10 步，交接也消耗 |

**选 B**。`max_handoffs` 单独限制交接次数（默认 3），`max_steps` 限制总步数。

两个限制正交：
- `max_handoffs=3` 防「A→B→A→B」抖动
- `max_steps=10` 防单次交接后被子 Agent 跑飞

### 决策 4：交接后**用新 Agent 的 `registry()`**

不继承父的工具。理由同 [[orchestration/subagent]] 决策 3：权限边界要能一眼看出来。

### 决策 5：不做环检测，只限次数

主流框架也这样：

| 框架 | 环检测 |
| --- | --- |
| OpenAI Agents SDK | ❌（只靠 `max_turns`） |
| Google ADK | ✅ `disallow_transfer_to_parent`（防交回父） |
| LangGraph | 图结构天然无环（除非显式建环） |

我们**先只限 `max_handoffs`**。ADK 的 `disallow_transfer_to_parent` 可以后续加成一个参数。

## `loop.py` 的改动（主要风险点）

`run_loop` 现在返回 `list[AnyMessage]`。交接需要它**停下来并告诉 runner「该换谁」**。

| 方案 | 做法 | 代价 |
| --- | --- | --- |
| A. 抛异常 `HandoffRequested` | loop 内 re-raise | 异常会跳过收尾（session 状态、最终消息落盘），容易出 bug |
| **B. 返回 `LoopResult(messages, handoff)`** | 改返回类型 | 破坏性内部改动，要改 5–8 处测试 |
| C. 在 `Session` 上挂 `pending_handoff` | 不改签名 | Session 要落盘，塞运行时状态不干净 |

**选 B**。`run_loop` 是内部 API（只有 `runner` 和测试调），改返回类型可控。

```python
@dataclass(frozen=True, slots=True)
class HandoffRequest:          # 运行时意图：持有 Agent，供 runner 立刻换人
    target: Agent
    task: str                  # 给下一个 Agent 的说明
    from_agent: str
    tool_use_id: str = ""

    @property
    def to_agent(self) -> str: return self.target.name
    def to_record(self) -> HandoffRecord: ...

@dataclass(frozen=True, slots=True)
class HandoffRecord:           # 已完成的事实：只有名字，可序列化
    from_agent: str
    to_agent: str
    task: str
    tool_use_id: str = ""

@dataclass(frozen=True, slots=True)
class LoopResult:
    messages: list[AnyMessage]
    handoff: HandoffRequest | None = None
    steps_used: int = 0
```

**为什么拆两个类型**：`Agent` 持有 `Tool` 执行器闭包，`dataclasses.asdict()` 会报
`cannot pickle '_thread.lock'`。而 `RunResult.handoffs` 是审计 API，必须能落库——
所以那边存 `HandoffRecord`，`request.to_record()` 转换。

`runner.run()` 变成编排循环：

```python
handoffs_used = 0
while True:
    result = await run_loop(bus, provider, registry, system_prompt, session, store, ...)
    if result.handoff is None:
        break
    if handoffs_used >= max_handoffs:
        end_reason = "max_handoffs"
        break
    handoffs_used += 1
    registry, system_prompt = _switch_to(result.handoff.target)   # session 不变
```

**关键点**：session 不变（历史延续），`turn` 计数延续，`max_steps` 全局扣减。

## 与主流框架的对应

| 框架 | 机制 | 实现流派 |
| --- | --- | --- |
| **OpenAI Agents SDK** | `handoffs=[...]` → `transfer_to_<name>` | 工具返回 `{"assistant": "<name>"}` 标记，SDK 识别后切换 |
| **Google ADK** | `sub_agents=[...]` → 隐式 `transfer_to_agent(agent_name=)` | `AutoFlow` 拦截调用，更新 `InvocationContext` |
| **LangGraph** | `Command(goto=...)` / `Command.PARENT` | **图节点导航**（不是工具） |
| **AutoGen** | `Swarm` + `HandoffMessage` | 群聊管理器读最近一条 `HandoffMessage` 决定下一个发言者 |
| **CrewAI** | ❌ **没有** | 只有 manager 委派（= as_tool） |
| **Claude Agent SDK** | ❌ **没有** | 只有 subagent（= as_tool） |

**两种流派**：

1. **工具 + 框架识别**（OpenAI / ADK）——工具返回特殊标记，框架切换 agent
2. **图/状态机**（LangGraph / AutoGen）——显式指定下一个节点

**我们属于第 1 类**，但比 OpenAI 更直接：执行器构造 `HandoffRequest` 返回给 loop，
**不需要「猜工具返回值是不是交接标记」**。

## 与 A2A 的关系

A2A 规范里明确有 **task handoff / agent delegation** 模式。

> **我们的 `handoff` 是 A2A handoff 模式的单进程版实现**；A2A 是它的跨进程标准化版本。

差异在于 A2A 多了：

| A2A 独有 | 我们没有 |
| --- | --- |
| Agent Card 发现（`/.well-known/agent.json`） | 代码里直接引用 `Agent` 对象 |
| **Task 状态机**（`submitted → working → input-required → completed`） | 一次 `run()` 阻塞返回 |
| SSE 流式进度 | `EventBus`（仅进程内） |
| 认证（OAuth2 / API Key / mTLS） | 无（同进程） |

**最大的差异是 Task 状态机**：A2A 的交接可以中途 `input-required`（等人补信息），
几天后接着跑；我们的交接是同步的，断了就断在 session 树里（可以 `run(session_id=)` 续跑，
但不支持「等外部事件」）。

详见 [[orchestration/编排总览]] 的「与 MCP / A2A 的分层」。

### 可持久化路径（P4-3c）

`AgentDefinition.bindings.handoffs` 是**纯数据**，`assemble()` 用它生成交接工具：

```python
definition = AgentDefinition(
    id=AgentId("triage-1"),
    name="triage",
    instructions="分诊。",
    bindings=AgentBindings(
        handoffs=(HandoffBinding("h1", ResourceRef("agent", "billing"), "billing"),),
    ),
)

result = await run_definition(
    definition, "我要退款",
    settings=s, resolver=DefaultToolResolver(),
    host=HostResources(agents={"billing": billing_agent}),   # ← 宿主提供运行时 Agent
)
```

**为什么 `HostResources.agents` 给运行时 `Agent` 而不是 `AgentDefinition`**：
交接目标的工具集/技能是**权限边界**，由宿主决定（目标可能本身也是另一个
definition，宿主自己 `assemble` 过）。SDK 不替宿主决定「目标的 registry 长什么样」。

**`alias` 不能带 `transfer_to_` 前缀**（会双重前缀，构造工具时明确报错）。

## 已知限制

| 限制 | 影响 |
| --- | --- |
| 交接后父 Agent 的**推理消失** | 父不能「补充说明」——这是语义本身，不是缺陷 |
| 交接链的 trace 会**切成多段**（每段是一个 agent 的 turn） | trace 树里能看到 `turn` 连续但 `agent` 变化 |
| 不支持「交回父」（A→B→A）的语义标记 | 只能靠 `max_handoffs` 限制；ADK 的 `disallow_transfer_to_parent` 可后续加 |

## 分期

| 期 | 内容 | 状态 |
| --- | --- | --- |
| **P4-3b-1** | `HandoffRequest` / `HandoffRecord` / `HandoffSignal` / `handoff_tool` / `handoff_tools` | ✅ 已实现 |
| **P4-3b-2** | `LoopResult` + `loop.py` 捕获（补 `tool_result`） | ✅ 已实现 |
| **P4-3b-3** | `runner` 编排循环 + `max_handoffs` + `RunResult.handoffs`（`HandoffRecord`） | ✅ 已实现 |
| **P4-3b-4** | 10 个测试（`tests/test_handoff.py`） | ✅ 10 passed |
| **P4-3c** | `assemble()` 消费 `bindings.handoffs` + `HostResources.agents` | ✅ 已实现 |
| **P4-3d** | 教程第 13 课（委托 vs 交接 + 可持久化） | ✅ 已写（`docs/tutorials/tutorial/13-orchestration.md`） |

### 实现备注（都是踩过的）

1. **`ToolResultMessage.role` 是 `"tool_result"`，不是 `"tool"`**
   （断言 session 树完整性时容易写错）。

2. **交接后必须 `resume_turn=True`**：交接说明已经由 runner append 过，
   而 `run_loop` 默认会把 `task` 当新 user 消息落盘 → 不设就会**同一请求进会话两次**。

3. **`HandoffEvent` 必须有 `type` 字段**：`EventBus` 靠 `event.type` 分发，
   漏了会在 `on()` 里 `AttributeError`。

4. **`transfer_to_*` 的 `read_only=False` 是硬要求**：`loop` 会 `asyncio.gather`
   并行执行只读工具，在并行批里抛信号会打断同批其他工具。

5. **交接目标的工具集是它自己声明的全量**（不是父的子集）。实测：没设
   `read_only=True` 的 billing Agent 会拿 `bash`/`read` 开始探索文件系统，
   10 步内收敛不了 → `final` 为空。
   **交接目标该显式收窄**（`read_only=True` 或只给必要工具）。

## 对应实现

> `src/sec/runtime/signals.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 24 | `class HandoffRecord` | 一次**已完成**的交接事实：只有名字，可 `asdict()` / `json.dumps()`。 |
| 44 | `class HandoffRequest` | 一次**运行中**的交接意图：持有目标 Agent，供 runner 立刻换 agent。 |
| 74 | `class HandoffSignal` | 交接信号：从工具执行器抛到 ``dispatch_tools``。 |

---
## 对应实现

> `src/sec/runtime/handoff_tools.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 26 | `def handoff_tool_name` | `billing` → `transfer_to_billing`。 |
| 52 | `def handoff_tool` | 生成「把对话交给 target」的工具。 |
| 100 | `def handoff_tools` | 为一个 Agent 的 `handoffs` 生成全部交接工具（`Agent.registry()` 调用）。 |

---
## 对应实现

> `src/sec/runtime/dispatch.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 37 | `class DispatchOutcome` | 一次工具分派的**完整**产物。 |
| 47 | `async def dispatch_tools` | 执行 assistant 要求的全部工具，返回完整的 tool_result 表。 |

## 对应实现

> `src/sec/runtime/handoff_tools.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 26 | `def handoff_tool_name` | `billing` → `transfer_to_billing`。 |
| 52 | `def handoff_tool` | 生成「把对话交给 target」的工具。 |
| 100 | `def handoff_tools` | 为一个 Agent 的 `handoffs` 生成全部交接工具（`Agent.registry()` 调用）。 |

---
## 对应实现

> `src/sec/runtime/dispatch.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 37 | `class DispatchOutcome` | 一次工具分派的**完整**产物。 |
| 47 | `async def dispatch_tools` | 执行 assistant 要求的全部工具，返回完整的 tool_result 表。 |

## 对应实现

> `src/sec/runtime/handoff_tools.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 26 | `def handoff_tool_name` | `billing` → `transfer_to_billing`。 |
| 52 | `def handoff_tool` | 生成「把对话交给 target」的工具。 |
| 100 | `def handoff_tools` | 为一个 Agent 的 `handoffs` 生成全部交接工具（`Agent.registry()` 调用）。 |

---
## 对应实现

> `src/sec/runtime/dispatch.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 37 | `class DispatchOutcome` | 一次工具分派的**完整**产物。 |
| 47 | `async def dispatch_tools` | 执行 assistant 要求的全部工具，返回完整的 tool_result 表。 |
## 相关

- [[orchestration/subagent]]（委托并回收，本质相反）
- [[orchestration/编排总览]]（多 Agent 全景 + MCP/A2A 分层）
- [[agent/agent]]（`handoffs` 字段）
- [[runtime/loop]]（`LoopResult` 改造）
- [[runtime/runner]]（交接编排 + `max_handoffs`）
- [[session/state]]（`SessionStatus`：是否需要 `HANDOFF` 状态？当前不需要——交接在 run 内完成）
