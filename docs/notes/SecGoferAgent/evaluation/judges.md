---
tags: [evaluation, judges]
所属模块: src/sec/evaluation/judges.py
status: implemented
---

# LLM 指标（judges）

> 对应源码：`src/sec/evaluation/judges.py`
> 上游：[[evaluation/metric]]（`Metric` 协议 / `MetricResult` / `Diagnosis`）
> 下游：[[evaluation/runner]]（`evaluate()` 调 `measure`）

## 职责

三个需要 LLM 参与的指标。和 P0 的离线指标相比，它们的共同点是：

| 共同契约 | 说明 |
| --- | --- |
| **构造时注入 `provider`** | 不读全局配置，指标是纯对象 |
| **失败不抛异常** | 返回 `score=0.0` + `reason`，一次 judge 失败不该中断整批 |
| **用 `CallKind.EVALUATION_JUDGE` 记账** | 评估花的钱和被测 Agent 花的钱分开统计 |
| **输出 `Diagnosis`** | 没过时给出 `category` / `evidence` / `suggestion`，供 [[evaluation/remedy]] |

## 三个指标

### `GEval` —— 按自然语言标准打分

```python
GEval(provider=judge, criteria="回答必须给出明确结论", threshold=0.7)
GEval(provider=judge, steps=("是否引用了证据", "结论是否明确"), threshold=0.6)
```

`criteria` 和 `steps` 二选一（都给时 `criteria` 优先）。

**提示词结构**：评分标准 → 任务 → 候选输出 → 「先写判断步骤，最后一行只输出 JSON」。

**不用 token 概率加权**：DeepSeek 等 provider 不返回 logprobs，强制走「自报分数」。

**解析容错**：模型常在 JSON 外面加解释或代码块 → 用 `{.*}` 正则抓取，失败返回 0 分 + 原文片段。

### `Faithfulness` —— claim 是否有依据

```python
Faithfulness(provider=judge, threshold=0.8)
```

流程：把输出拆成 claim → 逐个判断能否由 `run.retrieval_context`（或 `case.context`）支持 → `score = supported / total`。

**无上下文时返回 1.0 且不调 LLM**：这是「不适用」不是「失败」，白花钱调 judge 是浪费。

`Diagnosis.category = "unsupported_claim"`，`suggestion` 是「只用上下文里的内容」。

#### 为什么需要它（放开 `corpora` 的前置条件）

| 指标变化 | 说明 |
| --- | --- |
| `ExactMatch` ↑ + `Faithfulness` ↑ | 真的变好了 |
| `ExactMatch` ↑ + `Faithfulness` ↓ | **抄了答案**（检索到原文），拒绝 |

见 [[evaluation/bounds]] 的 `corpora` 裁决。

### `AnswerRelevancy` —— 反推问题

```python
AnswerRelevancy(provider=judge, embedder=embedder, threshold=0.8)
AnswerRelevancy(provider=judge)          # 无 embedder，阈值自动该更松
```

RAGAS 的做法：从答案反推 3 个问题 → 与原 task 比相似度。

**两种相似度**：

| embedder | 算法 | 建议阈值 |
| --- | --- | --- |
| 有 | 余弦相似度 | 0.8 |
| 无 | **字符 bigram 覆盖率** | 0.5 |

**为什么无 embedder 时用字符 bigram 而不是按空格切词**：中文没有空格，「判断风险等级」会被当成一个 token，和「如何判断风险」零重合。字符 bigram（`判断`/`断风`/`风险`/…）才对中文有效。

代价：这种近似很粗糙，所以默认阈值降到 0.5。有 embedder 时应当调高。

## 关键决策

### 决策 1：judge 失败返回低分而不是抛异常

| 方案 | 问题 |
| --- | --- |
| 抛异常 | 整个 case 的评估中断，其他指标拿不到结果 |
| **返回 `score=0.0` + `reason="judge 调用失败: ..."`** | 报告能看出「是 judge 挂了还是真答错了」 |

### 决策 2：`run_case` / `evaluate` 必须能注入 `provider`

否则评估只能在「有 API key 的机器」上跑，CI 里不可用。这是 P0 阶段就发现的缺口（`Agent.run()` 有 `provider=`，`run_case` 原本没透传）。

### 决策 3：不实现 `ContextPrecision` / `ContextRecall`

需要 `Case.context` 的人工标注（goldens），搭数据集成本高。等 P0/P1 用起来、确认真需要再说。

## 未实现

| 指标 | 状态 |
| --- | --- |
| `ContextPrecision` / `ContextRecall` | ✅ 已实现（需要 `case.context` goldens 才生效） |
| `TaskCompletion` / `ToolCorrectness` 完整版 | ❌ 用 `ToolCall` + `GEval` 组合替代 |
| Bias / Toxicity | ❌ 护栏已能做，重复实现两套判定标准会打架 |

## 参考分析

| 框架 | 借鉴 | 不抄 |
| --- | --- | --- |
| **DeepEval** | G-Eval 的 criteria / steps 二选一 | token 概率加权（provider 不支持） |
| **RAGAS** | faithfulness 的 claim 拆分、answer_relevancy 的「反推问题」 | 纯函数式（无阈值/原因） |

## 对应实现

> `src/sec/evaluation/judges.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 63 | `class GEval` | 按自然语言标准打分（DeepEval 的 G-Eval 思路）。 |
| 124 | `class Faithfulness` | 输出的每个 claim 是否被检索到的上下文支持。 |
| 207 | `class AnswerRelevancy` | 从答案反推问题，与原 task 的语义相似度（RAGAS 做法）。 |
| 296 | `class ContextPrecision` | 检索到的 chunk 里，**相关的**是否排在前面（类似 MAP@k）。 |
| 369 | `class ContextRecall` | `case.context`（goldens）里的每个 claim 是否出现在实际检索里。 |

## 相关

- [[evaluation/metric]]（协议与 `MetricResult`）
- [[evaluation/diagnosis]]（`Diagnosis` 三段）
- [[evaluation/remedy]]（诊断驱动纠正）
- [[evaluation/runner]]（调用 `measure`）
- [[evaluation/评估总览]]
