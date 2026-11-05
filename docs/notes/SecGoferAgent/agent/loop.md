---
tags: [agent, design, loop]
所属模块: src/sec/agent/loop.py
---

# Agent 主循环设计

> 对应源码：`src/sec/agent/loop.py`

## 职责（先看这个）

**loop = Agent 的「干活循环」**：反复执行「问模型 → 模型要调工具 → 执行工具 → 结果喂回去 → 再问」，直到模型不再调工具。

```
用户任务 → 问模型 → 模型说"调天气工具" → 执行工具 → 结果回填 → 再问模型
         → 模型说"北京 23 度" → 结束
```

**双层结构**：外层处理「用户消息」（初始任务 + steering/follow-up），内层处理「模型↔工具」循环。

## 核心抽象（重点代码 + 说明）

### 1. 双层循环结构

```python
# 会话树是唯一真相：每条消息 append 到树（内存）+ 落盘（实时建树，失败不丢）
while True:                      # 外层：用户消息循环
    if not resume_turn:          # resume_turn=True（断点续跑）时跳过：user 已在树上
        await append_and_persist(Message.user(turn_prompt))
    resume_turn = False          # 只跳过第一次（后续 turn 正常追加）

    # 文件行为资源独立于 memory gate；每个外层 turn 加载一次，不落盘
    snapshot = await procedural.load(procedural_context)  # 配置来源时
    evidence = await _retrieve_evidence(bus, memory, turn_prompt)
    while steps < max_steps:     # 内层：模型 ↔ 工具循环
        req_messages = assembler.assemble(
            system_prompt, session.history(), tools, evidence, procedural=snapshot,
        )
        if context_manager and context_manager.evaluate(req_messages, tools, already_compacted=compacted).action != "allow":
            # 压缩：summary 节点 append 到树 + firstKeptEntryId + 落盘（发 before/after/failed 事件）
            await 压缩到树(...)
        assistant = await 模型调用(req_messages, ...)
        await append_and_persist(assistant)   # 模型回复落盘
        if assistant.tool_uses:
            执行工具，回填结果 → 每条 append_and_persist
        if assistant.stop_reason != "tool_use":
            break                # 内层结束（模型不再调工具）

    follow_up = await _drain(user_messages)   # follow-up：内层结束后追加
    if follow_up is None:
        break                    # run 结束
    turn_prompt = follow_up
```

**关键区分**：
- **steering**（中途插入）：内层每次迭代后 `_drain`，若有则作为新用户消息继续内层
- **follow-up**（完成后追加）：内层结束后 `_drain`，若有则开启新的外层迭代
- **append_and_persist**：每条消息 append 到 session 树 + store 落盘（实时建树，失败不丢）
- **assemble**：给模型的 context = system + 检索证据 + 历史。system 不进树（assemble 时加）；检索证据临时（不落盘）；history 含 firstKeptEntryId 跳过被摘要旧消息
- **resume_turn**：断点续跑标志（见 [[runner]] 决策 6）——崩溃时 user 已在树上，恢复时跳过重复追加

**Procedural 注入**：可选 procedural.load(procedural_context) 在每个外层 turn 开始时加载文件。loop 将快照交给 ContextManager.assemble，由 context 统一组装行为资源、system、证据与历史，不在 loop 拼接 prompt。未配置 context_manager 时也使用默认 ContextManager 组装，但不启用压力评估/自动压缩。内层多步调用和压缩后的重新组装均复用该快照；下一 turn 或恢复运行时重新加载。不依赖 memory gate，不写入 session，也不作为 EvidenceMessage。context / before_provider_request hooks 仍可检查或替换最终请求。错误向 runner 传播，不静默降级，详见 [[procedural]]。

**检索证据注入格式**（每条带来源 + 可信度，让模型判断证据可信度）：

```
相关记忆：
- [preference | 用户说的 | high] 客户A喜欢简短回复
- [preference | 推断 | low] 客户A可能喜欢早上沟通
- [episode | 工具] 用户查过退款
```

`type | source（用户说的/推断/工具）| confidence（high/medium/low）`——对齐「记忆置信度 ≠ 检索分数」，模型可据此判断「事实 vs 推断」。

### 1.1 steering / follow-up 流程详解

```
外层 while True:                          ← 一个 turn_prompt 一个 turn
    append user(turn_prompt)

    内层 while steps < max:                ← 一个 turn 内的多步
        ├─ 模型调用 → assistant
        ├─ 工具执行（如果有 tool_use）
        ├─ turn_end 事件
        │
        ├─【steering 检查】_drain(user_messages)
        │     有 → append user(steering)
        │          continue ──→ 回到内层顶部（同一 turn，继续）
        │
        └─ stop_reason != tool_use → break（内层结束）

    【follow-up 检查】_drain(user_messages)
        无 → break（run 结束）
        有 → turn_prompt = follow_up
             ──→ 回到外层顶部（新 turn）
```

| | steering | follow-up |
| --- | --- | --- |
| 位置 | 内层**每次迭代后** | 内层**结束后**（模型给出最终回答） |
| 触发 | 模型还在多步工具循环中 | 模型已结束当前 turn |
| 效果 | 同一 turn 内继续（模型看到新指令接着干） | 开启新 turn（新一轮完整对话） |
| 场景 | 「别用 requests，换 httpx」中途纠正 | 「再加个定时任务」完成后续问 |

