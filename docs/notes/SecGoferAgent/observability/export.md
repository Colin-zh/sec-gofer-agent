---
tags: [observability, design, export]
所属模块: src/sec/observability/export.py
---

# 可观测数据导出

> 对应源码：`src/sec/observability/export.py`（占位，未实现）。

## 职责（先看这个）

把 [[logging]] / [[metrics]] / [[tracing]] / [[metering]] 的**内存产物**导出到外部系统：

- OTel Collector（→ Jaeger / Grafana / Phoenix）
- Langfuse / LangSmith（LLM 专用观测）
- Prometheus 抓取端点

## 现状

**占位**。当前所有观测数据都留在进程内：

| 组件 | 产物 | 现状 |
| --- | --- | --- |
| metrics | `MetricsRegistry.snapshot()` | 结构化 tuple，可直接映射 OTLP |
| tracing | `TraceRecorder.span`（Span 树） | 已带 trace_id / span_id |
| metering | `UsageLedger.summary()` | 已有 prefix 聚合 |

数据形态是齐的，缺的只是「序列化到外部协议」。

## 设计要点（实现时参考）

1. **OTLP 映射**（优先级最高，生态标准）：
   - `Span` → OTel Span：`name` → name，`start_ms`/`duration_ms` → start/end，
     `trace_id` 32hex 已是 W3C 格式，直接可用
   - `gen_ai.*` attributes：`CallKind` → `gen_ai.operation.name`，
     `usage.input_tokens` → `gen_ai.usage.input_tokens`
2. **Prometheus 文本格式**：`MetricsRegistry.snapshot()` → exposition format
3. **可选依赖**：`opentelemetry-sdk` / `prometheus-client` 放 extra，不强耦合
4. **不阻塞主流程**：导出失败只记 debug 日志（与 `on_call` 回调同策略）

## 关键决策

| 方案 | 说明 | 结论 |
| --- | --- | --- |
| 自研协议 | 自定义 JSON | ❌ 生态无法消费 |
| **OTLP + Prometheus 标准** | 复用现成 exporter | ✅ P2-9 时实现 |
| 直接依赖 SDK | 强耦合 opentelemetry | ❌ 放 optional extra |

## 何时做

**P2-9（生态对接）**。前置条件已满足：trace_id 32hex 兼容 W3C、span 树已实现、metrics 有结构化 snapshot。

## 参考分析（只引开源框架）

| 框架 | 借鉴点 |
| --- | --- |
| **OpenTelemetry** | OTLP 协议 + `gen_ai.*` semconv |
| **Langfuse** | LLM 专用 observation 模型（span/generation/event） |
| **OpenInference** | span kind：LLM / CHAIN / TOOL / RETRIEVER / AGENT |

## 相关

- [[metrics]]（数据源）
- [[tracing]]（数据源）
- [[metering]]（数据源）
- [[观测总览]]（导航）
