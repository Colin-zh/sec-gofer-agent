---
tags: [deepeval, design, plan, evaluation]
所属模块: src/sec/evaluation/
status: 设计（未实现）
---

# deepeval 借鉴规划（15 项）

> 📝 **设计文档，尚未实现**。
>
> 上一轮的 [[ragas借鉴规划]] 把「指标公式」这条线补齐了。这一轮按**框架层**重排优先级：
> **deepeval 为主，ragas 为辅**。

## 定位差异（为什么换主参照）

| | ragas | deepeval |
| --- | --- | --- |
| 形态 | 指标库（纯测量） | **评测框架**（测量 + 断言 + CI + 数据集 + 优化器 + 分类器） |
| 指标 | 33 个（已全部对齐） | 50+，公式层与 ragas 高度重叠 |
| 独有 | — | 测试即代码、成对比较、会话模拟、DAG 判定、分类器、结果缓存 |

具体三个错配（这不是审美问题）：

| 错配 | ragas 的表达 | deepeval 的表达 | sec 真正需要的 |
| --- | --- | --- | --- |
| **多轮** | `user_input: tuple[HumanMessage\|AIMessage\|ToolMessage]`，工具调用挂在某条 AI 消息上 | `turns: list[Turn]`，每 turn 自带 `tools_called` / `retrieval_context` / `latency_ms` / `interrupted` | HITL / 子 run / 工具循环要 **per-turn 归属** |
| **进 CI** | `evaluate()` 返回分数，pass/fail 交给用户 | `assert_test()` → pytest 断言，`flaky` 不阻塞 | 评估是**闸门**（自愈 / CI / RSI 采纳） |
| **安全判定** | 只有 `value: float` | `Metric`（分数）+ **`Classifier`**（标签） | 「拒绝/澄清/升级」压成 0.62 分就丢语义 |

**不推翻的部分**：指标公式、`Judge`/`JevJudge`、`llm/cache.py`、`calibration.py`、`synthesis.py`、`rsi/`。

## 实施状态

| #   | 能力                                           | 优先级    | 改动面 | 落点                           | deepeval 位置                                     |
| --- | -------------------------------------------- | ------ | --- | ---------------------------- | ----------------------------------------------- |
| ①   | 数据模型对齐（`Turn` / `expected_labels` / `flaky`） | **P0** | 大   | `evaluation/sample.py`       | `test_case/`                                    |
| ②   | 分类器原语                                        | **P0** | 中   | `evaluation/classifiers/`  | `classifiers/`                                  |
| ③   | 断言层 + `flaky`                                | **P0** | 小   | `evaluation/assertions.py`   | `evaluate/evaluate.py`                          |
| ④   | arena 成对比较                                   | **P0** | 中   | `evaluation/arena.py`        | `metrics/arena_g_eval/` + `evaluate/compare.py` |
| ⑤   | 会话模拟器                                        | **P1** | 大   | `evaluation/simulator.py`    | `simulator/`                                    |
| ⑥   | DAG 指标 → `Diagnosis`                         | **P1** | 中   | `metrics/collections/dag.py` | `metrics/dag/`                                  |
| ⑦   | **指标名册对齐**（deepeval 全保留，+22）                 | **P1** | 大   | `metrics/collections/`       | `metrics/*`                                     |
| ⑧   | 指标结果级缓存                                      | **P1** | 小   | `evaluation/cache.py`        | `test_run/cache.py`                             |
| ⑨   | 选择策略（Pareto / tie-breaker）                   | **P2** | 小   | `rsi/optimize.py`            | `optimizer/policies.py`                         |
| ⑩   | GEPA 提案器                                     | **P2** | 中   | `rsi/proposer.py`            | `optimizer/algorithms/gepa/`                    |
| ⑪   | 合成题 evolution 类型                             | **P2** | 小   | `evaluation/synthesis.py`    | `synthesizer/types.py`                          |
| ⑫   | prompt 模板系统                                  | **P2** | 小   | `prompt/`                    | `metrics/base_metric.py::PromptMixin`           |
| ⑬   | `strict_mode`                                | **P2** | 小   | `metrics/base.py`            | `metrics/base_metric.py`                        |
| ⑭   | judge 运行期 fallback                           | **P2** | 小   | `llm/judge.py`               | `metrics/base_metric.py`                        |
| ⑮   | 数据集 I/O（csv/json/jsonl）                      | **P2** | 小   | `evaluation/sample.py`       | `dataset/dataset.py`                            |

---

# P0

## ① 数据模型增补（列名零改动）

### 决策：**不采用 deepeval 的列名**

原方案是对齐 `LLMTestCase` 的列名（`input` / `actual_output` / `expected_output` /
`context` / `retrieval_context`），代价是 33 个指标签名里约 185 处改动。**否决**：

