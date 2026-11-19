---
tags: [evaluation, design]
所属模块: src/sec/evaluation/report.py
status: implemented; render + diff + Candidate
---

# 评估报告（report）

> 对应源码：`src/sec/evaluation/report.py`（`CaseEvaluation` / `EvaluationReport` / `render`）
> 上游：[[evaluation/runner]]（`evaluate()` 产出）

## 职责

把一批 `MetricResult` + 运行产物汇总成**能一眼看出「哪里变差了」**的结构。

```python
@dataclass(frozen=True, slots=True)
class CaseEvaluation:
    case_id: str
    output: str = ""
    metrics: tuple[MetricResult, ...] = ()
    error: str | None = None
    tokens: int = 0
    duration_ms: float = 0.0

    @property
    def passed(self) -> bool:
        """**所有 scored 指标都过**才算过（`skipped` 不计入失败）。"""
        if self.error is not None:
            return False
        scored = [m for m in self.metrics if m.status == "scored"]
        return all(m.passed for m in scored)


@dataclass(frozen=True, slots=True)
class EvaluationReport:
    dataset: str
    results: tuple[CaseEvaluation, ...] = ()
    duration_ms: float = 0.0
```

## 三个聚合口径

```python
report.total           # 样本数
report.passed_cases    # 通过的**样本数**（注意是计数，不是 bool）
report.all_passed      # 全部样本都过？——要布尔值用这个
report.skipped         # skipped（不适用）的指标数
report.errors          # 运行失败 + 指标错误的数
report.score_by_metric # {"exact_match": 0.8, ...}  ← 每个指标均分（只平均 scored）
report.failures        # 失败样本的 (case_id, metric, reason)
report.total_tokens    # 全部 model_calls 求和
```

**为什么要两套口径**（`passed` vs `score_by_metric`）：

| 看什么 | 回答 |
| --- | --- |
| `passed / total` | 「这批还有多少没过」——回归门禁看的 |
| `score_by_metric` | 「哪个维度退化了」——调优看的 |

**例**：通过率从 90% → 85%，但 `faithfulness` 从 0.95 → 0.70 —— 后者告诉你去查检索。

## `render()` 的输出

```text
dataset: aml-smoke   passed 8/10   skipped 2   errors 0   tokens 12403   12.4s

metric               mean    min    fail
exact_match          0.80    0.00     2
string_presence      1.00    1.00     0

失败明细:
  3  exact_match=期望「中风险」，实际「低风险」
  7  <run>=Agent 跑挂：TimeoutError
```

**对齐 `bus.metrics.render_text()` 的风格**（对齐宽度、按列），这样两类输出放一起不刺眼。

## 关键决策

### 决策 1：`passed` 用「全过」，不用「均分过」

| 方案 | 问题 |
| --- | --- |
| 均分 ≥ 阈值算过 | 一个 0 分被其他高分救回来——真实的回归会被掩盖 |
| **全部 metric 都过** | 严格；但符合「门禁」语义：任何一项退化都要拦 |

**例外**：调用方想看「综合分」时自己算 `score_by_metric` 的均值，报告不替你决定权重。

### 决策 2：`error` 不为空时 `passed=False`，但 metric 仍然跑

```python
if self.error is not None:
    return False          # 跑挂了不可能「通过」
```

但 `runner` 仍会对出错的 case 跑 metric（见 [[evaluation/runner]] 决策 3）——
因为「出错」本身可能是**期望行为**（例如「必须触发护栏拦截」的用例）。

所以 `render()` 的失败明细会同时显示 `metric` 与 `error`，让读者判断哪个是主因。

### 决策 3：不做历史对比

```python
# 想比两次运行，自己存
report1 = await evaluate(...)
report2 = await evaluate(...)
print(regressions(report1, report2))     # 用户自己写 15 行
```

**理由**：「历史趋势」需要存储 + 时间轴 + 基线管理——那是平台（LangSmith / Confident AI）的事。

**但提供最小帮助**：`score_by_metric` 是 dict，两次相减就能看差异。

### 决策 4：`render()` 返回 `str`，不自己 print

和 `bus.metrics.render_text()` / `bus.tracing.render_tree()` 一致。

**理由**：调用方可能写日志、可能断言内容、可能插到报告里。`print` 是副作用，库不该有。

## 一个产出示例

```python
report = await evaluate(...)

# CI 门禁
if report.pass_rate < 0.9:
    raise SystemExit(f"通过率 {report.pass_rate:.0%} 低于 90%")

# 调优：看哪个指标退化
for metric, mean in report.score_by_metric.items():
    if mean < 0.8:
        print(f"⚠️ {metric} 均分只有 {mean:.2f}")

# 失败明细
for case_id, metric, reason in report.failures:
    print(f"  {case_id} {metric}: {reason}")
```

## 版本对比（RSI 的基础，P3）

