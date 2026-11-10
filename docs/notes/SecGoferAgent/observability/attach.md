---
tags: [observability, design, api]
所属模块: src/sec/observability/attach.py
---

# attach（观测装配入口）

> 对应源码：`src/sec/observability/attach.py`（61 行）
> 包总览见 [[观测总览]]

## 职责

**一个函数把观测消费者挂到 `EventBus` 上**，替代早期的 `attach` + `attach_tracing` 两个名字。

```python
bus = EventBus()
attach(bus)                    # metrics + tracing 全开，挂到 bus 上
```

挂上之后通过 bus 访问，不需要额外变量：

```python
print(bus.metrics.render_text())
print(bus.tracing.render_tree())
```

## 核心抽象

```python
_UNSET: Any = object()

def attach(
    bus: EventBus,
    *,
    metrics: MetricsRegistry | None | Any = _UNSET,
    tracing: TraceRecorder | None | Any = _UNSET,
) -> None: ...
```

### `_UNSET` 的三态语义

| 调用 | 行为 |
| --- | --- |
| `attach(bus)` | 两个都是 `_UNSET` → **全开**（自动建实例），且**幂等**（重复调用不报错） |
| `attach(bus, tracing=None)` | 只开 metrics；tracing 显式关闭 |
| `attach(bus, metrics=reg)` | 用给定实例（同时写回 `bus.metrics`） |
| `attach(bus, metrics=None)` | 只开 tracing |

**为什么用 `_UNSET` 而不是 `None`**：`None` 已经表示「明确关闭」。若用 `None` 作默认值，
`attach(bus)` 就无法区分「没传」和「传了 None 关掉」。

### 挂在 bus 上而不是返回对象

```python
bus.metrics   # MetricsRegistry | None
bus.tracing   # TraceRecorder | None
```

**理由**：任何拿到 `bus` 的地方（工具、钩子、自定义观测器）都能读到同一份实例，
不需要在调用链里传第二个参数。同时避免「内联构造后忘了挂载」：

```python
# ❌ 返回对象：这个写法挂了但变量丢了，后面拿不到
attach(bus)

# ✅ 挂到 bus：任何写法都能通过 bus 访问
print(bus.metrics.render_text())
```

### 重复挂载保护

同一消费者重复挂载 → `ValueError`（防止 `bus.on()` 被注册两次导致事件翻倍）。
例外：`attach(bus)`（全开且幂等）第二次调用直接返回。

## 关键决策

### 决策 1：一个函数而不是两个

| 方案 | 问题 |
| --- | --- |
| A. `attach(bus)` + `attach_tracing(bus)` | 两个名字、两处 import；只开一个时调用方要记住顺序 |
| **B. 一个 `attach(bus, metrics=, tracing=)`** | ✅ 一处装配、语义显式 |

### 决策 2：观测器挂到 `EventBus` 字段

代价是 `EventBus` 职责变宽（多了两个 `Any` 字段）。
收益是**零新概念**：不需要 `Observers` 包装类型，也不需要改 `run()` 签名。

```python
@dataclass
class EventBus:
    ...
    metrics: Any = None
    tracing: Any = None
```

`Any` 而非具体类型：避免 `agent/hooks.py`（底层）反向 import `observability`（上层）。

### 决策 3：metering 不参与 attach

`UsageLedger` 由 `runner` 在 `run()` 内自动创建并收集，无需装配：

```python
result.model_calls   # 已有
result.aux_usage     # 已有
```

## 与其他消费者的关系

| 消费者 | 装配方式 | 输出 |
| --- | --- | --- |
| metrics | `attach(bus)` | `bus.metrics.render_text()` |
| tracing | `attach(bus)` | `bus.tracing.render_tree()` |
| metering | 自动（runner 内） | `result.model_calls` / `aux_usage` |
| logging | `configure()` + `bind()`（runner 内） | 结构化日志 sink |
| guardrails | `Guardrails(...).register(bus)` | 拦截 / 挂起 |
| progress | `attach_progress(bus, agent=, sink=)` | 进度回调 |

**全部是 `bus` 的订阅者**——`Agent` 不知道它们存在（见 [[agent]] 决策 1）。

## 对应实现

> `src/sec/observability/attach.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 29 | `def attach` | 挂载**全部**观测消费者（本地 + OTel），一个函数管完。 |

## 相关

- [[观测总览]]（四消费者分工 + 真实输出对比）
- [[metrics]]（指标注册表与 14 个指标）
- [[tracing]]（span 树与复现信息）
- [[metering]]（调用账本）
- [[hooks]]（46 个事件一览）
