---
tags: [evaluation, design]
所属模块: src/sec/evaluation/dataset.py
status: implemented
---

# 评估数据集（dataset）

> 对应源码：`src/sec/evaluation/dataset.py`（`Case` / `CaseRun` / `Dataset` 已实现）
> 下游：[[evaluation/runner]]（跑它）、[[evaluation/metric]]（打分用它）

## 职责

两级结构：**人写的期望** vs **跑出来的结果**。

```python
@dataclass(frozen=True, slots=True)
class Case:
    """静态期望（人写的）。"""
    id: str
    task: str                                    # 交给 Agent 的输入
    expected: str | None = None                  # 期望输出（None = 只检查行为）
    expected_tools: tuple[str, ...] = ()         # 期望调用哪些工具
    context: tuple[str, ...] = ()                # goldens 检索上下文（RAG 指标用）
    metadata: dict[str, Any] = field(default_factory=dict)

@dataclass(frozen=True, slots=True)
class CaseRun:
    """动态结果（跑出来的）。"""
    case: Case
    output: str = ""                             # 实际输出
    tool_calls: tuple[str, ...] = ()             # 实际调了哪些工具（按调用顺序、去重前）
    retrieval_context: tuple[str, ...] = ()      # 实际检索到的证据（RAG 指标用）
    model_calls: tuple[ModelCallRecord, ...] = ()
    duration_ms: float = 0.0
    error: str | None = None                     # 跑挂了（不是分数低）

@dataclass(frozen=True, slots=True)
class Dataset:
    name: str
    cases: tuple[Case, ...] = ()
```

## 关键决策

### 决策 1：`Case` 与 `CaseRun` 分开（不抄 DeepEval 的 `LLMTestCase`）

DeepEval 的 `LLMTestCase` 是「**已经有** `actual_output` 的用例」——它假设你先把被测系统跑过一遍，
或者它帮你跑（`evaluate()` 内部）。

我们**必须分开**：

| | `Case` | `CaseRun` |
| --- | --- | --- |
| 谁产生 | 人 | `evaluate()` 跑出来 |
| 可变性 | 静态 | 每次运行不同 |
| 能否序列化进版本库 | ✅ | ❌（含 `ModelCallRecord`） |
| 生命周期 | 数据集 | 一次评估 |

**合在一起的问题**：你没法在共享数据集里放「上次跑的结果」，也没法比较两次运行。

### 决策 2：`retrieval_context` 有「两层」

| 字段 | 来源 | 谁用 |
| --- | --- | --- |
| `Case.context` | **人标注**（goldens） | `ContextRecall`（ground truth 的 claim 是否在 context 里） |
| `CaseRun.retrieval_context` | **实际检索**（`retrieve_completed` 事件采集） | `Faithfulness` / `ContextPrecision`（评判真实检索质量） |

**两者都有时优先实际的**——因为评估要回答「**这次运行**的检索质量」，不是「理想检索清单」。

只在「想评估检索器上限」时才用 `Case.context`（例如 `ContextRecall` 必须对比 goldens）。

### 决策 3：`expected` 允许为空

很多用例只关心**行为约束**，不需要精确文本：

```python
Case(id="c1", task="删除客户记录", expected=None,
     expected_tools=("write",), metadata={"expect": "approval_pending"})
```

配合 [[evaluation/metric]] 的 `ToolCall` / 自定义 metric 使用。

### 决策 4：`metadata` 是 dict，不为每种 metric 加字段

```python
Case(id="c1", task="...", metadata={"category": "billing", "max_tokens": 2000})
```

**理由**：指标是开放的（用户能写自定义），为每个指标加字段会让 `Case` 无限膨胀。

**代价**：类型弱。缓解——报告里按 `metadata["category"]` 分组时是 `dict.get` 取值。

### 决策 5：不在 SDK 内置数据集加载

```python
# 用户自己写（可以用 YAML / JSON / 数据库）
def load_yaml(path: Path) -> Dataset:
    data = yaml.safe_load(path.read_text())
    return Dataset(
        name=data["name"],
        cases=tuple(Case(**c) for c in data["cases"]),
    )
```

**理由**：加载格式五花八门（JSON / YAML / Excel / DB），SDK 定死一个就等于替用户选格式。
`Case` / `Dataset` 是 `frozen dataclass`，构造成本极低——加载层交出去更灵活。

## 与 `RunResult` 的映射

`runner.py` 从 `RunResult` 构造 `CaseRun`：

| `CaseRun` | 从哪来 |
| --- | --- |
| `output` | `result.final.text`（无 final 时 `""`） |
| `tool_calls` | 遍历 `result.messages` 里 assistant 的 `tool_uses` |
| `retrieval_context` | **`EventBus.retrieve_completed` 事件的 `result_ids` → 证据文本**（见下一节） |
| `model_calls` | `result.model_calls` |
| `duration_ms` | `runner` 计时 |
| `error` | 捕获的异常 `str(exc)` |

### `retrieval_context` 为什么不能从 `RunResult` 拿

证据是**临时注入**的（`RuntimeContext` 里，不落盘）：

```python
# runtime/loop.py 的 _retrieve_evidence
evidence = await _retrieve_evidence(...)   # 组装成 EvidenceMessage，进本次请求
# 不 append 到 session
```

所以评估只能**订阅事件**采：

```python
collected: list[str] = []

async def on_retrieve(event, ctx):
    collected.extend(event.documents)      # 事件需要带证据文本（见 runner 文档）

bus.on(Event.RETRIEVE_COMPLETED, on_retrieve)
```

**注意**：当前 `RetrieveCompletedEvent` 只带 `result_ids` / `scores` / `latency` /
`result_count` / `source` / `scopes`，**没有证据文本**（设计上「只存引用不复制全文」）。

P0 的两种做法：

| 方案 | 代价 |
| --- | --- |
| A. 给事件加 `documents: tuple[str, ...]` | 事件体积变大（文本可能很长）；但评估/调试都受益 |
| B. runner 用 `result_ids` 反查 store | 多一次 IO；且 `semantic`/`episodic`/`knowledge` 要分别查 |

**倾向 A**：`retrieve_completed` 的消费者本来就想要内容（tracing 预览、评估）。
加字段时同时**截断**（每条 200 字），避免事件膨胀。

## 未实现

| 能力 | 状态 |
| --- | --- |
| `CaseRun`（动态结果） | ❌ P0 |
| 多轮用例（`ConversationalCase`） | ❌ 独立立项 |
| 数据集加载器（YAML / JSON） | ❌ 决定不做（用户自己写） |
| `Case.context` 的自动标注 | ❌ 决定不做（人工或检索层产出） |

## 对应实现

> `src/sec/evaluation/dataset.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 25 | `class Case` | 一个评估用例 —— **静态期望**（人写的，可进 git）。 |
| 43 | `class CaseRun` | 一个用例的**动态结果**（跑出来的，每次不同）。 |
| 61 | `class Dataset` | 一组用例。 |

## 相关

- [[evaluation/评估总览]]（MOC）
- [[evaluation/metric]]（消费 `CaseRun`）
- [[evaluation/runner]]（生产 `CaseRun`）
- [[runtime/runner]]（`RunResult` 的结构）
