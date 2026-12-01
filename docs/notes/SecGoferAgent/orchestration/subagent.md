---
tags: [orchestration, design, subagent]
所属模块: src/sec/orchestration/subagent.py
status: implemented
---

# 子 Agent 当工具（subagent）

> 对应源码：`src/sec/orchestration/subagent.py`（P4-3a 已实现）
> 上游：[[agent/agent]]（`Agent.registry()`）、[[runtime/runner]]（`run()`）
> 姊妹篇：[[runtime/handoff]]（控制权转移，本质相反）

## 职责

把另一个 `Agent` 包成一个 `Tool`，**控制权留在父 Agent**：父调用、拿结果、继续推理。

```python
from sec.orchestration import as_tool

researcher = Agent(name="researcher", instructions="查资料，返回要点。", read_only=True)

writer = Agent(
    name="writer",
    instructions="需要资料时调 researcher。",
    tools=(as_tool(researcher, settings=settings, max_turns=5),),
)
```

工具名默认 `agent.name`，description 默认 `agent.description`。

## 和 `handoff` 的本质区别

两者从**模型视角**都是「一次工具调用」（都是 `ToolSpec`），但**执行语义相反**：

| | `as_tool` | `handoff` |
| --- | --- | --- |
| 工具**返回**什么 | 子 Agent 的最终回答（文本） | **交接信号**，不是业务内容 |
| 谁继续干活 | **父 Agent**（拿到结果继续想） | **子 Agent**（父退出） |
| 控制流 | 函数调用 `call → return` | 状态转移 `goto` |
| 循环结构 | 嵌套（父 loop 里嵌子 `run`） | 同一个 loop 换 owner |
| session | **独立** | **共享**（历史延续） |
| system prompt | 父的不变 | 换成子的 |
| 子能看到父历史吗 | ❌ | ✅（全部） |
| 最终回答是谁的 | **父的**（它会总结子结果） | **子的**（父没机会总结） |
| LLM 调用 | 父 N 次 + 子 M 次 + 父再 K 次 | 父 1 次决策 + 子 M 次 |

**一个可检验的判据**：把父的 `max_steps` 设为 1 ——
`as_tool` 下父被截断（没有最终回答）；`handoff` 下有（子的回答）。

## 关键决策

### 决策 1：子 Agent 用**独立 session**

| 方案 | 优点 | 缺点 |
| --- | --- | --- |
| **A. 独立 session** | 上下文窗口隔离；子历史不污染父 | 父看不到子的推理过程 |
| B. 共享父 session | 上下文连续 | 两套 system prompt 冲突；子历史进父的会话树 |
| C. 独立 + 输入摘要 | 隔离 + 必要上下文 | 多一次 LLM 调用 |

**选 A**。这是三个主流框架的共识：

| 框架 | 原话 |
| --- | --- |
| LangChain | 「subagents are **stateless**... each invocation works in a **clean context window**, preventing context bloat」 |
| Claude Agent SDK | 「a subagent returns **only its final response**... grows by a summary, not by the subtask's transcript」 |
| OpenAI Agents SDK | 「Nested `agent.asTool()` runs may attach a **different context**」 |

### 决策 2：默认**不共享父的 cognition**

```python
as_tool(agent, settings=s)                        # 子 Agent 无记忆/知识
as_tool(agent, settings=s, cognition=cognition)   # 显式共享
```

**为什么不默认共享**：共享后「谁写的这条记忆」变模糊。子 Agent 的职责是「做一件被委托的事」，
不是「学习」；长期记忆该由父（或调用方）显式决定。

### 决策 3：**不继承**父的工具

子 Agent 用 `agent.registry()`（内置工具 + 它自己声明的 + 它的 skills），
**不继承父的 `tools`**。

理由：权限边界要能一眼看出来——「子 Agent 能做什么」等于「它的名片上写的」。
若继承父的工具，子能做的事就取决于「谁调用了它」。

### 决策 4：异常转成 `is_error` 的工具结果

| 情况 | 行为 |
| --- | --- |
| 子 run 抛异常 | 工具结果 `is_error=True` + 异常摘要（父可决定重试/换策略） |
| 子 run 被取消 | 同上（`cancelled` 也当错误） |
| 父被取消 | 子的 `cancel` 共享父的 cancel（必须传下去，否则父停了子还在跑） |

**为什么不抛穿**：子 Agent 的一次失败不该让整个 run 失败。父 Agent 有更多信息决定怎么办。

### 决策 5：`max_turns` 独立于父的 `max_steps`

