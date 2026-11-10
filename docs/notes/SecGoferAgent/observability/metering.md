---
tags: [observability, design, metering]
所属模块: src/sec/observability/metering.py
---

# 用量账本（UsageLedger）

> 对应源码：`src/sec/observability/metering.py`。

## 职责（先看这个）

把「一次 run 内所有 LLM 调用记录」聚合成可读的账：

- 按 **kind** 看单项成本（`memory.extract` 花了多少 token）
- 按 **前缀** 看子系统成本（`memory.*` 总共多少）
- 区分 **主对话** 与 **辅助调用**

```python
ledger = UsageLedger()
ledger.record(ModelCallRecord(kind="chat", usage=Usage(input_tokens=88, output_tokens=47)))
ledger.record(ModelCallRecord(kind="memory.extract", usage=Usage(input_tokens=900, output_tokens=120)))

len(ledger.aux_calls)   # 1（排除 chat）
ledger.summary()        # {"chat": {...}, "memory.extract": {...}}
ledger.prefix()         # {"chat": {...}, "memory": {...}}
```

## 核心抽象（重点代码 + 说明）

```python
@dataclass
class UsageLedger:
    _items: list[ModelCallRecord]

    def record(self, call: ModelCallRecord) -> None: ...

    @property
    def calls(self) -> tuple[ModelCallRecord, ...]:
        """全部调用（含主对话）。"""

    @property
    def aux_calls(self) -> tuple[ModelCallRecord, ...]:
        """辅助调用（排除 chat）。"""

    def summary(self) -> dict[str, dict[str, Any]]:
        """按 kind 聚合：calls / input_tokens / output_tokens / cost_usd。"""

    def prefix(self) -> dict[str, dict[str, Any]]:
        """按命名空间前缀聚合：chat / context / memory / procedural / guardrails。"""
```

- 数据来源：provider 的 `on_call` 回调（见 [[calls]]），**主辅统一**，无第二套路径。
- 落点：`RunResult.model_calls`（全量）+ `RunResult.aux_usage`（过滤后）。

## 关键决策（含方案对比）

### 决策 1：账本只做「聚合」，不做「采集」

采集在 provider（`on_call`），账本只累加。好处：

- 采集一次实现，账本可换（未来换成 metrics registry 直接吃 `ModelCallRecord`）；
- 账本无 I/O、无锁（单 run 单协程），可安全用于并发 run。

### 决策 2：同时提供 `summary()` 与 `prefix()`

| 视图 | 回答的问题 |
| --- | --- |
| `summary()` | 「记忆抽取一共花了多少？」 |
| `prefix()` | 「记忆系统整体（抽取 + 门控 + 写入）花了多少？」 |

命名空间式 kind（`memory.extract`）让前缀聚合天然可行——这是选 `memory.extract` 而不是扁平 `extract` 的原因。

### 决策 3：`None` 不参与求和

```python
acc["input_tokens"] += call.usage.input_tokens or 0
```

`Usage` 的 `None` 表示「provider 未报告」（见 [[usage]]），聚合时按 0 处理，但**不会伪造数据**——单项 `Usage` 里仍然是 `None`。

## 参考分析（只引开源框架）

| 框架 | 借鉴点 |
| --- | --- |
| **OTel Metrics** | counter/histogram 按 attribute（=kind）分桶，前缀标签聚合 |
| **Langfuse** | 按 `name`（调用名）聚合成本，支持按 session/user 下钻 |
| **pi** | usage entries 带 kind，聚合在后端查询层 |

## 对应实现

> `src/sec/observability/metering.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 18 | `class UsageLedger` | 收集一次 run 内的全部模型调用，并按 kind / 前缀聚合。 |

## 相关

- [[calls]]（`ModelCallRecord` / `CallKind` 定义）
- [[runner]]（装配 `UsageLedger` 与 `on_call`）
- [[hooks]]（`ModelCallEvent` 事件）
- [[usage]]（`Usage` 字段语义）
- [[观测总览]]（导航）
