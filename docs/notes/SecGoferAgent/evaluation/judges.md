---
tags: [evaluation, judges]
所属模块: src/sec/evaluation/metrics/collections/
status: implemented; LLM/RAG 指标已迁入 collections
---

# LLM 指标（judges）

> 对应源码：`src/sec/evaluation/metrics/collections/`（Faithfulness / AnswerRelevancy / ContextRecall / ContextRelevance / GEval）
> 上游：[[evaluation/metric]]（协议 / `MetricResult` / `Diagnosis`）

## 职责

需要 LLM 参与的指标。原 `judges.py` 已删除，指标**溶解进 ragas 对齐的目录结构**：

| 指标 | 位置 | prompt 组件 |
| --- | --- | --- |
| `Faithfulness` | `collections/faithfulness/` | `FaithfulnessPrompt`（SchemaPrompt） |
| `AnswerRelevancy` | `collections/answer_relevancy/` | `QuestionReversePrompt`（Prompt） |
| `ContextRecall` | `collections/context_recall/` | `ContextRecallPrompt`（SchemaPrompt） |
| `ContextRelevance` | `collections/context_relevance/` | `ContextRelevancePrompt`（SchemaPrompt） |
| `GEval`（通用入口，非特定指标） | `collections/geval.py` | `GEvalPrompt`（SchemaPrompt） |

每个指标 = `metric.py`（编排）+ `util.py`（input/output dataclass + prompt 组件），与 ragas 新版
`collections/<metric>/util.py` 一一对应（见 [[prompt/提示词总览]]）。

## 共同契约

| 契约 | 说明 |
| --- | --- |
| **构造时注入 `provider`** | 不读全局配置，指标是纯对象 |
| **失败不抛异常** | `status="error"` + reason，一次 judge 失败不中断整批 |
| **`CallKind.EVALUATION_JUDGE` 记账** | 评估开销与被测 Agent 开销分开统计 |
| **输出 `Diagnosis`** | `category`/`evidence`/`suggestion`，供 [[evaluation/remedy]] |
| **prompt 组件化** | 提示词在 `util.py`，`to_string(input)` → `provider.complete` → `parse_json` → `from_dict` 校验 |

## 各指标

- **`Faithfulness`**：拆 claim → 逐个判断能否由 `retrieved_contexts` 支持 → `supported/total`。
  无检索上下文 → `status="skipped"`（不适用，不调 LLM）。
- **`AnswerRelevancy`**：反推 3 个问题 → 与原任务相似度（embedder 或字符 bigram 兜底）。
- **`ContextRecall`**：`reference` 每条能否在 `retrieved_contexts` 找到 → `found/total`。
- **`ContextRelevance`**：判断每个 chunk 与问题相关 → MAP（排名感知）。
- **`GEval`**：通用 LLM 打分**入口**（DeepEval 的 G-Eval 框架），不是特定指标——用 `criteria`/`steps`
  现场定义任意自定义 LLM 指标（与 `discrete_metric`/`numeric_metric`/`ranking_metric` 同属「自定义指标入口」）。
  参照 DeepEval `deepeval/metrics/g_eval/g_eval.py`。

## 相关

- [[evaluation/metric]]（协议与 `MetricResult`）
- [[evaluation/diagnosis]]（`Diagnosis` 三段）
- [[evaluation/remedy]]（诊断驱动纠正）
- [[prompt/提示词总览]]（judge prompt 组件）
- [[evaluation/评估总览]]