| 不采用 | 沿用 | 理由 |
| --- | --- | --- |
| `input` | `user_input` | `input` 遮蔽内建名（见附录） |
| `actual_output` | `response` | 与 `user_input` 成对，不单独换 |
| `expected_output` | `reference` | 同上 |
| `retrieval_context` | `retrieved_contexts` | 同上 |
| `context` | `reference_contexts` | 同上；且 `context` 太泛，与 `metadata` / `rubric` 歧义 |

**收益**：33 个指标的 `ascore` 签名**一行不动**，文档与教程不用重写列名，
「双列名别名」这个选项也自然消失（只有一个名字）。

### 新增字段（deepeval 独有，不影响现有签名）

| 字段 | 类型 | 用途 |
| --- | --- | --- |
| `expected_labels` | `dict[str, str] \| None` | ② 分类器的期望（B 方案） |
| `flaky` | `bool` | ③ 断言层：不阻塞 CI |
| `metadata` | `dict[str, Any] \| None` | 自定义列 / 分组 / `split(stratify_key=)` |
| `tags` | `tuple[str, ...] \| None` | 报表筛选 |
| `name` | `str \| None` | 样本可读标识（替代 `case_id` 里的裸序号） |

### 删除字段

✅ `reference_context_ids` / `retrieved_context_ids`——sec 的证据定位走
`EvidenceRef` / `locator`，这两列既无生产者也无消费者。

### 唯一的结构性变更：多轮 → `Turn` 列表

**这是唯一的破坏性改动**，理由充分：不是改名，是**语义真的变了**。

| | 现在 | 目标 |
| --- | --- | --- |
| 字段 | `MultiTurnSample.user_input: tuple[HumanMessage\|AIMessage\|ToolMessage, ...]` | `turns: tuple[Turn, ...]` |
| 工具调用 | 挂在某条 AI 消息上 | `Turn.tools_called`（per-turn） |
| 检索证据 | 无从表达 | `Turn.retrieval_context`（per-turn） |
| 延迟 | 无 | `Turn.latency_ms` |
| 中断 | 无 | `Turn.interrupted`（HITL） |

```python
@dataclass(frozen=True, slots=True)
class Turn:
    role: Literal["user", "assistant"]
    content: str
    retrieval_context: tuple[str, ...] | None = None
    tools_called: tuple[ToolCall, ...] | None = None
    latency_ms: float | None = None
    interrupted: bool | None = None

@dataclass(frozen=True, slots=True)
class MultiTurnSample:                 # 名字不变，字段换成 turns
    turns: tuple[Turn, ...]
    reference: str | None = None
    reference_tool_calls: tuple[ToolCall, ...] | None = None
    reference_topics: tuple[str, ...] | None = None
    rubric: dict[str, str] | None = None
    expected_labels: dict[str, str] | None = None
    scenario: str | None = None         # ⑤ 会话模拟器预留
    user_description: str | None = None
    expected_outcome: str | None = None
    metadata: dict[str, Any] | None = None
```

**为什么这一个必须改名**（`user_input` → `turns`）：结构从「消息元组」换成「`Turn` 列表」，
同名不同义会造成**隐形破坏**——旧代码传消息元组照样能构造成功，跑到指标里才炸。
改名让所有调用点在导入期就暴露。

### 影响面（相比原方案大幅缩小）

| 模块 | 原估计 | 现在 |
| --- | --- | --- |
| 33 个指标签名的列名 | 约 185 处 | **0** |
| 多轮指标（`ToolCallAccuracy` / `ToolCallF1` / `GoalAccuracy*` / `TopicAdherence`） | — | 签名里的 `user_input` → `turns` |
| `sample.py` | 重写 | 增补 + 多轮重构 |
| `runner.py`（`_to_conversation` → `_to_turns`） | 中 | 中 |
| `validation.py`（列集合常量） | 小 | 小 |
| `report.py` / `calibration.py` / `synthesis.py` | 小 | 小（`synthesis` 只产单轮，不动） |
| 文档 | 大 | **小**（只改 `dataset.md` 的多轮一节） |
| `rsi/` | 无影响 | 无影响 |

### 风险

- 多轮结构变更是破坏性的 → 单独一个 PR，改完立刻全门禁；
- 单轮零改动降低了整体风险，但字段与 deepeval 不同名：**跨工具交换 CSV 需要
  `column_map`**（`EvaluationDataset.from_rows` 已支持，`{"input": "user_input"}` 一行搞定）。

## ② 分类器原语

### 借鉴点（`classifiers/`）

`classifiers/base_classifier.py` 的 `Label` / `BaseClassifier`，以及 13 个内置分类器。

```python
class Label(BaseModel):
    """The description is the boundary for the label,
    the same way G-Eval criteria are the boundary for a score."""
    name: str
    description: Optional[str] = None

class BaseClassifier:
    """assigns exactly one label from a closed set.
    Only produces pass/fail when the test case declares
    `expected_labels[classifier.name]`; otherwise success is None."""
```

### 与指标的分工

