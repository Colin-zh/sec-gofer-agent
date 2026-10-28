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
messages = list(initial_messages) if initial_messages else [Message.system(system_prompt)]
# initial_messages：恢复的会话历史（含 system）；None 则从 system 开始

while True:                      # 外层：用户消息循环
    messages.append(Message.user(turn_prompt))

    while steps < max_steps:     # 内层：模型 ↔ 工具循环
        if compactor and compactor.evaluate(messages, tools, already_compacted=compacted).action != "allow":
            # 三级：compact（发 before/after/failed 三类事件）或 request_final（注入收尾提示）
            messages = await compactor.compact(messages)
        assistant = await 模型调用(...)
        if assistant.tool_uses:
            执行工具，回填结果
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

### 2. 事件派发（loop 负责 11 个事件）

每个关键节点 `bus.dispatch(Event.xxx(...))`，详见 [[hooks]]。loop 负责 turn/model/tool 级事件：

```
TurnStart → Context → BeforeProviderRequest → ProviderStreamEvent(流式)
→ MessageStart → MessageEnd → [ToolCall → ToolExecutionStart → ToolExecutionEnd → ToolResult] → TurnEnd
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

## 相关

- [[runner]]（组装 + run 级事件）
- [[hooks]]（EventBus + 事件）
- [[base]]（provider）
- [[tool]] / [[registry]]（工具执行）
- [[message]]（消息流转）
- [[session]]（会话树，P2）
- [[通用Agent SDK架构]]
- [[项目目录结构]]
