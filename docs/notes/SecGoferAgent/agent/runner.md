---
tags: [agent, design, runner]
所属模块: src/sec/agent/runner.py
---

# 运行编排器设计

> 对应源码：`src/sec/agent/runner.py`

## 职责（先看这个）

**runner = 一次完整运行的「总管」**：组装好所有依赖 → 执行 [[loop]] → 收尾返回结果。

```python
result = await run(
    provider=provider,          # 模型
    registry=registry,          # 工具
    system_prompt="你是助手",
    task="北京几度？",
    bus=bus,                    # 事件总线（可选）
)
result.final   # 最终 assistant 消息
result.messages  # 完整消息历史
```

## 核心抽象（重点代码 + 说明）

### 1. RunResult：运行结果

```python
@dataclass(frozen=True, slots=True)
class RunResult:
    messages: list[AnyMessage]            # 完整消息历史
    final: AssistantMessage | None = None # 最终 assistant 消息
```

### 2. run：组装 + 派发 run 级事件 + 执行 + 收尾

```python
async def run(provider, registry, system_prompt, task, max_steps=10, bus=None):
    bus = bus or EventBus()

    # 1. 派发 run 级事件（可干预）
    decision = await bus.dispatch(Event.input(text=task))            # 可替换输入
    decision = await bus.dispatch(Event.before_agent_start(...))     # 可替换 prompt
    await bus.dispatch(Event.agent_start())

    # 2. 执行 loop（loop 负责 turn/model/tool 级事件）
    messages = await run_loop(bus, provider, registry, system_prompt, task, max_steps)

    # 3. 收尾
    await bus.dispatch(Event.agent_before_settle())
    await bus.dispatch(Event.agent_end())
    # 找最终 assistant 消息，返回 RunResult
```

**职责分工**：runner 派发 **run 级 5 个事件**（input / before_agent_start / agent_start / agent_before_settle / agent_end），loop 派发 **turn/model/tool 级 11 个事件**。

## 关键决策

### 决策：重试在 provider 层，runner 不承接

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. loop 内嵌重试 | loop 里 for attempt 循环 | 调用方简单 | loop 变重 | 低 |
| B. runner 承接 | loop 抛错，runner 重试 | loop 纯粹 | runner 实现重试 | 中 |
| C. provider 层重试 | SDK `max_retries` 自动重试 | loop/runner 都不碰 | 重试策略在 SDK | 高 |

**选择 C**。重试由 provider 层（SDK `max_retries`）承接，runner 只在最终失败时收尾报错。

## 参考分析（开源框架）

| 框架 | 运行编排 | 借鉴点 |
| --- | --- | --- |
| **pi**（开源） | run → turn 生命周期 + 事件 | run 级生命周期、事件边界 |
| **OpenAI Agents SDK** | `Runner.run()` 编排 | 运行编排职责 |

本设计的 runner 对齐 pi 的 run 级生命周期（input → agent_start → … → agent_end）。

## 相关

- [[loop]]（主循环）
- [[hooks]]（EventBus + run 级事件）
- [[base]]（provider）
- [[registry]]（工具）
- [[errors]]（错误分类）
- [[通用Agent SDK架构]]
- [[项目目录结构]]