```python
as_tool(researcher, settings=s, max_turns=5)   # 子最多 5 步
```

**默认值**：`None` → 用 `settings.max_steps`。

**为什么不共用父的剩余步数**：子 Agent 的复杂度与父无关。父用 3 步就找到了子，
不代表子只需要 3 步。

### 决策 6：`output_extractor` —— 子结果怎么压成文本

```python
as_tool(agent, settings=s)                              # 默认：result.final.text
as_tool(agent, settings=s, output_extractor=my_extract) # 自定义
```

默认取 `final.text`。但有时想要更多：

```python
def extract(result: RunResult) -> str:
    tools = [c.name for m in result.messages for c in m.tool_uses]
    return f"调用了 {tools}。结论：{result.final.text if result.final else '（无）'}"
```

**为什么按需**：父 Agent 看到的「子结果」应该只包含**决策所需的信息**，
不是子的完整轨迹（那会撑爆父的上下文）。

### 决策 7：`provider` —— 父和子可以用不同模型

```python
as_tool(researcher, settings=s, provider=cheap_provider)   # 检索用便宜模型
```

**为什么需要**：「查一下」这类子任务用小模型就够，父的推理用大模型。
不给这个参数的话，测试也只能打真网络（`Agent.run` 的 `provider` 无法从外部注入）。

**生命周期**：传了 `provider` 时调用方负责 `aclose()`（`run()` 的 `owns_provider` 只关自己建的）。

### 决策 8：`read_only` —— 让 loop 并行执行

```python
as_tool(researcher, settings=s, read_only=True)   # 多个只读委托会 asyncio.gather
```

父一次调多个 `read_only=True` 的子 Agent 时，`loop.py` 会并发执行（[[]] 的「并行」模式②）。
默认 `False`（子可能写文件）。

## 与主流框架的对应

| 框架 | 等价 API | 关键参数 |
| --- | --- | --- |
| **OpenAI Agents SDK** | `agent.as_tool(tool_name=, tool_description=, max_turns=, custom_output_extractor=, is_enabled=)` | 我们抄 `max_turns` / `output_extractor` |
| **Google ADK** | `AgentTool(agent=...)` | 完成后**自动返回父**（和我们一致） |
| **LangGraph** | subgraph 作为 `ToolNode` | 需要显式包装 |
| **Claude Agent SDK** | `Task` 工具（subagent） | 工具集可收窄（我们用 `Agent.registry()` 天然满足） |
| **CrewAI** | `allow_delegation=True`（manager 委派） | 只有这一种，**没有 handoff** |
| **AutoGen** | 普通工具函数 + `GroupChat` 调度 | 无内置 as_tool |

**共识**：子 Agent 独立上下文、只回摘要。

## 与 A2A 的关系

`as_tool` 是 **A2A「delegate a subtask and wait」模式的单进程版**。

| | `as_tool` | A2A（跨进程） |
| --- | --- | --- |
| 边界 | 进程内，共享内存 | HTTP + JSON-RPC |
| 发现 | 代码里直接引用 `Agent` | **Agent Card**（`/.well-known/agent.json`） |
| 生命周期 | 一次 `run()` 阻塞返回 | **Task 状态机**（`submitted → working → input-required → completed`） |
| 认证 | 无 | OAuth2 / API Key / mTLS |

**留缝**：远程 Agent 也返回 `Tool`（`ResourceRef("http", "https://...")` +
`DefaultToolResolver(http=...)` 已支持），父 Agent 无感知。

见 [[orchestration/编排总览]] 的「与 MCP / A2A 的分层」。

## 已知限制

| 限制 | 影响 | 解决阶段 |
| --- | --- | --- |
| 子 run 用**独立 `UsageLedger`**，父 `RunResult.model_calls` 不含子调用 | 成本归因不完整（`bus.metrics` 能看到计数） | 后续（需改 `run()` 允许注入 ledger） |
| 子 run 会**嵌套 trace**（run 里套 run） | trace 树变深，排查稍复杂 | 接受（OpenAI 也有同样问题，见其 issue #2348） |
| 子 Agent 之间**不能互相调用**（无环形检测） | 递归 `as_tool` 会无限嵌套 | 后续（成本低，但收益也低） |
| 子 run 的 HITL 之前被吞（独立 session，主会话不可见） | 见下方**决策 9** | ✅ 已修（决策 9） |

## 关键决策（续）

### 决策 9：子 run 的 HITL 上抛到父 session（`ApprovalSignal`）

