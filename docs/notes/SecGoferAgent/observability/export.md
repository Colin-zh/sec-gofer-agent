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
4. **故障隔离但明确报告**：导出失败不重跑用户任务；队列有界、丢弃计数可见，失败以告警日志及 flush 报告反馈，不能只记不可见 debug 日志。

## 目标接口与代码讲解

```python
from dataclasses import dataclass
from typing import Protocol

@dataclass(frozen=True, slots=True)
class ExportReport:
    exported: int
    failed: int
    dropped: int
    errors: tuple[str, ...]

class Exporter(Protocol):
    async def flush(self) -> ExportReport: ...
    async def close(self) -> ExportReport: ...
```

这是目标契约，当前占位脚本尚不提供 Exporter。`flush` 报告已导出、失败和因容量限制丢弃的数量，合法空队列返回零计数；错误不是成功的空报告。`close` 在宿主关闭阶段释放导出连接，不能在每次 run 结束时关闭宿主共享 exporter。

导出模型输入、工具参数和文档内容前必须应用宿主允许的脱敏与内容策略，默认不能把完整任务资料发送到外部系统。事件记录关联 run/attempt/trace，观测数据不能代替 [[runtime/actions]] 的执行事实或 [[runtime/checkpoint]] 的恢复位置。

验证：不可用端点、队列溢出、关闭超时、敏感字段脱敏、错误报告计数与不重复执行用户动作。导出失败可影响观测健康状态，但不能伪装成 Agent 任务失败后自动重试。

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
