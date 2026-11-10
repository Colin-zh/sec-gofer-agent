---
tags: [evaluation, design]
所属模块: src/sec/evaluation/metric.py
status: implemented; 4 离线 + 3 LLM + 2 RAG 指标
---

# 指标（metric）

> 对应源码：`src/sec/evaluation/metric.py`（4 离线指标）+ `judges.py`（3 个 LLM 指标）
> 上游：[[evaluation/runner]]（把 `CaseRun` 喂进来）

## 职责

把「一次运行的产物」判定成一个**可比较的分数**（0~1）+ 通过与否 + 原因。

```python
@dataclass(frozen=True, slots=True)
class MetricResult:
    name: str
    score: float                  # 0~1，统一量纲（便于聚合）
    threshold: float = 0.5
    reason: str = ""              # 给人看的解释
    diagnosis: Diagnosis | None = None   # 给程序/自愈看的结构化诊断（见 [[evaluation/diagnosis]]）

    @property
    def passed(self) -> bool:
        return self.score >= self.threshold


class Metric(Protocol):
    name: str
    threshold: float
    async def measure(self, run: CaseRun) -> MetricResult: ...
```

## 为什么是「协议 + `async measure`」

| 方案 | 问题 |
| --- | --- |
| 一堆独立函数 `score_xxx(case) -> float` | 没有统一阈值/原因；报告层要 `if isinstance` |
| 基类继承 | 用户自定义指标被迫继承（耦合） |
| **Protocol + dataclass 结果** | 结构化满足即可；`MetricResult` 自带阈值与原因 |

**`async`**：LLM judge 要 `await`；规则式直接 return（零成本，但签名统一）。

## 统一的三个字段（抄 DeepEval）

| 字段 | 为什么必要 |
| --- | --- |
| `score: float` 0~1 | 可聚合（均分）、可排序、可画趋势 |
| `threshold` | 每个指标自己定「多少算过」（`Contains` 用 1.0，`GEval` 用 0.7） |
| `reason` | 失败时能看「为什么」——没有 reason 的评估等于只有红绿灯 |
| `diagnosis` | 让「分数低」能驱动动作（[[evaluation/remedy]] 自愈）；`None` = 这个指标不知道该怎么修 |

## 两层输出：`reason`（人读）vs `diagnosis`（程序读）

| 字段 | 谁消费 | 例子 |
| --- | --- | --- |
| `reason` | 报告 / 人 | `"回答里有 2 个说法找不到依据"` |
| `diagnosis.category` | **程序**（选哪个 Remedy） | `"unsupported_claim"` |
| `diagnosis.evidence` | 报告 | `("合同有效期 3 年",)` |
| `diagnosis.suggestion` | **模型**（塞回 prompt） | `"只用证据里的内容，不要推断"` |

详见 [[evaluation/diagnosis]]。

## 内置指标

### P0：四个离线指标（不调 LLM）

#### `ExactMatch`

```python
ExactMatch(normalize=True)      # 去首尾空白 + 折叠内部空白
```

`score = 1.0 if output == expected else 0.0`；`expected is None` → `score=0.0, reason="case 没有期望值"`。

#### `Contains`

```python
Contains(("中风险", "客户"))     # 全部出现才 1.0
```

`score = 命中片段数 / 总片段数`（部分命中给部分分，便于看进步）。

#### `Regex`

```python
Regex(r"^\d{4}-\d{2}-\d{2}$")    # 匹配 pattern → 1.0
```

#### `ToolCall`

```python
ToolCall(expected=("grep",), allow_extra=True)   # 必须调 grep，允许调别的
ToolCall(forbidden=("write", "bash"))            # 一个都不许调
ToolCall(expected=("read",), allow_extra=False)  # 只能调 read
```

**为什么单独有这个指标**：很多用例不关心文本，只关心「**该不该动手**」。

| 断言 | 用哪个 |
| --- | --- |
| 必须调用某个工具 | `ToolCall(expected=...)` |
| 不许调用某个工具（只读场景） | `ToolCall(forbidden=...)` |
| 恰好调用这些 | `ToolCall(expected=..., allow_extra=False)` |

### P1：三个 LLM 指标

#### `GEval`（自定义标准，抄 DeepEval）

```python
GEval(
    name="helpfulness",
    criteria="回答是否直接解决用户问题，不绕弯子",
    threshold=0.7,
)

# 或者直接给步骤（更可控、更稳定）
GEval(
    name="helpfulness",
    evaluation_steps=(
        "检查回答是否直接回应了用户的问题",
        "检查是否有与问题无关的铺垫",
        "检查是否给出了可执行的下一步",
    ),
    threshold=0.7,
)
```

