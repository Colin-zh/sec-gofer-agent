---
tags: [runtime, handoff]
所属模块: src/sec/runtime/signals.py
status: implemented
---

# 控制流信号（signals）

> 对应源码：`src/sec/runtime/signals.py`（85 行，**零逻辑**）
> 上游：[[runtime/handoff]]（产生信号）
> 下游：[[runtime/dispatch]]（消费信号）

## 职责

放「runtime 层需要的控制流类型」，避免 runtime 反向依赖 orchestration：

```python
from sec.runtime.signals import HandoffRecord, HandoffRequest, HandoffSignal   # ✅
from sec.orchestration.handoff import HandoffRequest                          # ❌ 倒挂
```

## 三个类型

| 类型 | 用途 | 可序列化 |
| --- | --- | --- |
| `HandoffRequest` | 运行时意图（持有 `Agent`） | ❌ |
| `HandoffRecord` | 已完成的审计事实（只有名字） | ✅ |
| `HandoffSignal` | 从工具执行器抛到 `dispatch_tools` | — |

**为什么拆两个 handoff 类型**：`Agent` 里有 `Tool` 执行器闭包，
`dataclasses.asdict()` 会报 `cannot pickle '_thread.lock'`。而
`RunResult.handoffs` 是审计 API，必须能落库。

```python
request = HandoffRequest(target=billing, task="退款", from_agent="triage")
record = request.to_record()          # HandoffRecord，可 asdict / json.dumps
```

## `HandoffSignal` 的作用域

**只有一个函数内外**：`_HandoffExecutor` 抛，`dispatch_tools` 捕。

```
orchestration/handoff.py::_HandoffExecutor  --raise-->  runtime/dispatch.py
                                                          ↓ 捕获，转成
                                                    DispatchOutcome.handoff
```

`loop` / `runner` 看不到这个异常类型——这是「异常只在局部用，跨模块用返回值」的落实。

## 未实现

| 能力 | 状态 |
| --- | --- |
| `HandoffSignal` 继承 `BaseException`（防 `except Exception` 吞掉） | ❌ 当前靠「专用 executor + 作用域局限」保证 |

## 对应实现

> `src/sec/runtime/signals.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 24 | `class HandoffRecord` | 一次**已完成**的交接事实：只有名字，可 `asdict()` / `json.dumps()`。 |
| 44 | `class HandoffRequest` | 一次**运行中**的交接意图：持有目标 Agent，供 runner 立刻换 agent。 |
| 74 | `class HandoffSignal` | 交接信号：从工具执行器抛到 ``dispatch_tools``。 |

## 相关

- [[runtime/handoff]]（怎么生成交接工具）
- [[runtime/dispatch]]（唯一消费者）
- [[runtime/turn]]（交接后换的运行时投影）