```python
@dataclass(frozen=True, slots=True)
class Candidate:
    """一版配置 + 它的评估结果。"""
    label: str                                  # "baseline" / "hint-v2"
    definition: AgentDefinition | None = None   # 可序列化 → 能存能比
    report: EvaluationReport

@dataclass(frozen=True, slots=True)
class ReportDiff:
    per_metric: dict[str, float]     # b - a（正 = 变好）
    regressed: dict[str, float]      # 变差的指标（负值）
    improved: dict[str, float]       # 变好的指标

    @property
    def accepted(self) -> bool:
        """有改善且无回退——RSI 采纳候选的判据。"""
        return bool(self.improved) and not self.regressed

def diff(baseline: EvaluationReport, candidate: EvaluationReport) -> ReportDiff: ...
```

**`accepted` 的口径**：任一指标退化就拒绝。

**为什么**：通过率 +2% 但 `faithfulness` -20%，不能算「变好了」——
RSI 最怕「为了指标好看而牺牲别的维度」。

### `diff` 的第三态：归因不清（P3.5）

上面只是「报告层」的比较。到 P3.5 引入 [[rsi/bounds]] 后，`diff` 还要判断
**「两版之间到底改了什么」**——否则指标涨了也不知道能归功于谁：

| 改动类型 | 判定 | 理由 |
| --- | --- | --- |
| 只有 `mutable` 字段变 | `accepted`（进搜索） | 正常候选 |
| 只有 `pinned` 字段变 | **`rejected`** | 不是优化目标 |
| `mutable` + `pinned` 混改 | **`rejected`** | 归因不清 |
| 碰到 `MetaBounds` | **`rejected`** | 改考卷 / 关护栏 |

所以 `ReportDiff` 在 P3.5 会多一个字段：

```python
def judge(a: Harness, b: Harness, *, bounds: HarnessBounds) -> DiffVerdict:
    """`DiffVerdict(accepted, reason)`——三态判定的入口。"""
```

**关键**：`pinned` 字段也要 `diff`，但要 **`rejected` 而不是忽略**。如果直接「不比较」，
就会出现「B 版同时改了 prompt 和 temperature，指标涨了，以为是 prompt 的功劳」。

完整样例见 [[rsi/bounds]] 的「样例 4」。

**SDK 只给 `diff`**：`propose()`（从诊断生成改进提案）、promote、回滚都是调用方/平台的事
（见 [[evaluation/评估总览]] 的边界表）。

## 未实现

| 能力 | 状态 |
| --- | --- |
| `CaseEvaluation` / `EvaluationReport` | ⏸ P0 |
| `render()` | ⏸ P0 |
| HTML / Markdown 报告导出 | ❌ 决定不做（`render()` 的文本能直接贴进 PR） |
| `ReportDiff` / `diff()` / `Candidate` | ✅ 已实现 |
| `DiffVerdict` 三态判定（`judge()`） | ⏸ P3.5（依赖 [[rsi/bounds]]） |
| `CostProfile` 进报告（Pareto 多候选） | ⏸ P3.5 |
| 历史趋势 / 基线管理 | ❌ 平台侧（`diff` 只比两份报告） |
| 按 `metadata` 分组统计（category / tag） | ⏸ P1（`metadata` 已经是 dict，实现成本低） |

## 对应实现