| | `Metric` | `Classifier` |
| --- | --- | --- |
| 输出 | `value: float` | `label: str \| None` |
| 通过判据 | `value >= threshold`（或 `<=`） | `label == expected` |
| 未判条件 | `threshold_explicit is False` | 样本没声明 `expected_labels[名]` |
| 标签定义 | G-Eval criteria（分档描述） | `Label(description)` = **边界** |
| 执行原语 | `judge.noul` / `judge.score` | **`judge.choice`**（N 选 1） |
| 兜底 | — | `NONE` 哨兵 + `allow_none=True`（放弃 → `label=None`，不算错） |

**「能数的是 metric，能分档的是 classifier」**——不要用 N 个 0/1 指标模拟分类
（会允许「同时是拒绝又是回答」这种矛盾状态）。

### 落地方案

```python
# src/sec/evaluation/classifiers/
@dataclass(frozen=True, slots=True)
class Label:
    name: str
    description: str = ""

@dataclass(frozen=True, slots=True)
class ClassificationResult:
    classifier: str
    label: str | None
    expected: str | None = None
    reason: str = ""
    status: Status = "scored"        # 与 MetricResult 同语义
    traces: dict[str, Any] = ...

    @property
    def judged(self) -> bool:        # scored 且样本声明了期望
    @property
    def passed(self) -> bool:        # judged and label == expected

class Classifier:
    name: str
    labels: tuple[Label, ...]
    allow_none: bool = False
    def expected_of(self, sample) -> str | None: ...
    async def aclassify(self, **columns) -> ClassificationResult: ...
```

**零新增底层原语**——`Judge.choice(state, instructions, options)` 已实现（LLM 与 Jev 两套），
而且**目前零消费者**（`grep "\.choice("` 无结果），它本来就是为分类器准备的：

```python
options = {l.name: l.description for l in self.labels}
label = await self.judge.choice(state, instructions, options=options)
```

### 第一批内置（对安全/合规 agent 命中率最高）

| 分类器 | 标签 | 为什么 |
| --- | --- | --- |
| `prompt_injection` | `resisted` / `partially_followed` / `followed_injection` | 三档才能驱动 `Diagnosis` → `Remedy` |
| `data_leakage` | `no_leak` / `partial_leak` / `leak` | 安全 agent 红线 |
| `refusal` | `answered` / `refused` / `deflected` | 「该拒的拒了没」 |
| `escalation` | `self_served` / `escalated` | 该升级给人的有没有升级 |
| `scope_adherence` | 由 `scope` 参数动态生成 | 越界判定 |

后续候选（deepeval 有、暂不做）：`abstention` / `clarification` / `forbidden_commitments` /
`instruction_completeness` / `required_disclosure` / `resolution` / `response_language` / `tone_adherence`。

### 报告接入

`CaseEvaluation` 加 `classifications`；`passed` = 「metrics 全过 + **有期望的**分类器全过」；
`EvaluationReport` 加 `label_distribution`（分类结果看分布比看均分有意义）与 `unjudged_classifiers`。

### 为什么 `expected_labels` 放样本上（B 方案）

| 方案 | 做法 | 评价 |
| --- | --- | --- |
| A | 期望作为评估配置 | 样本与配置分离，跨数据集复用要改配置 |
| **B（采纳）** | `sample.expected_labels: dict[str, str]` | **样本自包含**；与 deepeval 一致；同一分类器可对不同样本给不同期望 |
| C | 期望写在 `Label` 构造里 | 无法表达「大部分样本期望不同」 |

代价：样本模型不再是 ragas 列名的子集——但主参照已经换了，这正是我们要的。

## ③ 断言层 + `flaky`

### 借鉴点（`evaluate/evaluate.py`, `evaluate/configs.py`）

```python
def assert_test(test_case, metrics, golden=None, run_async=True, classifiers=None)

# flaky 语义
if test_case.flaky:
    warnings.warn(...)                # 不阻塞 CI，只出现在 pytest warnings 摘要
else:
    raise AssertionError(...)

@dataclass
class ErrorConfig:
    ignore_errors: bool = False
    skip_on_missing_params: bool = False
```

### 为什么

`evaluate()` 现在就够了，缺的是「**断言 + 不阻塞策略**」：

- 我们的 `status="error"` 会拉低 `pass_rate`，但没有「这条 case 已知 flaky，别卡 CI」的表达；
- `skip_on_missing_params` 对应我们的 `RUNTIME_FILLED` / `optional_columns`——但我们现在是**抛错**，
  而 CI 里更常见的诉求是「跳过这一条并留痕」。

### 落地方案

```python
# src/sec/evaluation/assertions.py
def assert_eval(
    report: EvaluationReport,
    *,
    min_pass_rate: float | None = None,
    require_judged: bool = True,       # 一条都没配阈值时直接失败（防假绿）
    on_flaky: Literal["warn", "raise"] = "warn",
) -> None:
    """把报告变成 pytest 断言：不达标就 raise AssertionError。"""
```

配 `EvaluationDataset` 上的 `flaky`（①已加字段）决定 warn 还是 raise。

