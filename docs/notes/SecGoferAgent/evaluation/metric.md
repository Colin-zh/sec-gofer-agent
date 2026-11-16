---
tags: [evaluation, design]
所属模块: src/sec/evaluation/metrics/
status: implemented; 指标协议 + 全部指标
---

# 指标（metric）

> 对应源码：`src/sec/evaluation/metrics/`（`base.py` 协议 / `result.py` 结果 / `collections/` 指标）
> 上游：[[evaluation/runner]]（把样本喂进来）

## 职责

把「一次运行的产物」判定成一个**可比较的分数** + 通过与否 + 原因。

```python
class Metric:
    name: str
    threshold: float = 0.5
    async def ascore(self, **columns) -> MetricResult: ...   # 子类用显式命名参数声明所需列
```

- **签名即契约**：`required_columns()` 内省 `ascore` 的参数名（ragas 新版风格，无显式声明）。
- `score()` 是同步包装（`asyncio.run`），async 上下文里用 `ascore`。

## 结果对象 `MetricResult`

```python
@dataclass(frozen=True, slots=True)
class MetricResult:
    metric: str
    value: float                    # 0~1（对齐 ragas 的 value，原 score）
    reason: str = ""
    traces: dict = {}               # ragas：input/output 审计
    status: Literal["scored", "skipped", "error"] = "scored"
    diagnosis: Diagnosis | None = None
    threshold: float = 0.5
    lower_is_better: bool = False   # True 时 value <= threshold 算通过（如 NoiseSensitivity）

    @property
    def passed(self) -> bool:
        if self.status != "scored":
            return False
        return self.value <= self.threshold if self.lower_is_better else self.value >= self.threshold
```

**三态**：`scored` 计入均分/通过率；`skipped`（不适用）与 `error`（judge/解析失败）不计入，
报告分开统计。指标失败**不抛异常**——返回 `status="error"` + reason，不中断整批。

## 内置指标

全部指标的归类、计算逻辑与 ragas 对照见 [[evaluation/指标清单]]。要点：

- 指标统一放在 `metrics/collections/`（ragas 对齐指标 + sec 新增指标，不再分 `extras`）。
- 判定型指标收 `judge: Judge`（`LLMJudge` / `JevJudge`）；混合型指标收 `provider`（生成）+ `judge`（判定，默认 `LLMJudge(provider)`）。
- `GEval` 与 `discrete_metric` / `numeric_metric` / `ranking_metric` 同属「自定义指标入口」（工厂，非特定指标）。

> 命名映射：`Contains` → `StringPresence`；`ToolCall` 已删除（由 `ToolCallAccuracy`/`ToolCallF1` 取代）；
> sec 旧 `ContextPrecision`（chunk-vs-问题）→ `ContextRelevance`，ragas 的 `ContextPrecision`（带参考）另立为 `ContextPrecisionWithReference`。

## 关键决策

### 决策 1：`ascore(**columns)` 而非 `measure(CaseRun)`

对齐 ragas 新版：指标签名本身声明所需列，runner 内省签名从样本取列。好处是**和 ragas 指标 1:1 对照移植**。

### 决策 2：`score` → `value`，新增 `status` 三态

对齐 ragas `MetricResult.value`；用 `status` 区分「真低分 / 不适用 / 出错」，替代之前「无上下文返回 1.0、
judge 失败返回 0.0」的隐式语义（会把跳过混成高分、把基础设施故障混成质量退化）。

### 决策 3：失败不抛异常，返回 `status="error"`

judge 调用失败 / JSON 解析失败 → `value=0.0 + status="error"`，报告能区分「judge 挂了」和「真答错了」。

## 相关

- [[evaluation/评估总览]]（MOC）
- [[evaluation/指标清单]]（对齐决策与命名映射）
- [[evaluation/dataset]]（样本列）
- [[evaluation/diagnosis]]（`Diagnosis` 三段）
- [[prompt/提示词总览]]（指标 prompt 组件）
