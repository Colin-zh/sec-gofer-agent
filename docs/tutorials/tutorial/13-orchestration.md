# 第 13 课：多 Agent（委托 vs 交接）

> 📁 代码：`tutorial/13-orchestration.py`
> ⏱ 20 分钟

## 🎯 目标

让多个 Agent 协作。两种模式，**控制权模型相反**：

| | 委托（`as_tool`） | 交接（`handoffs`） |
| --- | --- | --- |
| 父做什么 | 调子 → 拿结论 → **继续推理** | 把控制权交给子 → **退出** |
| 最终回答 | **父的** | **子的** |
| 会话 | 子独立 | **同一个**（历史延续） |

---

## 📝 代码

```python
from sec import Agent, Settings
from sec.orchestration import as_tool
from sec.storage import SessionStore

settings = Settings.from_env()
store = SessionStore()

# ═══ ① 委托：researcher 当工具 ═══
researcher = Agent(
    name="researcher",
    instructions="你只回答被问到的事实，一句话，不要客套。",
    read_only=True,
)
writer = Agent(
    name="writer",
    instructions="需要事实时调 researcher 工具，然后用一句话给出结论。",
    tools=(as_tool(researcher, settings=settings, store=store,
                   description="查事实：输入问题，返回一句话答案。", max_turns=3),),
    read_only=True,
)
delegated = await writer.run("用 researcher 查一下：pyproject.toml 里项目的 name 是什么？",
                             settings=settings, store=store)

# ═══ ② 交接：triage 把对话交给 billing ═══
billing = Agent(name="billing", instructions="账单专员，只处理退款。一句话给结论。", read_only=True)
triage = Agent(
    name="triage",
    instructions="你是分诊台。判断问题类型后立刻转给对应同事，不要自己回答。",
    handoffs=(billing,),
    read_only=True,
)
handed_off = await triage.run("我的账单被重复扣费了，要退款", settings=settings, store=store)
```

实测：

```text
═══ ① as_tool（父拿结果继续）═══
最终回答: 根目录 `pyproject.toml` 里项目的 name 是 **sec-gofer-agent**。
父调用的工具: ['researcher', 'find', 'read']
交接记录: () （as_tool 没有交接）

═══ ② handoff（控制权转移）═══
交接链: [('triage', '→', 'billing')]
最终回答（是 billing 的）: 已按重复扣费为您登记退款申请，预计原路退回。请提供扣款订单号…

消息序列:
  user         我的账单被重复扣费了，要退款
  assistant
  tool_result  [handoff to billing] 用户反馈账    ← 交接确认
  user         用户反馈账单被重复扣费，要求退款…   ← 交接说明（带 metadata）
  assistant    已按重复扣费为您登记退款申请…      ← billing 的回答
```

---

## 🔍 逐行讲

### 代码 1：`as_tool` —— 委托

```python
tools=(as_tool(researcher, settings=settings, description="查事实：…", max_turns=3),)
```

`as_tool` 把子 Agent 包成一个**普通工具**。模型调用它时：

```
父调 researcher({"task": "pyproject.toml 的 name 是什么"})
  ↓ 内部：await researcher.run(task, settings=…, 独立 session)
  ↓ 返回：子的 final.text
父拿到结论 → 继续推理 → 给出自己的回答 ✅
```

**关键点**：

| 参数 | 作用 |
| --- | --- |
| `description` | 模型靠它决定要不要委托——写「查什么」，不要写「它很厉害」 |
| `max_turns=3` | 子最多 3 步（**独立于父的 `max_steps`**） |
| `store` | 子用**独立 session**（`result.session_id` 不同） |

**注意实测里父还调了 `find` / `read`** —— 父有自己的工具（`read_only=True` 给 4 个只读工具），
子也有自己的。**两边工具集互相独立**，这是设计而非 bug。

### 代码 2：`handoffs` —— 交接

```python
handoffs=(billing,)
```

`Agent.registry()` 自动生成 `transfer_to_billing` 工具。模型调用它时：

```
triage 调 transfer_to_billing({"task": "用户要退款"})
  ↓ 工具执行器抛 HandoffSignal（不是返回内容）
  ↓ loop 捕获 → 补 tool_result → 停
runner 换 agent：registry = billing.registry()，system_prompt = billing.instructions
  ↓ billing 在同一 session 继续
billing 给出回答 ✅（这是最终回答）
```

**消息序列读法**（上面实测输出）：

| 消息 | 谁加的 | 含义 |
| --- | --- | --- |
| `user` | loop | 用户原始输入 |
| `assistant` | 模型 | triage 决定「转」 |
| `tool_result` | loop（补的） | 交接确认——**必须有**，否则 session 树不自洽 |
| `user` | runner | 交接说明，带 `metadata.sec.handoff` |
| `assistant` | 模型 | **billing** 的回答 |

**为什么那两条消息都要**：
- `tool_result` 补在 `assistant.tool_calls` 后面 → **session 树合法**（否则下次请求 provider 400）
- `user` 交接说明 → billing 知道「现在轮到我，要做什么」

### 代码 3：本质区别（一个可检验的判据）

把父的 `max_steps` 设为 **1**：

| 设置 | `as_tool` | `handoff` |
| --- | --- | --- |
| 父 `max_steps=1` | 父调 1 次工具后**被截断**（没有最终回答） | 父调 1 次 `transfer`，子接管并完整执行 → **有**最终回答 |