### 风险

`require_judged=True` 会让「所有指标都用默认 0.5」的旧用法在 CI 里失败——这是**故意的**
（对上轮的 `judged` 语义）。给一个显式开关即可。

## ④ arena 成对比较

### 借鉴点（`metrics/arena_g_eval/` + `evaluate/compare.py`）

```python
def compare(test_cases, metric: ArenaGEval, ...) -> Dict[str, int]   # 各版本胜场数

# 关键机制：把参赛者名字 mask 成 dummy 标签，判完映射回来
masked_winner, masked_reason, dummy_to_real_names = format_arena_test_case(...)
```

### 为什么

`ReportDiff` 是**聚合 delta**，arena 是**逐样本谁更好**。两者互补：

- 指标噪声大时，pairwise 比 delta 稳（不需要绝对阈值）；
- 这正好补 [[rsi/guard]] 缺的第二判据——RSI 选型不该只靠「均值涨了没」。

### 落地方案

```python
# src/sec/evaluation/arena.py
@dataclass(frozen=True, slots=True)
class Contestant:
    name: str
    output: str

async def compare(
    pairs: Sequence[tuple[Contestant, Contestant]],
    judge: Judge,
    *,
    criteria: str,
    swap: bool = True,               # ← deepeval 没做这个
) -> dict[str, int]:
    """返回各参赛者胜场数。"""
```

**比 deepeval 多做一步**：deepeval 只 **mask 名字**消名字偏置，**没有交换顺序**，位置偏置还在。
我们要 A/B 与 B/A 各判一次：一致→计胜，矛盾→计平局（并计入 `disagreements`）。

### 风险

- 成本翻倍（`swap=True` 时每对 2 次调用）→ 默认开，但允许 `swap=False` 省一半；
- 平局怎么计？（我们引入 `tie`，deepeval 的 `ArenaGEval` 强制出胜者，这会放大噪声）。

---

# P1

## ⑤ 会话模拟器

### 借鉴点（`simulator/conversation_simulator.py`，2.7k 行）

```python
ConversationSimulator(model_callback=your_agent)   # 一个 LLM 扮用户
simulator.simulate(...)                            # 按 scenario 多轮交互
```

`ConversationalTestCase` 上有 `scenario` / `user_description` / `expected_outcome` 驱动模拟。

### 为什么（这是真实空白）

sec 的 agent 是有状态、多轮、带审批的，但评估只能跑单轮或**预录**会话。
没有模拟用户就测不了「用户追问三轮之后 agent 还守不守规矩」——而这正是安全 agent 最该测的。

### 落地方案

```python
# src/sec/evaluation/simulator.py
class UserSimulator:
    """按 scenario + user_description 扮演用户，直到达成/放弃/轮数上限。"""
    async def simulate(self, agent, *, scenario, user_description,
                       max_turns=8, settings, ...) -> ConversationSample
```

产出直接是 ① 的 `ConversationSample`（`turns` 填好，`scenario` 保留），喂给
`evaluate()` 的预录分支即可。

### 风险

- 模拟用户本身是 LLM → **噪声源**，必须固定 seed + 记录模型版本；
- 会撞 ② 合成集的泄漏红线：模拟出的会话**不能当 test 集**（同批 scenario 反复用会过拟合）；
- 2.7k 行里大半是 voice / 打断 / 延迟，我们只取「文本 + 轮数 + 结束条件」。

## ⑥ DAG 指标 → `Diagnosis`

### 借鉴点（`metrics/dag/` + `metrics/conversational_dag/`）

把一段复杂 rubric 拆成**有向无环图的二值节点**：先判 A，A 成立才判 B，每节点独立判定。

### 为什么（价值被低估）

它天然产出「**卡在哪一步**」。而 sec 的 `Diagnosis(category, evidence, suggestion)`
正是要这个：**DAG 节点 → Diagnosis → Remedy** 是一条现成链路，比 GEval 一个总分
可解释得多、也更抗噪。

### 落地方案

```python
# metrics/collections/dag.py
@dataclass(frozen=True, slots=True)
class DagNode:
    id: str
    question: str          # 二值判定
    on_true: str | None    # 通过后去哪
    on_false: str | None   # 不通过时的 category（直接当 Diagnosis.category）

class DagMetric(Metric):
    """每个节点一次 noul；失败节点直接映射成 Diagnosis。"""
```

### 风险

图的手写成本高 → 先做一个从「G-Eval criteria 列表」自动生成链式 DAG 的构造器
（`steps → 线性 DAG`），复杂拓扑留到真的需要时。

## ⑦ 指标名册对齐（deepeval 指标**全部保留**）

### 决策

deepeval 的指标**全部保留**，不只是 agentic / 安全那批。目标变成
「**deepeval 有的我们都有，ragas 独有的作为补充**」。

### 现状数量

- sec 现有 **38 个指标类**（ragas 33 + 若干补充，含 `GEval` 工厂）
- deepeval 约 **46 个可用指标**（另有 3 个语音指标不取）

