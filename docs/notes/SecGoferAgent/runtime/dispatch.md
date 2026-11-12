---
tags: [runtime, dispatch]
所属模块: src/sec/runtime/dispatch.py
status: implemented
---

# 工具分派（dispatch）

> 对应源码：`src/sec/runtime/dispatch.py`
> 上游：[[runtime/loop]]（每步调用一次）
> 下游：[[runtime/handoff]]（信号来源）

## 职责

把一条 assistant 消息里的**所有** `tool_use` 执行完，返回**完整**的 `tool_result` 表。

## 核心不变量

> **`DispatchOutcome.results` 数量 == `assistant.tool_uses` 数量，按原顺序。**

只要这条成立，`loop` 就不需要在每个 `except` 分支里手工重建整张表。

**历史**：交接 / 取消 / 预检取消三处各写了一遍「为每个 tool_use 补一条结果」，
共约 81 行。这条不变量把它们合并成 `_fill()` 一个函数。

## 四种中断的填法

| 情况 | 已执行的 | 未执行的 |
| --- | --- | --- |
| 正常 | 真实结果 | —（不会有未执行） |
| 交接 | 真实结果 | transfer 本身 → 确认文本；其余 → `cancelled (handoff to X)` |
| 取消 | 真实结果 | `cancelled` |
| **`ask` 挂起** | 真实结果 | **不写**（`suspended=True`，等 `approve`/`deny` 补） |

**`suspended` 是唯一允许「结果数 < tool_use 数」的情况。**

为什么挂起不能写 `[blocked]`：写了之后 `approve()` 还会再写一条，
同一个 `tool_use` 出现两条 `tool_result` → 下次请求 provider 直接 400。

代价：等待期间 session 树**不完整**（tool_use 无结果）。这是安全的——不完整只存在于
「人在看审批卡片」的窗口，期间不会调 provider。

取消的 `CancelledError` 仍由 [[runtime/loop]] 处理（必须 re-raise，否则取消不生效）；
dispatch 只负责「交接」（正常控制流）。

## 执行顺序

```text
① _prepare：派发 ToolCall 事件（可 block / 替换参数 / tool not found）
② 并行批次：read_only=True 的工具 asyncio.gather
③ 串行批次：其余工具逐个执行（交接信号从这里抛）
④ _fill：按原顺序回填
```

**为什么交接工具必须 `read_only=False`**：`gather` 里一个协程抛异常，其他协程不会
等它跑完——同批工具会被中途丢弃，`executed` 不完整。

## 关键决策

### 决策 1：交接信号的作用域只有这一个函数

`_HandoffExecutor` 抛 `HandoffSignal` → `dispatch_tools` 捕获并转成
`DispatchOutcome.handoff`。`loop` / `runner` 永远看不到异常类型。

### 决策 2：不给 executor 加 `ToolOutcome` 协议

| 方案 | 代价 |
| --- | --- |
| 新增 `ToolOutcome` 返回类型 | 改 3 个 executor + `Tool.run` + 所有 `@tool` |
| **异常局限在 dispatch 内** | 只改 `dispatch.py` |

## 未实现

| 能力 | 状态 |
| --- | --- |
| 并行 fan-out（一个 tool_use 拆多个） | ❌ 无需求 |
| 工具级超时 | ❌ 交给工具自己 / 宿主 |

## 对应实现

> `src/sec/runtime/dispatch.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 37 | `class DispatchOutcome` | 一次工具分派的**完整**产物。 |
| 47 | `async def dispatch_tools` | 执行 assistant 要求的全部工具，返回完整的 tool_result 表。 |

## 相关

- [[runtime/loop]]（调用方）
- [[runtime/signals]]（`HandoffRequest` / `HandoffSignal`）
- [[runtime/handoff]]（信号产生方）
- [[tools/tool]]（`ToolAnnotations.read_only` 决定并行/串行）