**`criteria` 与 `evaluation_steps` 二选一**（对齐 DeepEval）：都传则 steps 胜。
`criteria` 会先让模型生成 3–4 条 steps，**结果缓存在 metric 实例上**（同一实例只生成一次）。

**和 DeepEval 的差异**：它用 token 概率加权算分；我们让模型**直接打 0~1**。
理由见决策 2。

#### `Faithfulness`（RAGAS）

```python
Faithfulness(threshold=0.8)
```

```text
① 把 output 拆成 claims（LLM）
② 逐个判「context 是否支持」（LLM，批量一次）
③ score = 支持数 / claims 数
```

`context` 优先用 `run.retrieval_context`（实际检索），没有时退回 `case.context`（goldens）。
两者都没有 → `score=0.0, reason="没有上下文可供核对"`（**不假装通过**）。

#### `AnswerRelevancy`（RAGAS）

```python
AnswerRelevancy(threshold=0.7, n_questions=3)
```

```text
① 从 output 反推 n_questions 个问题（LLM）
② 算这些问题与原 task 的 embedding 余弦相似度
③ score = 均值
```

**需要 embedder**：构造时传（`AnswerRelevancy(embedder=...)`）。

### P2：两个 RAG 检索指标

| 指标 | 判定 |
| --- | --- |
| `ContextPrecision` | context 里每个 chunk 是否「相关」→ 相关的是否排在前面（类似 MAP） |
| `ContextRecall` | `case.context`（goldens）的每个 claim 是否出现在实际 context 里 |

**为什么 P2**：需要 `Case.context` 标注（人写），搭数据集成本高；先让 P0/P1 跑起来。

### P3：两个元指标（成本 / 不变性）

这两类**不评价答案质量**，而是评价「这次运行的代价」和「结果的稳健性」——它们是 [[evaluation/bounds]] 放开 `model` / `temperature` 的前置条件。

| 指标 | 判定 | 依赖 |
| --- | --- | --- |
| `CostProfile` | 六个维度的成本画像（不是单一分数） | `Usage` 汇总 |
| `Invariance` | 同一批 case 在 N 种扰动下分数是否稳定 | `EvalConfig.samples > 1` |

#### `CostProfile`：六个维度，不是单一分数

```python
@dataclass(frozen=True, slots=True)
class CostProfile:
    tokens_in: int
    tokens_out: int
    cost_usd: float
    steps: int
    wall_clock_ms: int
    llm_calls: int
```

数据来源已经在 `RunResult` 里：`model_calls` / `aux_usage` / `session_totals`。

**为什么不是一个 0~1 的 `score`**：成本没有「绝对好坏」。归一化成单一分数需要定权重，而被测对象会往权重薄弱侧优化——见决策 7。

#### `Invariance`：测量「对偏差的依赖程度」

```text
固定选项顺序 → 0.72
打乱选项     → 0.48
───────────────────
Invariance   = 0.24（波动越大，说明越依赖位置偏差）
```

比「打乱一次然后看分数」有信息量得多：它**直接量化**了模型对偏差的依赖。

**为什么重要**：固定选项顺序会让「答案总在 B」变成一个混杂变量——模型可能靠位置拿到 60% 的分，而你以为它有 60% 的能力。

**注意**：扰动配置本身归 [[evaluation/bounds]] 的 `EvalConfig`（人定、一次评估内锁定），**不能**被 RSI 优化。否则最优策略就是「关掉打乱」。

## 关键决策

### 决策 1：不叫 `Scorer`，统一叫 `Metric`

原设计（`metric.py`）把「规则式」叫 scorer、「LLM 式」叫 judge。但两者在报告层完全一样
（都是 `score + passed + reason`），分两个抽象没收益。

**DeepEval 也是统一叫 Metric**，跟着走。

### 决策 2：G-Eval 不用 token 概率加权

| 方案 | 优点 | 缺点 |
| --- | --- | --- |
| A. token 概率加权（论文原版） | 分数更细、噪声更低 | **多数 OpenAI 兼容 API 不返回 logprobs**（DeepSeek 就不返回） |
| **B. 让模型直接打 0~1** | 通用、实现简单 | 分数粒度粗（模型倾向给整数） |

**选 B**，但要求模型**先输出 steps 判定再给分**（chain-of-thought），
这样 reason 有依据，分数也更稳定。

### 决策 3：指标失败不抛异常，返回低分

```python
# ❌ 抛异常 → 整个 case 的评估中断，其他指标拿不到结果
# ✅ 返回 score=0.0 + reason="judge 调用失败: ..."
```