as_tool 子 run 是**独立 session**，但子 run 命中审批（`ask` 挂起）时，审批必须
在**主会话**可见、可审批——否则父 agent 只拿到一个「子未返回内容」的占位串，
子 run 悬在 `WAITING_INPUT` 无人能救。

设计：

1. `PendingApproval` 加三个**路由字段**：`sub_session_id` / `sub_tool_use_id` / `sub_agent`。
2. `RunResult` 加 `pending_approval`（子 run 挂起时带上自己的 pending）。
3. `as_tool.delegate` 检测 `result.approval_pending` → 抛 `ApprovalSignal`（携带子 pending + 子 session id + 子 agent 名）。
4. `dispatch_tools` 捕 `ApprovalSignal` → 把当前委派工具标记为 `suspended`，并把子 pending
   **改写进父 session**（`tool_use_id` 换成父委派工具的 id，保留子路由字段）。
5. 父 loop 见 suspended → `waiting_input` → 父 session 挂起，前端看到 pending。
6. `approve`/`deny` 看到 `sub_session_id` → 把审批**路由回子 session**（执行子工具、写子 session、
   子 session 转 RUNNING），再清父 session 的对应 pending + 父转 RUNNING。
7. 父 `run(resume_turn=True)` 时，loop 先**重派发**上一轮挂起后无 tool_result 的委派工具
   （`_incomplete_assistant` 检出）→ `as_tool` 带 `session_id=子 session` 续跑子 run，
   子 run 回最终答案后父再调模型收尾。

配套修的两个坑：
- `as_tool` 的 `destructive` 必须是 `False`（委派不是破坏性操作，否则审批护栏把委派这一步也拦了）。
- `LocalExecutor` 要重抛 `HandoffSignal` / `ApprovalSignal`（否则被 `except Exception` 当成工具报错吞掉）。

关键点：审批只上抛**一层**（子 run 的 pending 直接进父 session，不再递归上抛）。

## 分期

| 期 | 内容 | 状态 |
| --- | --- | --- |
| **P4-3a-1** | `as_tool()` + spec 生成 + 独立 session | ✅ 已实现 |
| **P4-3a-2** | `max_turns` / `output_extractor` / `is_enabled` / `provider` / `read_only` | ✅ 已实现 |
| **P4-3a-3** | 15 个测试（`tests/test_subagent.py`） | ✅ 15 passed |
| **P4-3a-4** | 教程第 13 课（委托 vs 交接） | ✅ 已写（`docs/tutorials/tutorial/13-orchestration.md`） |

### 实现备注

- `max_turns` 走 `replace(settings, max_steps=max_turns)`——`Settings` 是 frozen
  dataclass，`Agent.run()` 不单独收 `max_steps`。父的 settings 对象不被改动（有测试）。
- 延迟 import `Agent`（`orchestration` → `agent`）：P4-3b 让 `Agent.registry()` 生成
  handoff 工具时会反向 import `orchestration.handoff`，顶层引入会成环。
- `is_enabled` 与上游一致：**只拦执行、不从 schema 移除**（有测试断言「schema 里仍可见」）。

## 对应实现

> `src/sec/orchestration/subagent.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 44 | `def as_tool` | 把一个 `Agent` 包成 `Tool`。 |

## 子 run 的会话归属（`parent_session_id`）

`as_tool` 的子 run 不只是「另一个 session」——它还**记着父会话**：

| 字段 | 含义 |
| --- | --- |
| `SessionSnapshot.parent_session_id` | 子会话 → 父会话 id；普通会话为 `NULL` |

为什么需要它：

1. **会话列表去噪**：子 run 是委派的内部实现，不该出现在用户的对话列表里。
   `list_sessions()` 默认 `include_subruns=False`（过滤 `parent_session_id IS NOT NULL`）；
   删用户时传 `include_subruns=True`，否则会留下孤儿。
2. **可追溯**：知道一段子 run 属于哪次对话，排查「这次委派到底干了什么」时能对上。

注意：子 run **没有独立的 trace**。整棵 run 树（主 + 子）落成一条 trace，
子 run 以嵌套 `run` span 的形式在里面，委托 span 上的 `attrs.sub_session`
指向子会话 id（前端瀑布图靠**时间区间**把子 run 挂回父的 `agent:*` 条下）。

## 相关

- [[runtime/handoff]]（控制权转移，本质相反）
- [[orchestration/编排总览]]（多 Agent 全景 + MCP/A2A 分层）
- [[agent/agent]]（`registry()` / `Agent` 字段）
- [[runtime/runner]]（`run()` 的组件入口）
- [[cognition/api]]（`cognition=` 是否共享）