**turn 边界记法**：
- turn 的边界 = 外层 `while True` 的一次迭代（一次「用户消息 → 完整响应」）
- **steering**：内层 `continue` → **不跨边界**，同一 turn 内（增加 0 个 turn）
- **follow-up**：外层下一轮 → **跨边界**，新 turn（增加 1 个 turn）
- **turn 总数 = 1（初始 task）+ N（follow-up 次数）**，steering 永不改变 turn 总数

共同点：都是 `_drain(user_messages)` 从外部消息流取一条，包装成 `Message.user` 追加。

### 2. 事件派发（loop 负责 16 个事件 = 11 常驻 + 3 压缩 + 2 检索）

每个关键节点 `bus.dispatch(Event.xxx(...))`，详见 [[hooks]]。loop 负责 turn/model/tool 级事件（runner 另派发 5 个 run 级）：

```
常驻（11 个）：
TurnStart → Context → BeforeProviderRequest → ProviderStreamEvent(流式)
→ MessageStart → MessageEnd → [ToolCall → ToolExecutionStart → ToolExecutionEnd → ToolResult] → TurnEnd

压缩（3 个，仅 context_manager 触发时）：
BeforeCompact（干预）→ AfterCompact（成功通知）→ CompactFailed（失败通知）

检索（2 个，仅 memory 传入时，每 turn 前）：
RetrieveStarted → RetrieveCompleted（检索轨迹，可观测，source 区分记忆/知识）
```

### 3. 工具并行派发（read_only 并行）

```python
parallel_items = [x for x in prepared if x[1].annotations.read_only]   # 只读的并行
serial_items = [x for x in prepared if not x[1].annotations.read_only] # 有副作用的串行
if parallel_items:
    await asyncio.gather(*[run_one(...) for ... in parallel_items])    # 并行
for ... in serial_items:
    await run_one(...)                                                  # 串行
```

结果**按原顺序回填**，保证模型看到的工具结果顺序与调用顺序一致。

## 关键决策

### 决策 1：双层 turn，而非单层 step

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. 单层 step | 一个循环，每步一次模型调用 | 简单 | 多轮 follow-up 需另加 | 中 |
| B. 双层 turn | 外层用户消息，内层模型/工具 | 支持 steering/follow-up | 两层复杂 | 高 |

**选择 B**。

### 决策 2：事件流，而非回调

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. 无耦合 | 直接返回结果 | 最简单 | 不可观测 | 低 |
| B. 回调 | 固定一组方法 | 简单 | 扩展改接口，单订阅者 | 中 |
| C. 事件流 | 事件迭代器 + EventBus | 多接口共用 | 需定义事件 | 高 |

**选择 C**。事件经 [[hooks]] 的 EventBus 派发，UI / tracing / 扩展共用。

### 决策 3：并行 batch，而非串行

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. 串行 | 逐个执行 | 简单 | 慢 | 中 |
| B. 并行 batch | read_only 并行 | 快 | 需 read_only 标记 | 高 |

**选择 B**。`read_only` 的工具并行，其余串行。

### 决策 4：重试在 provider 层

loop 不内嵌重试，重试由 provider 层（SDK `max_retries`）承接，详见 [[runner]]。

## 参考分析（开源框架）

| 框架 | 主循环 | 借鉴点 |
| --- | --- | --- |
| **pi**（开源） | run → turn 双层 + 事件流 | 双层结构、steering/follow-up、事件流 |
| **LangChain** | AgentExecutor 的 agent loop | 模型↔工具循环 |

本设计的双层循环（steering/follow-up）和事件流对齐 pi。

## 证据渲染（按来源分组）

`_render_evidence(bundle)` 把检索结果按来源分组，**不把用户偏好伪装成权威知识**：

```text
[知识库]
- 禁止裸 except。（v1，chunk-0）

[相关记忆]
- [preference | user | high] 用户喜欢简短回复

[历史片段]
- [episode | user] 上次讨论过 X
```

| 来源 | 标题 | 注入位置 |
| --- | --- | --- |
| `knowledge` | `[知识库]` | evidence message |
| `semantic` | `[相关记忆]` | 同上 |
| `episodic` | `[历史片段]` | 同上 |

## 中断处理

`run(cancel=...)` 请求中断时，loop 在每个 step 边界与工具之间检查：

```python
for tool_use in assistant.tool_uses:
    if cancel is not None and cancel.is_set():
        # 为每个未完成的 tool_use 补一条 cancelled 结果（否则 session 报废）
        await _append_and_persist(session, store, Message.tool_result(
            ToolResultContent(tool_use_id=tool_use.id, content="cancelled", is_error=True)))
        await bus.dispatch(Event.tool_execution_end(
            tool_use_id=tool_use.id, is_error=True, name=tool_use.name,
            result_preview="cancelled"))
    else:
        result = await tool.run(arguments, context)   # context.cancel 已注入
        await _append_and_persist(session, store, result)
```

`end_reason = "cancelled"` 时 runner 转 `SessionStatus.CANCELLED`，保留已完成消息以便续跑。

## 相关

- [[runner]]（组装 + run 级事件）
- [[hooks]]（EventBus + 事件）
- [[base]]（provider）
- [[tool]] / [[registry]]（工具执行）
- [[message]]（消息流转）
- [[session]]（会话树，P2）
- [[运行总览]]
