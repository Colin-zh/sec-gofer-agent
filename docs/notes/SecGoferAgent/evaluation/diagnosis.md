---
tags: [evaluation, design, diagnosis]
所属模块: src/sec/evaluation/metrics/result.py
status: implemented
---

# 诊断（diagnosis）

> 归属：`MetricResult.diagnosis`（见 [[evaluation/metric]]）
> 消费方：[[evaluation/remedy]]（自愈）、[[evaluation/report]]（失败明细）

## 职责

把「分数低」变成「**哪里坏了 + 怎么修**」。

```python
@dataclass(frozen=True, slots=True)
class Diagnosis:
    category: str                   # 机器可判的类别
    evidence: tuple[str, ...] = ()  # 支撑判断的片段
    suggestion: str = ""            # 可执行的修复建议
```

**`Diagnosis` 与 `MetricResult` 现在都住在 `src/sec/evaluation/metrics/result.py`**（原 `metric.py` 已删）。

三段用途、`category` 开放字符串、`evidence` 存原文、`suggestion` 面向模型、无 diagnosis 不伪造——
这些决策不变。

## 与 `MetricResult` 的关系

`MetricResult` 对齐 ragas 后字段变为：

```python
@dataclass(frozen=True, slots=True)
class MetricResult:
    metric: str
    value: float                    # ← 原 score
    reason: str = ""
    traces: dict = {}               # ragas：input/output 审计
    status: Literal["scored", "skipped", "error"] = "scored"   # ← 新增
    diagnosis: Diagnosis | None = None
    threshold: float = 0.5
    lower_is_better: bool = False   # True 时 value <= threshold 算通过

    @property
    def passed(self) -> bool:
        if self.status != "scored":
            return False
        return self.value <= self.threshold if self.lower_is_better else self.value >= self.threshold
```

`skipped`（不适用，如无检索上下文）与 `error`（基础设施/解析失败）**不计入均分/通过率**，
报告分开统计（见 [[evaluation/report]]）。

## 内置指标的 category 标准值

| 指标 | category | 说明 |
| --- | --- | --- |
| `Faithfulness` | `unsupported_claim` | 无证据支撑的 claim |
| `ContextRecall` | `retrieval_miss` | 该检索到的没检索到 |
| `ContextRelevance` | `retrieval_noise` / `retrieval_ranking` | 全不相关 / 排名靠后 |
| `AnswerRelevancy` | `off_topic` | 跑题 |
| `ExactMatch` | `output_mismatch` | 输出与期望不符 |
| `StringPresence` | `missing_fact` | 缺关键片段 |
| `PatternMatch` / `JsonCorrectness` | `format_mismatch` | 格式不符 |
| `GEval` | `low_quality` | 质量低 |

> `ToolCall` 指标已删除（P3 由 `ToolCallAccuracy`/`ToolCallF1` 取代）；`Contains` 改名 `StringPresence`。

## 相关

- [[evaluation/metric]]（`MetricResult` 的宿主）
- [[evaluation/remedy]]（消费 `category` + `suggestion`）
- [[evaluation/report]]（渲染 `evidence`）
- [[evaluation/评估总览]]（MOC）