**为什么**：`as_tool` 是**函数调用**（`call → return`，父必须再跑一轮才能总结）；
`handoff` 是**状态转移**（`goto`，父已经不在了）。

这也解释了两者工具返回值的差异：

```python
# as_tool 的执行器：跑子 Agent，返回文本
result = await agent.run(task, settings=..., store=store)   # 独立 session
return result.final.text if result.final else "（子 Agent 未返回内容）"

# handoff 的执行器：不求值，抛信号
raise HandoffSignal(HandoffRequest(target=..., task=..., from_agent=...))
```

两条路的返回值不同，决定了**父还能不能继续**：有返回值 → 父继续；抛信号 → 父退出。

### 代码 4：可持久化版本

`AgentDefinition` 里也能声明交接目标（纯数据，可存 DB）：

```python
from sec import AgentDefinition, DefaultToolResolver, run_definition
from sec.agent.bindings import AgentBindings, HandoffBinding, ResourceRef
from sec.agent.definition import AgentId
from sec.runtime import HostResources

definition = AgentDefinition(
    id=AgentId("triage-1"),
    name="triage",
    instructions="分诊台。判断问题类型后立刻转给对应同事。",
    bindings=AgentBindings(
        handoffs=(HandoffBinding("h1", ResourceRef("agent", "billing"), "billing"),),
    ),
)

result = await run_definition(
    definition, "我的账单被重复扣费了，要退款",
    settings=settings, resolver=DefaultToolResolver(),
    host=HostResources(agents={"billing": billing}),   # ← 宿主提供运行时 Agent
)
```

**为什么 `host.agents` 给的是 `Agent` 而不是 `AgentDefinition`**：
交接目标的工具集是**权限边界**，由宿主决定（目标本身可能也是另一个定义，
宿主自己装配过）。SDK 不替宿主决定「目标能做什么」。

**这就完成了「服务重启不丢」的最后一环**：定义存 DB → 读回 → 装配 → 多 Agent 交接。

---

## ✋ 练习

### 练习 1：观察「父 vs 子的工具集」（2 分钟）

在 `as_tool` 那个场景里打印：

```python
print("父的工具:", sorted(t.name for t in writer.registry()._tools.values()))
print("子的工具:", sorted(t.name for t in researcher.registry()._tools.values()))
```

**观察**：父有 `researcher` + 4 个只读内置；子只有 4 个只读内置（**没有** `researcher`，不会递归）。

### 练习 2：给交接链加第三个 Agent（5 分钟）

```python
tech = Agent(name="tech", instructions="技术支持。", read_only=True)
triage = Agent(..., handoffs=(billing, tech))
```

然后问一个技术问题。

**观察**：`transfer_to_tech` 被调用，交接链是 `[('triage', 'tech')]`。

### 练习 3：验证 `max_handoffs`（3 分钟）

```python
await triage.run("...", settings=settings, store=store, max_handoffs=1)
```

**观察**：只允许 1 次交接。超过后 `result.handoffs` 长度停在 1。

### 练习 4：故意让交接目标「工具全开」（3 分钟）

把 `billing` 的 `read_only=True` 去掉，再跑。

**观察**：billing 会拿 `bash` / `read` 开始探索文件系统，10 步内收敛不了，
最终回答为空。

**这就是为什么交接目标要显式收窄工具集。**

---

## ⚠️ 常见坑

### 坑 1：交接后最终回答为空

**原因**：交接目标工具全开，模型沉迷调工具，用完 `max_steps` 还没收敛。

**修法**：交接目标加 `read_only=True`，或只给它必要的工具。

### 坑 2：`Unknown tool: transfer_to_xxx`

**原因**：`handoffs` 里的 agent 名字与工具名不一致。工具名是
`transfer_to_<agent.name>`，模型看不到的话会瞎猜。

**排查**：

```python
print(sorted(writer.registry()._tools))
```

### 坑 3：`AssemblyError: unknown agent 'billing'`

**原因**（可持久化路径）：`run_definition` 没传 `HostResources(agents={...})`。

**修法**：宿主必须把交接目标注册进去——**没有默认值**，因为它是权限边界。

### 坑 4：`alias must not include the 'transfer_to_' prefix`

**原因**：`HandoffBinding(..., alias="transfer_to_billing")` 会生成
`transfer_to_transfer_to_billing`。

**修法**：`alias` 只写目标名（`"billing"`）。

---

## 📌 小结

1. **`as_tool` = 函数调用**（父拿结果继续，最终回答是父的）
2. **`handoff` = 状态转移**（父退出，最终回答是子的，同一 session）
3. **判据**：父 `max_steps=1` 时，`as_tool` 没有最终回答，`handoff` 有
4. **交接目标要收窄工具集**（否则模型沉迷调工具）
5. **可持久化**：`AgentDefinition.bindings.handoffs` + `HostResources.agents`

---

## 下一课？

到这里，从「写一个能跑的 Agent」到「多 Agent 交接 + 可持久化」的主线已经完整。

后续可以看：

| 方向 | 入口 |
| --- | --- |
| 架构全景 | `docs/notes/SecGoferAgent/Sec-Gofer-Agent架构.md` |
| 记忆为什么分四类 | 第 5 课的 CoALA 一节 |
| 图检索（规划中） | `docs/notes/SecGoferAgent/retrieval/graph.md` |
| MCP 工具源（未建） | `docs/notes/SecGoferAgent/tools/mcp/mcp总览.md` |
