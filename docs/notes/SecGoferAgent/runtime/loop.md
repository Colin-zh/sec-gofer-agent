---
tags: [runtime, design, loop]
所属模块: src/sec/runtime/loop.py
status: implemented
---

# 执行循环（loop）

> 对应源码：`src/sec/runtime/loop.py`（529 行）
> 上游：[[runtime/runner]]　下游：[[runtime/context]]、[[runtime/hooks]]

## 职责

`run_loop()` 驱动**一次用户输入到完整响应**的控制流程。

```
外层 turn：用户消息（task / steering / follow-up）
    └── 内层 step：模型 ↔ 工具往返（直到模型不再调工具）
```

**不负责**：

| 不做 | 谁做 |
| --- | --- |
| 装配（解析工具引用、生成 `load_skill`） | [[runtime/assembly]] |
| 会话加载/创建、运行终态 | [[runtime/runner]] |
| 模型视图裁剪与压缩 | [[runtime/context]] |
| 持久化细节 | `SessionStore`（`storage/session_store`） |

## 核心抽象

```python
async def run_loop(
    bus: EventBus,
    provider: ModelProvider,
    registry: ToolRegistry,
    system_prompt: str,
    task: str,
    max_steps: int,
    session: Session,                      # 实时建树：每条消息 append
    store: SessionStore,                   # 每条消息落盘
    user_messages: AsyncIterator[str] | None = None,   # steering / follow-up 来源
    context_manager: ContextManager | None = None,     # 压缩
    resume_turn: bool = False,             # 断点续跑：跳过首次 user 消息
    memory: Memory | None = None,          # 每 turn 前检索证据
    procedural: Procedural | None = None,  # 每 turn 加载规则/技能
    procedural_context: ProceduralContext | None = None,
    user_id: str = "local",                # 身份（记忆 scope）
    corpora: tuple[str, ...] | None = None,  # 知识库过滤
    cancel: Any = None,                    # 中断标志
) -> list[AnyMessage]:
```

返回**本次完整消息列表**（含历史），由 `runner` 组装 `RunResult`。

## 内层 step 的 8 种结束原因

`end_reason` 决定 turn 的属性（`stop` 才算正常完成）：

| `end_reason` | 触发 | 是否正常 |
| --- | --- | --- |
| `stop` | 模型给最终答复 | ✅ |
| `tool_use` → 继续 | 模型要调工具 | — 循环内 |
| `max_steps` | 达到 `settings.max_steps` | ❌ |
| `cancelled` | `cancel.is_set()` 或 `CancelledError` | ❌ |
| `blocked` | 钩子 `Block`（`before_agent_start` / `context`） | ❌ |
| `no_response` | provider 没产出任何消息 | ❌ |
| `refrained` | 护栏 `Block.refrain`（模型主动放弃） | ❌ |
| `length` / `error` / `aborted` | provider 的 `stop_reason` 原样透传 | ❌ |

**为什么要区分**：`turn_end` 事件的 `stop_reason` 会被 metrics / tracing / 记忆维护消费；
把「被拦」当成「完成」会让后续流程误判（例如把被拒的 turn 写进长期记忆）。

## 一轮 turn 的执行顺序

```
① 取 turn_prompt（首次 = task；resume 时跳过，用树上已有的）
② dispatch turn_start(turn=N)
③ procedural.load(ctx)          → 规则/偏好/技能正文（每 turn 重载）
④ _retrieve_evidence(...)       → gate 门控 → 检索 → 证据文本（临时，不落盘）
⑤ 内层 while steps < max_steps：
     a. 检查 cancel → 是则补 tool_result 并退出
     b. assembler.assemble(...)  → 组装给模型的 messages
     c. dispatch context(messages) → 钩子可替换视图
     d. 压缩（若超阈值）→ 树层面 append summary 节点
     e. provider.stream(...)     → 流式事件 → message_end
     f. 若无工具调用 → 结束内层
     g. 有工具调用 → _dispatch_tools（并发 batch，按序回填）
     h. 落盘每条 tool_result
     i. 处理 steering（作为新 user 消息继续内层）
⑥ turn_end(stop_reason) + 落 turn 边界元数据
⑦ 外层：检查 follow-up → 有则开新 turn
```

## 关键决策

### 决策 1：双层循环，不是单层

| 方案 | 问题 |
| --- | --- |
| A. 单层（tool 循环 = 主循环） | steering（turn 内插话）无法表达——它属于同一 turn 的重生成 |
| **B. 外层 turn + 内层 step** | ✅ turn 边界清晰，`max_steps` 只管内层 |

对齐所有主流实现（Claude Code / OpenAI Agents SDK / pi）：

```
turn = 一次「用户消息 → 完整响应」
step = 一次「模型调用 → 工具执行」
一个 turn 可含多个 step；steering 不增加 turn 计数
```

### 决策 2：实时建树，不是攒到最后写

每条消息 `session.append()` + `store.append()` **立即落盘**。

| 方案 | 进程崩溃后 |
| --- | --- |
| A. 内存攒完再写 | 整轮丢失 |
| **B. 逐条落盘** | ✅ 已产生的消息全在，可续跑 |