**例外**：配置错误（比如 `AnswerRelevancy` 没给 embedder）在**构造时**就抛，不等运行时。

### 决策 4：LLM 指标用独立 `CallKind`

```python
with call_kind(CallKind.EVALUATION_JUDGE):
    ...
```

这样「评估花掉的钱」和「被测 Agent 花掉的钱」在 `model_calls` 里能分开统计。

**需要新增 `CallKind.EVALUATION_JUDGE`**（当前 9 类里没有）。

### 决策 5：成本用 Pareto 前沿，不用加权平均

```python
def dominates(a: CostProfile, b: CostProfile) -> bool:
    """a 支配 b：所有维度都不差，且至少一维严格更好。"""
```

| 方案 | 问题 |
| --- | --- |
| 加权平均（各维 0.5 归一化） | 权重是人定的 → 被测对象往权重薄弱侧优化；且「便宜 10 倍换 5% 质量」可能被判负 |
| **Pareto 前沿** | 没有权重可钻空子；保留「互不支配」的多个候选 |

代价：`Report.render()` 要支持多候选展示——`diff` 输出的不是一个「最好」的版本，而是一个**前沿集合**。

具体取舍场景见 [[evaluation/bounds]] 的决策 6。

### 决策 6：`Invariance` 是元指标，不是普通指标

它不 `measure` 单个 `CaseRun`，而是**跨多次运行**聚合（比较 N 次扰动的分数分布）。

所以协议上它和 `Metric` 不同：

| | `Metric` | `Invariance` |
| --- | --- | --- |
| 输入 | 一个 `CaseRun` | 一组 `CaseRun`（同 case、不同扰动） |
| 输出 | `MetricResult` | `InvarianceResult`（均分 + 标准差 + 波动） |
| 谁调用 | `evaluate()` 每个 case 一次 | `evaluate()` 全部跑完后一次 |

**不要**把它塞进 `Metric` 协议——否则 `measure(case_run)` 的单数签名要变成复数，所有 P0 指标都得改。

## 未实现

| 指标 | 状态 |
| --- | --- |
| `ExactMatch` / `Contains` / `Regex` / `ToolCall` | ⏸ P0 |
| `GEval` / `Faithfulness` / `AnswerRelevancy` | ⏸ P1 |
| `ContextPrecision` / `ContextRecall` | ⏸ P2 |
| `CostProfile` + `dominates()` | ✅ 已实现（`cost.py`） |
| `Invariance` + `InvarianceResult` | ✅ 已实现（`cost.py`） |
| Bias / Toxicity / Hallucination（DeepEval 内置） | ❌ 决定不做——护栏（第 8 课）已经能做，重复实现两套判定标准会打架 |
| `TaskCompletion` / `ToolCorrectness` 的完整版 | ❌ 用 `ToolCall` + `GEval` 组合替代 |
| 多模态指标 | ❌ |

## 参考分析

| 框架 | 借鉴 | 不抄 |
| --- | --- | --- |
| **DeepEval** | `Metric` 协议（score/threshold/reason）、G-Eval 的 criteria/steps 二选一 | token 概率加权（API 不支持） |
| **RAGAS** | faithfulness 的 claim 拆分判定、answer_relevancy 的「反推问题」 | 纯函数式（无阈值/原因） |
| **HELM** | 多维成本/效率指标并列报告，不合并成单分数 | 静态 benchmark 定位 |
| **EleutherAI lm-eval-harness** | 抗扰动与置信区间（`--num_fewshot` 多次采样） | 只面向静态模型，无 agent 概念 |

## 对应实现

> `src/sec/evaluation/metric.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 35 | `class Diagnosis` | 「为什么没通过」的机读版本 —— 三段各有一个消费者。 |
| 51 | `class MetricResult` | 一个指标在一个用例上的判定。 |
| 70 | `class Metric` | 指标协议：结构化满足即可，不必继承。 |
| 85 | `class ExactMatch` | 输出 == 期望（可选归一化空白与大小写）。 |
| 117 | `class Contains` | 输出包含**全部**关键片段。 |
| 151 | `class Regex` | 输出匹配正则（`search`，不要求整串匹配）。 |
| 173 | `class ToolCall` | 工具调用集合是否符合期望。 |

## 相关

- [[evaluation/评估总览]]（MOC）
- [[evaluation/bounds]]（`CostProfile` / `Invariance` 服务于哪条边界）
- [[evaluation/dataset]]（`CaseRun` 的结构）
- [[evaluation/runner]]（调用 `measure`）
- [[evaluation/report]]（聚合 `MetricResult`）
- [[llm/calls]]（`CallKind` 记账）
