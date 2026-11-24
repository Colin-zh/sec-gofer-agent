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

### 契约：「无法判定」不准有分

这是硬规则，写在这里是因为它是**静默失效**的主要来源（见 [[工程质量门禁]]）：

| 情形 | 必须返回 | 反例（不许） |
| --- | --- | --- |
| 模型输出**解析失败**（垃圾 JSON / 空响应） | `status="error"` + reason | `value=1.0`「无 claim」← 解析失败被当成「没事可核」 |
| 必需输入**空**（`response` 为空、检索为空） | `status="skipped"` + reason | `value=0.0`（看起来像「质量很差」） |
| 合法但**不适用**（无引用片段、参考工具调用与实调都为空） | `status="skipped"` + reason | `value=1.0`（空对空算满分） |
| 真的算出来是 0 | `status="scored"` `value=0.0` | — |

判断口诀：**「没数据」和「零分」不能共用一个 0；「解析失败」和「没事可核」不能共用一个 1。**

实现上，`_statements()` / `_claims()` 这类解析 helper **不要 `except Exception: return []`**——
那会把「后端返回垃圾」和「合法空列表」合并成同一条路。让异常冒泡，由 `runner._score`
统一兜成 `status="error"`。解析出来的结构若是空（合法但没内容），在 `ascore` 里返回
`status="skipped"`。

### 阈值的唯一入口：`_init_threshold()`

「阈值是否人配」**不能**用「值 != 0.5」判断（显式传 `0.5` 与没传无法区分）。
所有指标的构造器统一走一个入口：

```python
self._init_threshold(threshold, 0.8)     # 参数签名：threshold: float | None = None
```

规则：

| 情况 | `threshold` | `threshold_explicit` |
| --- | --- | --- |
| 没传（`None`） | 指标自带默认（`0.8` / `1.0` / `3.0`…） | 默认值 ≠ 0.5 时为 `True`（作者刻意的配） |
| 显式传，值与默认相同 | 传的值 | `True` |
| 内联指标在**类体**写 `threshold = 0.5` | 0.5 | `True`（`__init_subclass__` 认这个声明） |
| 内联指标什么都没写 | 0.5（继承基类） | `False` → 报告列入「未判指标」 |

**新增需要「显式性」的参数时照这个模式做**：`None` 哨兵 + `*_explicit` 标记 + 单一入口函数，
不要每处各写一套判断。

## 内置指标

指标的三向对照（sec · ragas · deepeval）见 [[evaluation/指标速查]]，计算逻辑见 [[evaluation/指标详解]]。要点：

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

## 可选列与样本类型（跑前校验的依据）

- `def required_columns` —— 内省 `ascore` 签名里的全部参数名。
- `def optional_columns` —— 其中声明为 `X | None` 的列。这些列缺失时指标自己返回
  `skipped`（`ExactMatch.ascore(reference: str | None, ...)`），所以跑前校验不该拦。
- `sample_type` —— `"single"` / `"multi"` / `None`。多轮指标（`ToolCallF1` / `ToolCallAccuracy`
  / `GoalAccuracyWithReference` 等 / `TopicAdherence`）显式声明；错配的后果是指标拿 `str` 当 `tuple` 用。

## prompt 访问器（`GeneticOptimizer` / `calibration.align` 的接线点）

- `def prompts` —— 本指标挂着的 prompt 对象（`{属性名: Prompt | SchemaPrompt}`），
  靠内省 `vars(self)`，**派生类不用改一行**。
- `def prompt_instructions` —— `{属性名: instruction}`，作优化器的种子。
- `def set_instructions` —— 批量改写 instruction，只改实例；出现未知 key 直接 `KeyError`。

```text
Faithfulness().prompts()   → {"statement_prompt": ...}
SummaryScore().prompts()   → 3 个
GEval().prompts()          → {}（拼字符串调 ask，没有 prompt 对象）
```

## 相关

- [[evaluation/评估总览]]（MOC）
- [[evaluation/指标速查]]（分类逻辑与三向对照）
- [[evaluation/指标详解]]（对齐决策与命名映射）
- [[evaluation/dataset]]（样本列）
- [[evaluation/diagnosis]]（`Diagnosis` 三段）
- [[prompt/提示词总览]]（指标 prompt 组件）
