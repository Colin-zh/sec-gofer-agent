---
tags: [evaluation, design]
所属模块: src/sec/evaluation/sample.py
status: implemented
---

# 评估样本（sample）

> 对应源码：`src/sec/evaluation/sample.py`
> 下游：[[evaluation/runner]]（跑它填它）、[[evaluation/metric]]（打分读它）

## 职责

数据模型与 ragas 对齐（见 [[evaluation/指标清单]]）：**一个样本对象同时承载「静态期望」与「动态产物」**，
用「填了哪些列」区分，不再分 `Case`/`CaseRun` 两类。

```python
@dataclass(frozen=True, slots=True)
class SingleTurnSample:
    user_input: str | None = None                    # = task
    response: str | None = None                      # = output（跑完填）
    retrieved_contexts: tuple[str, ...] | None = None  # 实际检索（跑完填）
    reference_contexts: tuple[str, ...] | None = None  # goldens
    reference: str | None = None                     # = expected
    rubric: dict[str, str] | None = None
    multi_responses: tuple[str, ...] | None = None

@dataclass(frozen=True, slots=True)
class MultiTurnSample:
    user_input: tuple[HumanMessage | AIMessage | ToolMessage, ...]  # 会话消息流
    reference: str | None = None
    reference_tool_calls: tuple[ToolCall, ...] | None = None        # 期望工具（含 args）
    rubric: dict[str, str] | None = None
    reference_topics: tuple[str, ...] | None = None

@dataclass(frozen=True, slots=True)
class EvaluationDataset:
    name: str
    samples: tuple[SingleTurnSample | MultiTurnSample, ...] = ()

@dataclass(frozen=True, slots=True)
class SampleRun:
    sample: SingleTurnSample                       # 已填 response / retrieved_contexts
    conversation: MultiTurnSample | None = None    # 从 RunResult.messages 派生（工具轨迹）
    model_calls: tuple[ModelCallRecord, ...] = ()
    duration_ms: float = 0.0
    error: str | None = None
```

## 关键决策

### 决策 1：一刀切删除 `Case`/`CaseRun`，对齐 ragas 列名

`task→user_input`、`expected→reference`、`context→reference_contexts`、
`output→response`、`retrieval_context→retrieved_contexts`、`expected_tools→reference_tool_calls`。

「静态 vs 动态」不再用两个类表达，而是同一类的「部分填充 vs 填满」——数据集里的样本只填
input+golden 列，`run_sample()` 跑完填 `response`/`retrieved_contexts` 等产物列。

### 决策 2：`SampleRun` 是 sec 的扩展（ragas 没有）

ragas 假设样本已填好、只负责打分；sec 要「先跑再评」，所以 `run_sample()` 的产物
（`model_calls`/`duration_ms`/`error` + 派生的 `conversation`）单独挂在 `SampleRun`，不污染样本列。

### 决策 3：`conversation` 承载工具轨迹（不再丢参数）

`_collect_tool_calls` 之前只抽工具名；现在从 `RunResult.messages` 派生 `MultiTurnSample`，
`AIMessage.tool_calls` 带 `ToolCall(name, args)`，供 P3 的 `ToolCallAccuracy`/`ToolCallF1` 用。

### 决策 4：`retrieved_contexts` 与 `reference_contexts` 分开

| 字段 | 来源 | 谁用 |
| --- | --- | --- |
| `retrieved_contexts` | **实际检索**（`retrieve_completed` 事件采集） | `Faithfulness` / `ContextRelevance` |
| `reference_contexts` | **人标注 goldens** | `ContextEntityRecall`（P2）等 |

不再有「实际检索为空时隐式回退到 goldens」——空就空，指标按目的判 `skipped`/`failed`。

## 容器操作（`EvaluationDataset`）

**`def split(test_size=0.2, *, seed=42, stratify_key=None)`** —— 拆成 `(train, test)`。

`seed` 固定 → 同一数据永远拆出同样两份。**校准集拆分、合成集分家都靠它**：
不可复现的拆分会让 κ / `pass_rate` 变成噪声。`stratify_key` 传字段名（如
`"reference"`）做分层，单元素层不拆（拆了 train 或 test 就空）。

**`classmethod from_rows(name, rows, *, column_map=None, kind="single")`** ——
CSV / JSON 行直接构造数据集。`column_map` 把自定义列名映射到标准列名；
**未声明的列直接报错**（防拼写错误静默丢数据）。

## 跑前校验（`evaluation/validation.py`）

`runner._score` 是「内省 `required_columns()` → 按名取值 → `None` 也照传」，
所以三类**数据集配置错误**原本会伪装成「指标失败」：漏填列、列名拼错、
单轮指标配多轮样本。`evaluate()` / `run_sample()` 入口先跑 `validate_metrics()`，
不合规**直接抛 `ValueError`**（带样本序号和缺哪列）。

两条豁免：

| 豁免 | 理由 |
| --- | --- |
| `RUNTIME_FILLED = {response, retrieved_contexts}` | 单轮样本跑完才填，输入本来就空 |
| `Metric.optional_columns()`（`ascore` 声明为 `X \| None` 的列） | 指标自己会返回 `skipped`，拦它就是误报 |

`Metric.sample_type`（`"single"` / `"multi"` / `None`）由多轮指标显式声明，
用于抓「单轮样本配 `ToolCallF1`」这类错配——错配的后果是指标拿 `str` 当 `tuple` 用，
崩在指标内部而不是入口。

## 相关

- [[evaluation/评估总览]]（MOC）
- [[evaluation/指标清单]]（对齐决策与命名映射）
- [[evaluation/metric]]（消费样本列）
- [[evaluation/runner]]（生产 `SampleRun`）
- [[runtime/runner]]（`RunResult` 的结构）
