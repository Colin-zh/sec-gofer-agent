---
tags: [evaluation, design]
所属模块: src/sec/evaluation/sample.py
status: implemented
---

# 评估样本（sample）

> 对应源码：`src/sec/evaluation/sample.py`
> 下游：[[evaluation/runner]]（跑它填它）、[[evaluation/metric]]（打分读它）

## 职责

**一个样本对象同时承载「静态期望」与「动态产物」**，用「填了哪些列」区分，不分 `Case`/`CaseRun`。

**M1 起主参照换成 deepeval**（[[evaluation/deepeval借鉴规划]]）：列名保持 sec 现状，
**结构**对齐 deepeval——类名 `LLMTestCase` / `ConversationalTestCase`，多轮用 `Turn` 列表。

```python
@dataclass(frozen=True, slots=True)
class ToolCall:                       # 相等语义：name + args + output（不比 type）
    name: str
    args: dict[str, Any] = {}
    type: ToolType = ToolType.FUNCTION   # function / mcp
    output: Any = None                   # 工具返回（ToolUse / ArgumentCorrectness 要看）

@dataclass(frozen=True, slots=True)
class Turn:                           # per-turn 归属是它存在的理由
    role: Literal["user", "assistant"]
    content: str
    retrieval_context: tuple[str, ...] | None = None   # 该轮检索到的
    tools_called: tuple[ToolCall, ...] | None = None   # 该轮调用的
    latency_ms: float | None = None
    interrupted: bool | None = None                    # HITL
    metadata: dict[str, Any] | None = None

@dataclass(frozen=True, slots=True)
class LLMTestCase:                    # 原 SingleTurnSample
    # 基础三件套
    user_input: str | None = None
    response: str | None = None                          # 跑完填
    reference: str | None = None
    # RAG 线索
    reference_contexts: tuple[str, ...] | None = None    # 预期线索（人标注）
    retrieved_contexts: tuple[str, ...] | None = None    # 真实召回（运行期采）
    # 工具
    tools_called: tuple[ToolCall, ...] | None = None
    reference_tool_calls: tuple[ToolCall, ...] | None = None
    # 判定口径
    expected_labels: dict[str, str] | None = None        # 分类器的期望标签
    rubric: dict[str, str] | None = None
    # 证据与来源
    trace: Span | None = None                            # 轨迹指标用（requires_trace）
    mcp_servers: tuple[MCPServer, ...] | None = None
    # 元信息
    metadata / tags / name / flaky
    multi_responses: tuple[str, ...] | None = None

@dataclass(frozen=True, slots=True)
class ConversationalTestCase:         # 原 MultiTurnSample
    turns: tuple[Turn, ...]                                  # **不得为空**
    reference / reference_tool_calls / reference_topics / rubric
    reference_contexts: tuple[str, ...] | None = None        # 会话级 goldens
    expected_labels: dict[str, str] | None = None
    scenario / user_description / expected_outcome / chatbot_role   # 模拟器输入（M4）
    trace / mcp_servers / metadata / tags / name / flaky

@dataclass(frozen=True, slots=True)
class EvaluationDataset:
    name: str
    samples: tuple[LLMTestCase | ConversationalTestCase, ...] = ()   # **不能混单双轮**

@dataclass(frozen=True, slots=True)
class SampleRun:
    sample: LLMTestCase
    conversation: ConversationalTestCase | None = None   # 从 RunResult.messages 派生
    trace: Span | None = None                            # run 的根 span（自动回填）
    model_calls: tuple[ModelCallRecord, ...] = ()
    duration_ms: float = 0.0
    error: str | None = None
```

**`Turn` 由 `sec.messages` 派生**（`turns_of()`），不再自有一套消息模型——
`HumanMessage` / `AIMessage` / `ToolMessage` 三个类已删除。

## 关键决策

### 决策 1：一刀切删除 `Case`/`CaseRun`（列名沿用 ragas 一套）

`task→user_input`、`expected→reference`、`context→reference_contexts`、
`output→response`、`retrieval_context→retrieved_contexts`、`expected_tools→reference_tool_calls`。

「静态 vs 动态」不再用两个类表达，而是同一类的「部分填充 vs 填满」——数据集里的样本只填
input+golden 列，`run_sample()` 跑完填 `response`/`retrieved_contexts` 等产物列。

### 决策 2：`SampleRun` 是 sec 的扩展（ragas 没有）

ragas 假设样本已填好、只负责打分；sec 要「先跑再评」，所以 `run_sample()` 的产物
（`model_calls`/`duration_ms`/`error` + 派生的 `conversation`）单独挂在 `SampleRun`，不污染样本列。

### 决策 3：`conversation` 承载工具轨迹（per-turn）

`_to_conversation()` 委托 `turns_of()` 把 `RunResult.messages` 派生为 `Turn` 列表：
工具调用挂在**该轮** `Turn.tools_called` 上，工具结果回填进 `ToolCall.output`。
供 `ToolCallAccuracy` / `ToolCallF1` 用。

> **已知限制**：`retrieval_context` 目前归到**最后一个 assistant 轮**（现有 run 只有全局
> 检索列表，没有 per-turn 归属）。真正的 per-turn 检索归属是 M4 的活。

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
- [[evaluation/指标速查]]（指标索引与列名对照）
- [[evaluation/指标详解]]（对齐决策与命名映射）
- [[evaluation/metric]]（消费样本列）
- [[evaluation/runner]]（生产 `SampleRun`）
- [[runtime/runner]]（`RunResult` 的结构）