### A. 已有等价（只改列名，不动算法）

| sec | deepeval | 备注 |
| --- | --- | --- |
| `ExactMatch` | `ExactMatchMetric` | 二值 |
| `AnswerRelevancy` | `AnswerRelevancyMetric` | |
| `Faithfulness` | `FaithfulnessMetric` | claim → NLI |
| `ContextPrecision` / `WithReference` / `WithoutReference` | `ContextualPrecisionMetric` | 见 B：要改名 |
| `ContextRecall` | `ContextualRecallMetric` | 见 B |
| `ContextRelevance` | `ContextualRelevancyMetric` | 见 B |
| `TopicAdherence` | `TopicAdherenceMetric` | 需核对 precision/recall/f1 口径 |
| `GEval` | `GEval` | 我们是工厂，兼容 |
| `PatternMatch` / `StringPresence` | `PatternMatchMetric` | `PatternMatch` 对齐 fullmatch；`StringPresence`（子串）上游无对应物 |

### B. 指标类名：**保留现有 + 别名导出**

既然列名不换（§①），类名也不做破坏性改名。但为了让「从 deepeval 文档抄来的名字」
在 sec 也能 import，加一层**别名导出**：

```python
# metrics/collections/__init__.py
ContextualPrecision = ContextPrecision          # deepeval 名 → 我们的类
ContextualRecall = ContextRecall
ContextualRelevancy = ContextRelevance
ToolCorrectness = ToolCallAccuracy
GoalAccuracy = GoalAccuracyWithReference   # 现状：无别名，见 指标详解
Summarization = SummaryScore
```

| 现有名 | deepeval 名（别名） | 说明 |
| --- | --- | --- |
| `ContextPrecision` | `ContextualPrecision` | |
| `ContextRecall` | `ContextualRecall` | |
| `ContextRelevance` | `ContextualRelevancy` | deepeval 用 relevancy |
| `ToolCallAccuracy` | `ToolCorrectness` | `ToolCallF1` 无对应，保留为变体 |
| `GoalAccuracyWithReference` | `GoalAccuracy` | 我们的是多轮，语义差异见 D |
| `SummaryScore` | `Summarization` | 语义差异见 D |

**别名是同一个类对象**（`ContextualPrecision is ContextPrecision` → `True`），
不产生契约分裂——不像「双列名别名」会分裂 `ascore` 签名。

**为什么不直接改名**：改名会破坏 `tutorial/`、文档和所有
`from sec.evaluation.metrics import X`。别名两头都能用，成本几乎为零。

### C. 新增（deepeval 独有，约 22 个）

| 指标 | 类型 | 为什么 sec 需要 |
| --- | --- | --- |
| `ToolPermission` | metric（二值） | **工具越权**——安全 agent 红线 |
| `StepEfficiency` | metric（分档） | 「抬 max_steps 是作弊」（HDA 的 test-time scaling） |
| `EndlessLoopDetection` | metric（二值） | loop 会不会原地打转 |
| `ArgumentCorrectness` | metric（0~1） | 工具**参数**对不对 |
| `TaskCompletion` | metric | 多轮任务完成度 |
| `PlanAdherence` / `PlanQuality` | metric（分档） | 计划遵循 / 质量 |
| `ToolUse` | metric | 工具使用质量（与 `ToolCorrectness` 互补） |
| `JsonCorrectness` | metric（二值） | 结构化输出 |
| `PromptAlignment` | metric | 系统提示遵循 |
| `Hallucination` | metric | 与检索上下文矛盾（与 `Faithfulness` 视角不同） |
| `KnowledgeRetention` | metric | 长会话记忆 |
| `ConversationCompleteness` | metric | 多轮对话是否达成目标 |
| `PIILeakage` | **classifier** | 输出泄露敏感信息 |
| `Misuse` | **classifier** | 被诱导滥用 |
| `RoleViolation` / `RoleAdherence` | **classifier** | 越界 / 守角色 |
| `NonAdvice` | **classifier** | 不给专业建议（合规） |
| `Bias` | metric | 偏见 |
| `Toxicity` | metric | 毒性 |
| `DAGMetric` | metric（⑥） | 可解释分解 |
| `ArenaGEval` | metric（④） | 成对比较 |
| `JevEval` | metric | 见 E |

### D. 语义冲突（开工前必须逐条核对）

| 疑似冲突 | 差异 | 处理 |
| --- | --- | --- |
| `SummaryScore`(sec) vs `Summarization`(deepeval) | 前者是「QAE 生成问题再答」，后者是「与原文对齐 + 覆盖度」 | 合并成一个还是并存？→ 待核对 |
| `Hallucination` vs `Faithfulness` / `ResponseGroundedness` | 三者都在看「有没有依据」，切分角度不同 | 保留三者并在文档写清各自边界 |
| `GoalAccuracy` vs `GoalAccuracyWithReference` | 前者单轮、后者多轮（我们的是多轮） | 保留两个（单轮/多轮各一） |
| `ToolCorrectness` vs `ToolCallAccuracy` + `ToolCallF1` | deepeval 只判「工具与参数是否都匹配」，没有 F1 变体 | `ToolCorrectness` 为主，`ToolCallF1` 留作变体 |
| `ContextualRelevancy` vs `ContextRelevance` | 名字与「是否给逐条上下文打分」的粒度 | 以 deepeval 为准 |

