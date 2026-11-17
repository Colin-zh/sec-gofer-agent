---
tags: [observability, design, otel]
所属模块: src/sec/observability/otel.py
status: implemented
---

# OTel 桥接（otel）

> 对应源码：`src/sec/observability/otel.py`（已实现；入口 `attach(bus, otel=)`）
> 姊妹篇：[[observability/attach]]（本地：metrics + tracing）

## 职责

把 sec 的 hooks 事件**桥接**到 OpenTelemetry 的 **API**，让 span / metric 能上报到
OTel Collector / Jaeger / Tempo / Langfuse / Datadog。

**桥接，不是导出**：

| | 我们做 | 不做 |
| --- | --- | --- |
| 事件 → `start_span` / `set_attribute` / `add` | ✅ | |
| Exporter（OTLP / Jaeger / console） | | ❌ 用户的 `TracerProvider` 配 |
| Sampling（head / tail） | | ❌ sdk 层 |
| `Resource`（`service.name` / version） | | ❌ 部署方定义 |
| W3C `traceparent` 跨进程传播 | | ❌ 分布式场景才需要 |

```python
from sec.observability import attach, attach_otel

bus = EventBus()
attach(bus)          # 本地：trace 树 / metrics（终端里看）
attach_otel(bus)     # 远端：OTel span / metric（Grafana / Langfuse 里看）
```

**两者可以叠加**——同一批事件，两种消费方式。

## 本地 vs OTel：不是替代关系

| | `attach(bus)`（本地） | `attach_otel(bus)`（OTel） |
| --- | --- | --- |
| 产物 | 内存里的 `Span` 树 + `MetricsRegistry` | OTel `Span` / `Metric` → exporter |
| 消费 | `render_tree()` / `render_text()` 打印 | Collector → 后端 UI |
| 场景 | 开发调试、单次 run 排查、CI 断言 | 生产监控、跨服务串联、告警 |
| 生命周期 | 随进程（或手动重置） | 由 sdk 的 `TracerProvider` 管 |
| 依赖 | 无 | `opentelemetry-api`（可选 extra） |

**为什么两个都要**：终端里看 `render_tree()` 比打开 Grafana 快得多；生产里没人盯终端。

## 为什么能用 `opentelemetry-api` 而不是 sdk

OTel 官方把它分成两层：

| 包 | 内容 | 依赖 |
| --- | --- | --- |
| `opentelemetry-api` | 接口 + **No-op 实现** | **零依赖** |
| `opentelemetry-sdk` | `TracerProvider` / `MeterProvider` / `BatchSpanProcessor` + exporter | 较重 |

官方原话：

> The Noop implementation... A minimalist, **zero-dependency** implementation for
> instrumentations to use by default when the user doesn't install an instance.
> The API is designed to be **taken as a direct dependency by libraries**.

所以：

```python
from opentelemetry import trace

_tracer = trace.get_tracer("sec")      # 没装 sdk 时是 no-op
with _tracer.start_as_current_span("chat") as span:
    span.set_attribute("gen_ai.request.model", model)   # no-op 时也安全
```

| 用户装了什么 | 行为 | 开销 |
| --- | --- | --- |
| 只装 sec（含 `opentelemetry-api`） | 全部 no-op | 可忽略（函数调用） |
| 装 `opentelemetry-sdk` + exporter | 自动上报，**代码零改动** | 由 sdk 决定 |

**这就是「桥接很便宜」的根本原因**——不需要用户写 100 行事件映射。

## 语义约定：用 `gen_ai.*`，不要自造

OTel 已标准化 GenAI 属性。**必须对齐**，否则上报了但 Langfuse / Arize / Datadog 的
GenAI 面板看不到。

| 属性 | 值 | 说明 |
| --- | --- | --- |
| `gen_ai.operation.name` | `chat` / `invoke_agent` / `execute_tool` | span 类型 |
| `gen_ai.system` | `openai` / `anthropic` | 新旧名并存（新名 `gen_ai.provider.name`） |
| `gen_ai.request.model` | `deepseek-v4-pro` | 请求的模型 |
| `gen_ai.response.model` | 同上 | 实际响应的模型（可能不同） |
| `gen_ai.usage.input_tokens` | int | 旧名 `prompt_tokens` |
| `gen_ai.usage.output_tokens` | int | 旧名 `completion_tokens` |
| `gen_ai.usage.cache_read.input_tokens` | int | prompt cache 命中 |
| `gen_ai.usage.cache_creation.input_tokens` | int | cache 写入 |
| `gen_ai.tool.name` | `read` | 工具调用 |
| `gen_ai.request.reasoning.level` | `low`/`medium`/`high` | 推理强度 |
| `gen_ai.request.seed` / `stop_sequences` / `stream` | —— | 请求参数 |

**我们独有的信息用 `sec.*` 前缀**（不冲突）：

| 属性 | 说明 |
| --- | --- |
| `sec.tool.is_error` | 工具失败（OTel 没有标准位） |
| `sec.retrieve.status` | `ok` / `empty` / `failed` |
| `sec.retrieve.result_count` | 命中数 |
| `sec.turn` | 第几轮 |
| `sec.stop_reason` | `stop` / `max_steps` / `cancelled` / `handoff` |
| `sec.call.kind` | `chat` / `memory.extract` / `evaluation.judge` |

## 映射：事件 → span