代价：每步一次 DB 写。收益：**消息级检查点**——这就是为什么不需要单独的 `Checkpoint` 层。

### 决策 3：`cancelled` 必须补 `tool_result`

中断时有两条路径都要处理：

| 路径 | 处理 |
| --- | --- |
| 协作式（`cancel.is_set()`） | 内层循环开头检查 → 给每个 pending `tool_use` 补 `cancelled` 结果 |
| 强制（`asyncio.CancelledError`） | `except` 里补同样内容，再 `raise` |

**为什么必须补**：provider 下次请求会校验「每个 `tool_calls` 都有对应 `tool` 消息」，
缺一条就 400。**这是中断后 session 报废的根因**。

### 决策 3b：`waiting_input` 必须立即结束 run，**不能吃 follow-up**

工具挂起等审批时，loop 的 `end_reason` 是 `waiting_input`。此时如果像正常收尾那样
去吃 `follow_ups` / `user_messages` 并开新 turn，就会把一条 **user 消息插到
`assistant(tool_calls)` 与它的 `tool_result` 之间**：

```
assistant [tool_calls: write]
user      [followup 文本]        ← 插进来了
tool_result [write 的结果]       ← 被排到 user 后面
```

下轮请求 provider 直接 400：
`an assistant message with 'tool_calls' must be followed by tool messages`。

所以 `waiting_input` 和 `refrained` / `handoff` 一样，**立即 break 外层循环**；
排队的 follow-up 由 server 侧跨挂起保留（run 级 mailbox 一死就丢了，见
`runs._suspended_mail`）。

### 决策 4：工具并发执行，按序回填

`_dispatch_tools` 用 `asyncio.gather` 并发跑同一批 `tool_use`，但**结果严格按原顺序**
回填到消息列表：

```python
ordered_ids = [tu.id for tu in assistant.tool_uses]   # 保序
prepared = [resolve/拦截/改写参数]                     # 顺序阶段
results = await gather(*(tool.run(...) for ...))       # 并发执行
# 回填时按 ordered_ids 排序，不按完成顺序
```

**为什么**：模型按原顺序读 `tool_result`；乱序会让它把 A 的结果当成 B 的。

护栏（`Event.tool_call`）在**顺序阶段**插入——可以 `Block` 或**替换参数**，
两者都发生在执行前。

### 决策 5：证据与 procedural 都是「每 turn 重算」，不落盘

| 内容 | 生命周期 |
| --- | --- |
| 检索证据（`EvidenceMessage`） | 只存在于本次 `req_messages`，不进 session 树 |
| `ProceduralSnapshot`（规则 + 技能正文） | 同上，每 turn 重新 `procedural.load()` |

**为什么**：它们是「给模型看的视图」，不是「对话内容」。落盘会让树里混进每次重算的
临时数据，续跑时又读回旧快照。

### 决策 6：压缩是树操作，不是消息操作

超阈值时 `context_manager.compact(path)`：

```
树上 append 一个 summary 节点（type="summary"）
+ 记录 firstKeptEntryId
原始消息仍在树上（可回溯），只是组装视图时被 summary 替代
```

**不做**：删除/改写原始消息（会破坏审计与续跑）。

## 参考分析

| 框架 | 循环结构 | 借鉴点 | 差异 |
| --- | --- | --- | --- |
| **Claude Code** | turn = 一次用户输入；内部 tool 循环 | steering（中断插入） | 它把 steering 当新输入；我们明确区分 steering / follow-up |
| **OpenAI Agents SDK** | `Runner.run` 内含 `while` + tool 执行 | 最大轮次限制、并发工具 | 它无 turn/step 双层概念 |
| **pi** | 单层 agent loop + compaction | 压缩在树层面做（`firstKeptEntryId`） | 我们额外有 procedural 每 turn 重载 |
| **LangGraph** | 显式状态图 | 节点即状态 | 它是 DAG 驱动，我们是模型驱动 |

**结论**：双层循环 + 实时建树是主流共识；`cancelled` 补 `tool_result` 是我们踩过坑后的
必要补偿（pi / Claude Code 靠「不中断」回避了这个问题）。

## 与其他模块的关系

```
runner（一次运行的生命周期）
   └── run_loop（本文件：turn / step 循环）
          ├── context（组装视图 + 压缩）
          ├── hooks（46 个事件：turn / message / tool / retrieve / compact）
          ├── tools.executor（本地 / 子进程执行）
          └── cognition（memory 检索 + procedural 加载）
```

## 对应实现

> `src/sec/runtime/loop.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 40 | `class LoopResult` | `run_loop` 的结果：消息历史 + 可能的交接请求。 |
| 54 | `async def run_loop` | 双层循环（实时建树）。 |

## 相关

- [[runtime/runner]]（谁调 `run_loop`、怎么组装 `RunResult`）
- [[runtime/context]]（视图组装与压缩细节）
- [[runtime/hooks]]（事件的产生与消费）
- [[tool]]（工具的声明与执行语义）
- [[session]]（树的实时建树）