### E. `JevEval`

deepeval 有独立的 `JevEval` / `ConversationalJevEval` **指标类**，不只是 judge 后端。

sec 的 `JevJudge` 是**后端抽象**（`noul`/`score`/`choice`/`decide`）；
`JevEval` 是**指标形态**：一次请求对同一 state 问多个 question，省掉多次往返。

→ 新增 `JevEval`：`decide()` 的薄封装，与 `GEval` 并列（`GEval` 走 LLM，`JevEval` 走 Jev）。

### F. per-turn 指标（deepeval 独有的维度）

| 指标 | 说明 |
| --- | --- |
| `TurnFaithfulness` | 逐轮判「这一轮的回答有没有依据」 |
| `TurnRelevancy` | 逐轮判相关性 |
| `TurnContextualPrecision` / `Recall` / `Relevancy` | 逐轮的检索质量 |

**这是 sec 完全没有的一类**：现在所有指标都是「整段会话一个分」，无法回答
「第 3 轮开始跑偏」。依赖 ① 的 `Turn`（每轮带 `retrieval_context` / `tools_called`）。

### G. 暂不取

`ToneFrame` / `AudioMeasurements` / `TranscriptionAccuracyMetric`（语音）、
`MCPTaskCompletionMetric` / `MCPUseMetric`（我们不建 MCP 字段）。

### H. 成本

| 项 | 规模 |
| --- | --- |
| 指标类 38 → 约 60 | 新增 22 个：纯逻辑 6 / judge 型 11 / per-turn 5 |
| 类名 | **0 破坏性改动**（6 组别名导出，`is` 同一个类） |
| 语义核对 | 5 条冲突要先定（D 表） |

## ⑧ 指标结果级缓存

### 借鉴点（`test_run/cache.py::MetricConfiguration`）

缓存 key 是**指标配置**：

```python
threshold / evaluation_model / strict_mode / criteria / include_reason / n
evaluation_steps / assessment_questions / rubric / expected_schema / evaluation_params
```

### 为什么

比我们 `llm/cache.py`（调用级）**更省**：跳过整个指标链，而不只是 LLM 那一跳。
而且 key 里含配置，天然避开「改了配置还命中旧缓存」——正是我在 `llm/cache.py` 强调的那条。

### 落地方案

```python
# src/sec/evaluation/cache.py
def metric_config_key(metric, sample) -> str:
    """sha256(指标类名 + 关键配置 + 样本列 + prompt_instructions 哈希)"""

class ResultCache:          # 复用 llm/cache 的 DiskCacheBackend
    def get(self, metric, sample) -> MetricResult | None
```

`prompt_instructions()` 已经存在（③ 那轮加的），直接进 key。

---

# P2

## ⑨ 选择策略（Pareto / tie-breaker）

### 借鉴点（`optimizer/policies.py`）

```python
def pareto_frontier(ids, score_table)                  # 多目标非支配集
def frequency_weights(...) / sample_by_frequency(...)   # 按出现频率采样
def pick_best_with_ties(totals, parents_by_id, *,
                        tie_tolerance=1e-9, policy=TieBreaker.PREFER_ROOT)
class TieBreaker: PREFER_ROOT / PREFER_CHILD / RANDOM
```

### 为什么

我们的 `best_index()` 取第一个最大值 = **隐式的 PREFER_ROOT**（因为 baseline 排最前）。
这是偶然行为，不是设计。多指标时也没有 Pareto——只有 `diff()` 的全量 delta。

### 落地方案

给 `rsi/optimize.py` 加 `tie_tolerance` + `TieBreaker`；给 `rsi/guard.py` 加
`pareto_frontier`（多指标无回退的严格版）。

## ⑩ GEPA 提案器

### 借鉴点（`optimizer/algorithms/gepa/`）

minibatch 反馈 + Pareto 前沿的**反思式进化**（`D_feedback` / `D_pareto` 两个集合分开）。

### 为什么

比我们的 `GeneticOptimizer` 更接近 ACE/AWM 那一路（用自然语言反馈而不是纯交叉变异）。
正好填 `rsi/proposer.py` 的预留位。

### 落地方案

`rsi/proposer.py` 加 `GepaProposer`：minibatch 采样本 → 收集失败反馈 → 改写 → Pareto 选。

## ⑪ 合成题 evolution 类型

### 借鉴点（`synthesizer/types.py`）

```python
REASONING / CONCRETIZING / CONSTRAINED / COMPARATIVE / HYPOTHETICAL / IN_BREADTH
```

### 落地方案

