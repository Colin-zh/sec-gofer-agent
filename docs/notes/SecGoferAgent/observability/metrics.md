---
tags: [observability, design, metrics]
所属模块: src/sec/observability/metrics.py
---

# 指标统计

> 对应源码：`src/sec/observability/metrics.py`。

## 职责（先看这个）

**事件消费者**：订阅 hooks 事件，聚合成 counter / histogram。

```python
from sec import EventBus, attach

bus = EventBus()
attach(bus)                           # 一行挂上 metrics + tracing
result = await run(..., bus=bus)

print(bus.metrics.render_text())      # 人读
values = bus.metrics.snapshot()       # 程序用
```

**runner 完全不知道 metrics 存在**——与 logging 同构，都是事件订阅者。

## 核心抽象（重点代码 + 说明）

```python
@dataclass(frozen=True, slots=True)
class CounterValue:
    name: str
    labels: dict[str, str]
    value: float

@dataclass(frozen=True, slots=True)
class HistogramValue:
    name: str
    labels: dict[str, str]
    count: int
    sum: float
    avg: float
    p50: float | None    # 桶近似
    p90: float | None

class MetricsRegistry:
    def counter(self, name: str, value: float = 1.0, **labels: str) -> None: ...
    def histogram(self, name: str, value: float, **labels: str) -> None: ...
    def snapshot(self) -> tuple[CounterValue | HistogramValue, ...]: ...
    def render_text(self) -> str: ...

def _attach_metrics(bus: EventBus, registry: MetricsRegistry) -> None: ...
# 用户入口：`attach(bus, metrics=registry)`
```

### 指标清单

| 指标 | 类型 | labels | 来源事件 |
| --- | --- | --- | --- |
| `sec.llm.calls` | counter | kind, provider, model | `model_call` |
| `sec.llm.tokens` | counter | kind, type=input/output/cache_read/cache_write/reasoning | `model_call` |
| `sec.llm.cost_usd` | counter | kind | `model_call` |
| `sec.llm.retries` | counter | kind | `model_call`（`usage.retries`） |
| `sec.llm.latency_ms` | histogram | kind | `model_call` |
| `sec.message.ttft_ms` | histogram | — | `message_end`（首 token，任意） |
| `sec.message.ttfr_ms` | histogram | — | `message_end`（首正文 token） |
| `sec.tool.calls` | counter | tool, is_error | `tool_execution_end` |
| `sec.retrieval.latency_ms` | histogram | source, status | `retrieve_completed` |
| `sec.retrieval.results` | histogram | source | `retrieve_completed` |
| `sec.context.compactions` | counter | — | `session_after_compact` |
| `sec.context.compacted_tokens` | histogram | — | `session_after_compact` |
| `sec.context.compact_failed` | counter | reason | `session_compact_failed` |
| `sec.loop.turns` | counter | stop_reason | `turn_end` |

### 输出示例（真实 DeepSeek 调用）

```
sec.llm.calls{kind="chat",model="deepseek-v4-pro",provider="openai"} 2
sec.llm.latency_ms{kind="chat"} count=2 avg=1977.0 p50=2000 p90=4700
sec.llm.tokens{kind="chat",type="cache_read"} 896
sec.llm.tokens{kind="chat",type="input"} 1981
sec.llm.tokens{kind="chat",type="output"} 175
sec.loop.turns{stop_reason="stop"} 1
sec.message.ttft_ms count=2 avg=981.0 p50=1000 p90=1900
sec.message.ttfr_ms count=1 avg=1257.2 p50=1500 p90=1900
sec.tool.calls{is_error="false",tool="ls"} 1
```

## 关键决策（含方案对比）

### 决策 1：不集成 `RunResult`（旁听者模式）

| 方案 | 做法 | 问题 |
| --- | --- | --- |
| 集成 | `run(..., metrics=registry)`，`RunResult.metrics` | runner 多一参数；返回值混职责 |
| **旁听者** | `attach(bus, metrics=registry)`，runner 零改动 | 用户自己拿 registry |

选旁听者：与 logging 一致（`configure()` 后自己输出），也符合「观测不侵入主流程」。

### 决策 2：histogram 用固定桶（Prometheus 风格）

| 方案 | 内存 | 分位数 |
| --- | --- | --- |
| 存 raw samples | **无界增长** | 精确 |
| 有界环形缓冲 | 固定 | 近似（可调） |
| **固定桶 + count/sum** | **恒定** | 桶插值近似 |

桶：`(10, 25, 50, 100, 250, 500, 1000, 2000, 5000, 10000, 30000)` ms——覆盖首 token、单次调用、检索耗时。

`p50/p90` 用 Prometheus `histogram_quantile` 同款算法（线性插值）。

### 决策 3：不做 Prometheus 文本导出

只提供 `snapshot()`（结构化）+ `render_text()`（人读）。

Prometheus exposition format + `/metrics` 端点属 P2-9（OTel / Langfuse / Grafana 生态对接），现在做是过早适配。

### 决策 4：`tool_execution_end` 补 `name` 字段

原事件只有 `tool_use_id` + `is_error`，metrics 无法按工具名分桶。

| 方案 | 做法 |
| --- | --- |
| metrics 内部配对 | 订阅 `tool_execution_start` 记 id→name（有状态消费者） |
| **事件补字段** | `ToolExecutionEndEvent.name`（数据源铺全） |

选后者：消费者无状态，符合 P0「数据源铺路」思路。

### 决策 5：单事件循环内使用，不加锁

一个 run 的 dispatch 都在同一 loop 内串行执行；跨 run 共享 registry 时也是顺序调用。文档声明即可，不引入锁。

## 参考分析（只引开源框架）

| 框架 | 借鉴点 |
| --- | --- |
| **Prometheus client** | Counter / Histogram + 固定桶 + `histogram_quantile` |
| **OTel Metrics** | 指标名 + attributes（=labels）分层，`sec.` 前缀做命名空间隔离 |
| **sec-main** | `metrics.aux_calls` / `model_calls` 计数，但无 histogram |
| **pi** | 无独立 metrics，靠 usage entries 后端聚合 |

## 与 P1-5 的分工

| | P1-5 session totals | metrics |
| --- | --- | --- |
| 范围 | 单 session（跨 run） | 可跨 session / 全局 |
| 持久化 | **DB**（进程重启不丢） | 内存（进程退出即丢） |
| 用途 | 「这个会话花了多少」 | 实时监控、告警、容量规划 |

互补，不重复。

## 对应实现

> `src/sec/observability/metrics.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 55 | `class CounterValue` | 单调递增计数。 |
| 64 | `class HistogramValue` | 分布统计（计数 / 总和 / 均值 / 桶近似分位数）。 |
| 83 | `class MetricsRegistry` | 内存指标注册表（单事件循环内使用，非线程安全）。 |

## 相关

- [[hooks]]（事件数据源）
- [[metering]]（`ModelCallRecord` → 账本）
- [[logging]]（另一个事件消费者）
- [[tracing]]（第三个消费者，待实现）
- [[观测总览]]（导航）