| sec 事件 | OTel span | 关键 attributes |
| --- | --- | --- |
| `agent_start` / `agent_end` | root（`invoke_agent`） | `gen_ai.operation.name`、`sec.agent.name` |
| `turn_start` / `turn_end` | child | `sec.turn`、`sec.stop_reason` |
| `model_call` | child（`chat`） | `gen_ai.system`、`gen_ai.request.model`、`gen_ai.usage.*`、`sec.call.kind` |
| `tool_execution_start` / `end` | child（`execute_tool`） | `gen_ai.tool.name`、`sec.tool.is_error` |
| `retrieve_completed` | child（`retrieve`） | `sec.retrieve.status`、`result_count` |
| `span_start` / `span_end`（custom） | child | 用户的 attrs 原样透传 |
| `handoff` | span **event** | `from_agent` / `to_agent` |
| `session_after_compact` | span **event** | `tokens_before` / `tokens_after` |

**结构天然对得上**：我们的 `span_start` / `span_end` 已配对（`span()` 的设计），
OTel 的 span 也要求配对——**不需要额外状态机**。

**父子关系**：我们的 `Span.children` 树 → OTel 的 `context` 传播。用
`trace.use_span(parent)` 或 `start_span(..., context=parent_ctx)`。

## 映射：指标

| 我们的指标 | OTel 类型 | attributes |
| --- | --- | --- |
| `sec.llm.calls` | Counter | `gen_ai.system`、`gen_ai.request.model`、`sec.call.kind` |
| `sec.llm.latency_ms` | Histogram | 同上 |
| `sec.llm.tokens` | Counter | `gen_ai.token.type`（input / output / cache_read） |
| `sec.tool.calls` | Counter | `gen_ai.tool.name`、`sec.tool.is_error` |
| `sec.message.ttft_ms` | Histogram | —— |
| `sec.loop.turns` | Counter | `sec.stop_reason` |
| `sec.context.compactions` | Counter | —— |
| `sec.retrieve.hits` | Histogram | `sec.retrieve.status` |

**一个转换陷阱**：我们的 label 是 `tuple[tuple[str, str], ...]`（可哈希），
OTel 要求 `dict[str, str | int | float | bool]`——值不能是 tuple / None。

```python
# ✅
attrs = dict(event.labels)                      # tuple of pairs → dict
span.set_attribute(...)                         # 逐条
# ❌
meter.create_counter("x").add(1, event.labels)  # 类型不对
```

## 实现要点

```python
# observability/otel.py
try:
    from opentelemetry import metrics, trace
except ImportError:          # 没装 extra：attach_otel 变成 no-op
    trace = None
    metrics = None


def attach_otel(bus: EventBus, *, tracer_name: str = "sec") -> None:
    """把 hooks 事件桥接到 OTel api。没装 `opentelemetry-api` 时静默 no-op。"""
    if trace is None:
        get_logger(__name__).warning("opentelemetry-api not installed; attach_otel is a no-op")
        return
    tracer = trace.get_tracer(tracer_name)
    bridge = _OtelBridge(tracer, metrics.get_meter(tracer_name) if metrics else None)
    for name in (Event.AGENT_START, Event.TURN_START, Event.MODEL_CALL, ...):
        bus.on(name, bridge.handle)
```

**关键设计**：

| 点 | 做法 |
| --- | --- |
| 同步消费 | `bus.on` 默认按注册顺序同步调用——保证 span 的 start/end 顺序正确 |
| span 栈 | 用 `dict[span_id → otel_span]` 配对 start/end（和 `TraceRecorder` 同构） |
| 异常安全 | `try/except` 包住——**观测失败绝不影响业务**（和 `metrics` / `tracing` 一致） |
| 不重复 | 只消费事件，不新增打点 |

## 测试

```python
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

exporter = InMemorySpanExporter()
provider = TracerProvider()
provider.add_span_processor(SimpleSpanProcessor(exporter))
trace.set_tracer_provider(provider)

bus = EventBus()
attach_otel(bus)
await agent.run(...)

spans = exporter.get_finished_spans()
assert any(s.name == "chat" for s in spans)
chat = next(s for s in spans if s.name == "chat")
assert chat.attributes["gen_ai.request.model"]                 # 标准属性
assert "gen_ai.usage.input_tokens" in chat.attributes
```

`InMemorySpanExporter` 让测试**不需要起 collector**。

## 未实现

| 能力 | 状态 |
| --- | --- |
| `attach_otel(bus)` 基础桥接 | ✅ 已实现（`src/sec/observability/otel.py`） |
| 跨进程 `traceparent` 传播 | ❌ 单进程场景不需要 |
| OTel `Resource`（service.name） | ❌ sdk 层 |
| 自定义 GenAI 语义（如 `gen_ai.agent.description`） | ⏸ 等 OTel 规范稳定 |
| OTel Logs（替代我们的 `JsonFormatter`） | ❌ 我们的 JSON 日志已经够用 |


## 对应实现

> `src/sec/observability/otel.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 39 | `def otel_available` | `opentelemetry-api` 是否可用。 |
| 44 | `def attach_otel` | 把 hooks 事件桥接到 OTel API。**内部实现**，公开入口是 `attach(bus, otel=)`。 |

## 相关

- [[observability/观测总览]]（MOC）
- [[observability/attach]]（本地 metrics + tracing）
- [[observability/tracing]]（`Span` 数据模型 —— 和 OTel Span 同构）
- [[observability/metrics]]（指标定义）
- [[runtime/hooks]]（事件源）