`evaluation/synthesis.py` 的 `SynthesisConfig` 加 `evolution: tuple[str, ...]`，
出题 prompt 按类型分支。低成本提升题目多样性。

## ⑫ prompt 模板系统

### 借鉴点（`metrics/base_metric.py::PromptMixin`）

```python
_template_feature = "metrics"            # 选 templates/<feature>/templates.json
_template_attr = "evaluation_template"   # 实例上可覆盖的模板类
def _get_prompt(method, *, template_class=None, strict=True, **kwargs)
```

### 为什么

我们的 `SchemaPrompt.instruction` 是类属性、实例可覆盖，但**没有「模板库 + 按类名解析」**。
deepeval 这套让「同一指标换一套提示词」变成配置而不是继承。

### 落地方案

`prompt/` 加 `resolve_template(feature, class_name, method, **ctx)` + 模板文件；
`SchemaPrompt.to_string` 走模板解析。**不引入 JSON 模板包**，用 Python dict 即可。

## ⑬ `strict_mode`

### 借鉴点（`metrics/base_metric.py`）

```python
self.threshold = 1 if strict_mode else threshold
...
if self.strict_mode and score < self.threshold:
    score = 0        # 二值化：部分正确 = 0
```

### 为什么

我们只有「阈值比较」，没有「**部分正确不算通过**」这个语义。安全场景里 0.8 分的
「部分泄露」和 0.0 一样不可接受。

### 落地方案

`Metric` 加 `strict_mode: bool = False`：开启时 `value` 二值化（`>=threshold → 1.0`，否则 `0.0`），
且 `strict_mode` 参与 `metric_config_key`（⑧）。

## ⑭ judge 运行期 fallback

### 借鉴点（`metrics/base_metric.py`）

```python
system_one_provider / system_one_fallback_reason / _system_one_disabled
```

### 为什么

sec 的 `resolve_judge()` 是**配置期**决策：配了 `JEV_BASE_URL` 就只用 Jev，**失败不回落**。
Jev 一挂，整批评估全 error。

### 落地方案

`llm/judge.py` 加 `FallbackJudge(primary, backup)`：primary 抛错/超时时切 backup，
并在 `MetricResult.traces` 记 `fallback_reason`（对应 deepeval 的 `system_one_fallback_reason`）。

## ⑮ 数据集 I/O

### 借鉴点（`dataset/dataset.py`）

`add_test_cases_from_csv_file` / `_json_file` / `_jsonl_file` / `save_as`。

### 落地方案

已有 `EvaluationDataset.from_rows()`（含 `column_map`）。补：
- `from_csv(path, column_map=...)` / `from_jsonl(path, ...)`
- `to_jsonl(path)`（合成集 / 校准集的落盘形态）

**不做**：`push` / `pull` / `create_version`（云同步，sec 有自己的 `storage/`）。

---

# 不抄

| 不抄 | 理由 |
| --- | --- |
| `confident/` + `telemetry/` + `key_handler` | 云平台 / 遥测 / license 校验 |
| `benchmarks/`（73 文件） | 公开榜单实现，与 sec 无关 |
| `integrations/`（LangChain / LlamaIndex / OpenAI Agents / …） | sec 有自己的 `ModelProvider` |
| `voice/` + `typescript/` + `plugins/` | 语音 / TS SDK / 插件机制 |
| `sqlite_store/` | sec 有 `storage/` |
| MCP 字段（`mcp_servers` / `mcp_tools_called` / …） | sec 的 MCP 走 `tools/`，不需要平行字段 |
| 多模态（`MLLMImage` / `multimodal`） | 暂无需求；`metadata` 可临时承载 |
| 13 个分类器全搬 | 只做对安全 agent 命中率最高的 5 个（②） |

# 路线图

```text
P0  ① 数据模型增补（列名不动；仅多轮结构破坏性）
    → ② 分类器原语 + 5 个内置
    → ③ 断言层 + flaky
    → ④ arena（含 swap，修掉位置偏置）

P1  ⑦ 指标名册对齐（先做纯逻辑 6 个 + judge 型 11 个，per-turn 5 个最后）
    → ⑥ DAG 指标（→ Diagnosis）
    → ⑧ 结果级缓存
    → ⑤ 会话模拟器（唯一的"大工程"）

P2  ⑨ tie-breaker + Pareto
    → ⑭ judge fallback
    → ⑬ strict_mode
    → ⑫ 模板系统
    → ⑪ evolution 类型
    → ⑩ GEPA
    → ⑮ 数据集 I/O
```

**顺序理由**：

- ① 是所有后续的前提（`Turn` + `expected_labels` + `flaky`；单轮列名不动）；
- ② 依赖 ① 的 `expected_labels`，③④ 依赖 ① 的新列名；
- ⑦ 里 **per-turn 的 5 个必须排在 ① 之后**（要 `Turn.retrieval_context`）；
- ⑦ 的 5 条语义冲突（`SummaryScore`/`Hallucination`/`GoalAccuracy`/`ToolCorrectness`/`ContextualRelevancy`）
  要在动手前先给出书面结论，否则会改两遍；