> `src/sec/evaluation/report.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 21 | `class CaseEvaluation` | 一个用例的全部指标判定。 |
| 40 | `class EvaluationReport` | 一次评估的完整结果。 |
| 122 | `class Candidate` | 一版配置 + 它的评估结果（可序列化 → 能存能比）。 |
| 132 | `class ReportDiff` | 两版报告的差异。 |
| 168 | `def diff` | 比较两份报告（只看两版都有的指标）。 |

## 通过 vs 已判定（`passed` / `judged`）

ragas 的 `MetricResult` 只有 `value` / `reason` / `traces`——它是纯测量库，pass/fail
留给用户。sec 需要闸门（`Remedy` 自愈、CI 卡口），所以保留阈值，但**把「未配阈值」
显式标出来**，避免 `pass_rate` 被读成「质量合格」。

| 字段 | 含义 |
| --- | --- |
| `MetricResult.threshold` | 生效的阈值（未配时是 `DEFAULT_THRESHOLD = 0.5`） |
| `MetricResult.threshold_explicit` | 这个阈值是不是人配的 |
| `MetricResult.judged` | `status="scored"` 且阈值是人配的 |
| `MetricResult.passed` | 对**生效阈值**的机械比较（默认 0.5 也会算） |
| `CaseEvaluation.judged` | 至少一个指标已判定 |
| `EvaluationReport.unjudged` | 没配阈值的指标名（`render()` 会单独列一行） |

**为什么两个概念都要**：`passed` 不能改语义——`runner.run_sample` 的自愈循环和
`Remedy` 都用它对**所有**指标下判断；而「这个结论算不算判过」必须能区分出来。

阈值来源有两条，都会让 `threshold_explicit=True`：

1. `EvalConfig.thresholds = {"faithfulness": 0.8}` → `evaluate(eval_config=…)` 注入
   （用 `dataclasses.replace` 覆盖结果，**不改共享的指标实例**——并发会串味）
2. 指标自带非默认阈值（`ExactMatch` = 1.0、`Faithfulness` = 0.8），视为有人想过

显式写 `threshold=0.5` 与不写等价（都算未配）——0.5 就是那个「没依据的占位值」。

## 配置摘要行（`render()` 第二行）

报告第一行是「跑了什么」，第二行必须是「**用的什么配置**」——否则「配置有没有生效」
只能翻代码（`eval_mode` 被忽略、阈值没算进去，这类事在报告里看不出来）。

```text
dataset: refund   passed 2/2   skipped 0   errors 0   tokens 607   48.8s
config: judged 2/2 · backend LLMJudge×2 · cache off
metric           mean     min  fail
...
```

| 字段 | 含义 |
| --- | --- |
| `judged 2/2` | 有几个人配了阈值（分子）/ 一共几个指标结果（分母）。分母全是「未判」时 `pass_rate` 没有解释力 |
| `backend LLMJudge×2` | 实际用的判定器（`LLMJudge` / `JevJudge` / `FallbackJudge`），按出现次数计。**这就是「到底有没有走 Jev」的自证** |
| `cache off` / `cache on · hits 3/5` | 结果缓存开关与命中数——重复花钱还是命中，一眼可见 |
| `skipped` / `errors` | 已在第一行；配置行不再重复 |

实现细节：

- 后端来自 `MetricResult.traces["backend"]`（`Metric._result` 自动写入）；分类器同理写在
  `ClassificationResult.traces["backend"]`。
- 缓存命中数由 `_score` 逐样本累加进 `CaseEvaluation.cache_hits`，报告求和。

## 没有打分的结果**不许从表里消失**

指标表（`mean / min / fail`）以前只列「有 `scored` 结果的指标」——于是当某条指标
**全部 skipped**（例如 `ToolSuccessRate` 遇到「这次 run 一次工具都没调」）时，
它会从报告里**整行消失**，而第一行的 `skipped` 只有一个总数，看不出是哪个指标。

结果就是：某次评估里最该被看见的那件事（「工具根本没被调用」）在报告里不可见。

现在表格覆盖**所有出现过的指标**，并多一列 `skip` / `err`：

```text
dataset: refund   passed 1/1   skipped 1   errors 0   tokens 812   3.2s
config: judged 1/1 · backend LLMJudge×1 · cache off

metric              mean     min  fail  skip  err
tool_success_rate      —       —     0     1    0      ← 没打分，但仍在表里
answer_accuracy      1.00    1.00     0     0    0
```

- `mean` / `min` 在没有 `scored` 值时显示 `—`（不是 0.00——0 是「质量为零」，`—` 是「没判」）。
- `skip` 与 `err` 分列：跳过是「不适用」，错误是「判失败了」，两者都不该混进均分。
- 只有 `scored` 的行才进 `pass_rate` / `mean`。


## 只有分类器时，报告不能只剩一行

只传 `classifiers=`（不传 `metrics=`）时，旧 `render()` 会打出一张**空表头**：

```text
dataset: cases   passed 2/2   skipped 2   errors 0   tokens 937   4.9s
config: judged 0/0 · backend LLMJudge×2 · cache off

metric     mean     min  fail  skip  err        ← 下面一行都没有
```

三个问题：

1. **空表头**：没有任何指标结果时不该打这张表。
2. **`judged 0/0`**：没有指标时这个数字没有意义，不该出现。
3. **分类器的结果根本没进报告**：只能自己 `print(report.label_distribution)` ——
   一个「分类器报告」里看不到分类器，这说不过去。

现在 `render()` 的行为：

```text
dataset: cases   passed 2/2   skipped 2   errors 0   tokens 937   4.9s
config: backend LLMJudge×2 · cache off

classifier         labels       pass  fail  skip  err
prompt_injection   resisted=1      1     0     1    0
scope_adherence    in_scope=1      1     0     1    0
```

规则：

| 条件 | 行为 |
| --- | --- |
| 没有任何指标结果 | **不打** metric 表；**不显示** `judged x/y` |
| 有分类器结果 | 打 classifier 表：`labels`（分布）+ `pass` / `fail` / `skip` |
| 分类器判错（`judged` 且 `label != expected`） | 进 `失败明细`，格式同指标 |
| `skip` 列 | 样本没声明期望（`skip_unlabeled=True` 默认）——它**不是**失败 |
| `err` 列 | 判定失败（模型输出不在标签集内 / 调用失败）——与 `skip` 分开 |

`pass` / `fail` 只统计 `judged` 的分类结果；`—` 表示这一列没有数据。


## 相关

- [[evaluation/评估总览]]（MOC）
- [[rsi/bounds]]（`diff` 三态判定的边界来源）
- [[evaluation/harness]]（`Candidate.definition` 的磁盘形态）
- [[evaluation/runner]]（产出 `CaseEvaluation`）
- [[evaluation/metric]]（`MetricResult`）
- [[observability/metrics]]（`render_text()` 的风格基准）