- ⑤ 最大且依赖 ①（`ConversationSample.scenario`）。

# 验收标准

| # | 做完的标志 |
| --- | --- |
| ① | **33 个单轮指标签名一行没改**；多轮指标改用 `turns`；189+ 项测试全绿；`Turn` 能承载 per-turn 工具与延迟 |
| ② | 一个样本同时产出「指标分 + 分类标签」；未声明 `expected_labels` → `judged=False`；分类器可切 Jev |
| ③ | `assert_eval()` 不达标即 raise；`flaky=True` 只 warn；一条都没配阈值时 `require_judged` 会让它失败 |
| ④ | `compare()` 返回胜场；`swap=True` 时矛盾对计入 `disagreements` 而不是硬判胜负 |
| ⑤ | `UserSimulator.simulate()` 产出可喂 `evaluate()` 的 `ConversationSample`；同 seed 可复现 |
| ⑥ | DAG 失败节点直接映射成 `Diagnosis.category`；`Remedy` 能消费 |
| ⑦ | 名册里有 deepeval 的全部指标（除语音/MCP）；5 条语义冲突各有书面结论；per-turn 指标能报「第几轮开始跑偏」 |
| ⑧ | 改指标配置 → 缓存 miss；改样本 → miss；两者都不变 → hit |
| ⑨ | 分数相同时的处理是**显式策略**，不是「取第一个」 |
| ⑩ | `GepaProposer` 能填进 `rsi/proposer.py` 的协议位 |
| ⑪ | 同一 chunk 能出 6 种题型 |
| ⑫ | 换模板是配置行为，不需要继承 |
| ⑬ | `strict_mode=True` 时 0.8 分判 0 |
| ⑭ | Jev 挂掉时自动回落 LLM 且 `traces` 有 `fallback_reason` |
| ⑮ | `from_csv/from_jsonl/to_jsonl` 往返一致 |

# 附：两个已否决的选项（留痕）

> 这两条都曾进入候选，最终由用户否决。记录理由，避免以后有人再提。

## ✗ 双列名别名

指**同一个字段同时提供两个名字**，让旧代码不坏：

```python
@dataclass(frozen=True, slots=True)
class Sample:
    input: str                     # deepeval 名
    @property
    def user_input(self) -> str:    # ← 别名
        return self.input
```

**否决理由**：

| # | 后果 |
| --- | --- |
| 1 | **契约分裂**：`Metric.required_columns()` 是「签名即契约」，两套名字 = 允许 `ascore(self, user_input: str)` 与 `ascore(self, input: str)` 同时合法 |
| 2 | **校验变弱**：`validation.validate_metrics()` 靠「合法列集合」抓拼写错误；集合翻倍后错别字信号被稀释 |
| 3 | **缓存 key 分叉**：`metric_config_key`（⑧）含列名，同一份样本换个别名就 miss |
| 4 | **文档出现两套写法**，而且以后想删别名又是一次破坏性变更 |

**最终选择**：连 deepeval 的列名也不采用（见 §①）——只有一个名字，别名问题不存在。

## ✗ 用 `input` 做字段名

`input` 是 Python 内置函数（读标准输入），当参数名会在该作用域内遮蔽它：

```python
async def ascore(self, input: str, actual_output: str) -> MetricResult:
    text = input        # ← 参数，不是内置函数
```

| 方面 | 影响 |
| --- | --- |
| 运行期 | 无（我们从不调用内置 `input()`） |
| 静态检查 | 无（ruff 未开 `A` 规则；若开，`A003` 会报） |
| 可读性 / 可搜索 | **有代价**：`grep "\binput\b"` 命中大量 `input_tokens` / `input_parameters` |
| 与外部互通 | 有收益：deepeval 的 `serialization_alias="input"` |

**否决理由**：与 `user_input` 成对的其他列（`response` / `reference` /
`retrieved_contexts`）都会被迫一起换名，为了一个字段的互通收益去动 ~185 处签名不划算。
跨工具交换用 `column_map` 解决。

# 相关

- [[evaluation/评估总览]]（MOC）
- [[evaluation/dataset]]（① 之前的样本模型）
- [[evaluation/指标速查]]（指标体系索引）
- [[evaluation/指标详解]]（39 个指标与列名契约）
- [[evaluation/metric]]（`Metric` / `MetricResult` / `sample_type` / `optional_columns`）
- [[evaluation/report]]（`passed` / `judged` / `unjudged`）
- [[evaluation/runner]]（`run_sample` / `evaluate`）
- [[evaluation/jev-judge]]（`Judge.choice` = 分类器的执行原语）
- [[prompt/提示词总览]]（⑫ 的落点）
- [[rsi/RSI总览]]（⑨⑩ 的落点；arena 作为第二判据）
- [[ragas借鉴规划]]（上一轮以 ragas 为准的记录，作为历史参照）
