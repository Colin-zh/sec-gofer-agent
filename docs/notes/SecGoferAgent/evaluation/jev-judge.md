---
tags: [evaluation, design, judge]
所属模块: src/sec/llm/jev.py
status: implemented; 方案 B（Judge 协议 + LLMJudge/JevJudge）已落地
---

# Jev judge（jeveval）

> Jev = 结构化决策服务（`src/sec/llm/jev.py::JevClient`），`POST /v1/systemone` → `{answers}`。
> 目标：让 Jev 作为评估的 **judge 后端**，与 LLM judge（`ModelProvider.complete`）平行。

## 定位（已定）

- **Jev 当 judge**（不是「评估 Jev 的决策」）。
- 接口 = `JevClient.predict(state, questions) -> {answers, usage, routing?}`。

## Jev 原语（完整）

**只有三个判定原语 + 一个图像定位原语。没有第四种类型、没有自由文本抽取、没有数值回归。**
这条边界是「哪些指标能换 Jev」的根本依据——**Jev 只能回「标定的离散判定」，不能生成文本**。

| 原语 | 问法 | 你发（question 字段） | 拿回（answer 字段） | 限制 |
| --- | --- | --- | --- | --- |
| `noul` | 是否为真 | `{type:"noul", instructions, criteria:{true,false}?}` | `{"type":"noul", "noul": <0~1>}` | 无 `confidence`（概率本身就是全部信号） |
| `choice` | 选哪个 | `{type:"choice", instructions, criteria:{选项:描述}}` | `{"type":"choice", "choice": <str>, "confidence": <0~1>, "probabilities": {选项:概率}}` | ≤255 选项 |
| `score` | 处于哪一级 | `{type:"score", instructions, criteria:[级1,级2,…]}` | `{"type":"score", "score": <概率加权位置>, "confidence": <0~1>, "legend": {idx:描述}, "probabilities": {idx:概率}}` | 2~10 级 |
| `box` | 图里定位 | 需图像 `assets` | 边界框 | 需图像输入（**sec 不移植**） |

### confidence 语义

`confidence ∈ [0,1]`：概率集中在单一结果上 = 1；均匀分布 = 0。Choice / Score 都有；Noul 没有（`noul` 概率即信号）。

### 官方响应示例

```json
{
  "answers": {
    "department": {"type": "choice", "choice": "technical", "confidence": 0.78,
                   "probabilities": {"technical": 0.85, "sales": 0.0, "billing": 0.15}},
    "frustration": {"type": "score", "score": 1.0, "confidence": 1.0,
                    "legend": {"0": "Calm", "1": "Frustrated", "2": "Very angry"},
                    "probabilities": {"0": 0.0, "1": 1.0, "2": 0.0}},
    "is_urgent": {"type": "noul", "noul": 1.0}
  }
}
```

## 指标可替换性（以「判定 vs 生成」为界）

### ✅ 判定型（Jev 单请求吃下，7 个）

| 指标 | Jev 原语 | 说明 |
| --- | --- | --- |
| `ContextPrecision`(With/WithoutReference) | `noul` × N chunk | 每个 chunk 一个「有用吗」→ P(有用) 直接当 verdict |
| `ContextRelevance` 0/1/2 | `score`（3 级） | 不相关 / 部分 / 完全 |
| `ResponseGroundedness` 0/1/2 | `score`（3 级） | 无支撑 / 部分 / 完全 |
| `AnswerAccuracy` 0/2/4 | `score`（3 级） | 不符 / 部分 / 完全 |
| `SQLSemanticEquivalence` | `noul` | 语义等价吗 |
| `AgentGoalAccuracyWithReference` | `noul` | 达成目标吗 |
| `DomainSpecificRubrics` / `InstanceSpecificRubrics` 1~5 | `score`（5 级） | rubric 就是 5 级有序评分 |

### 🟡 混合型（判定段换 Jev，生成段保留 LLM）

| 指标 | 生成段（LLM） | 判定段（Jev） |
| --- | --- | --- |
| `Faithfulness` | 拆 claim | 每 claim「被上下文支持吗」→ `noul` |
| `FactualCorrectness` | 拆 claim | 每 claim 对 reference 的 NLI → `noul` |
| `NoiseSensitivity` | 拆陈述 | 每陈述对 context 的 NLI → `noul` |
| `AnswerCorrectness` | 拆陈述 | 每陈述 TP/FP/FN → `choice`(3 项) |
| `TopicAdherence` | 抽主题 | 拒答判定 → `noul`；主题在不在允许表 → `noul` |
| `ContextRecall` | （隐式）拆 reference 要点 | 每要点「检索到了吗」→ `noul` |
| `AgentGoalAccuracyWithoutReference` | 推断 user_goal | 目标 vs 终态 → `noul` |
| `CompressionQuality` | 拆 source/summary 成 claim | 忠实（source 支持吗）+ 覆盖（summary 里保留吗）→ `noul` |

### ❌ 生成型（Jev 替代不了）

| 指标 | 原因 |
| --- | --- |
| `ContextEntityRecall` | 要先抽实体集（生成） |
| `AnswerRelevancy` | 要先反推问题（生成）+ 相似度 |
| `SummaryScore` | 关键短语/问题/答案全是生成 |

## Judge 抽象（设计）

```python
class JevJudge:
    """Jev 作为 judge 后端：把指标判定翻译成 state + questions。"""

    def __init__(self, jev: JevClient) -> None:
        self.jev = jev

    async def noul(self, state, instructions, *, criteria=None) -> float:
        """yes/no → P(yes) ∈ [0,1]。"""
        q = {"type": "noul", "instructions": instructions}
        if criteria is not None:
            q["criteria"] = criteria
        answers = await self._ask({"_q": q}, state)
        return answers["_q"]["noul"]

    async def score(self, state, instructions, *, levels: list[str]) -> float:
        """有序分级 → 概率加权位置（0 基）。"""
        answers = await self._ask({"_q": {"type": "score", "instructions": instructions, "criteria": levels}}, state)
        return answers["_q"]["score"]

    async def choice(self, state, instructions, *, options: dict[str, str]) -> str:
        answers = await self._ask({"_q": {"type": "choice", "instructions": instructions, "criteria": options}}, state)
        return answers["_q"]["choice"]

    async def _ask(self, questions: dict, state) -> dict:
        result = await self.jev.predict(state=state, questions=questions)
        return result["answers"]
```

### 指标如何接入（决策点，二选一）

- **A. `judge` 二选一参数**：判定型指标加 `jev: JevJudge | None = None`，传了就走 Jev、没传走 `provider`。改动小，但每个指标两条分支。
- **B. `Judge` 协议 + `LLMJudge`/`JevJudge`**：判定型指标构造时收 `judge: Judge`，彻底解耦。改动大，但更干净。

**建议先 A**（增量、不动现有 `provider` 路径），等 7 个判定型指标都跑顺了再评估要不要抽象成 B。

## 7 个判定型指标的 question 模板 + 映射

### ContextPrecision*（逐 chunk `noul`）

```python
state = {"question": user_input, "answer": reference_or_response, "chunk": chunk}
questions = {"useful": {"type": "noul", "instructions": "这个 chunk 对回答该问题（以 answer 为准）有用吗？"}}
# verdict = answers["useful"]["noul"]  # P(有用)，连续值直接进 AP
# AP = Σ_k (P_k × rel_k) / Σ rel_k，其中 rel_k = P(useful)（连续版，比 0/1 阈值更标定）
```

### ContextRelevance / ResponseGroundedness / AnswerAccuracy（`score` 3 级）

```python
# 共享映射：score ∈ [0,2] → value = score / 2
questions = {"rating": {"type": "score", "instructions": "...",
                        "criteria": ["不相关", "部分相关", "完全相关"]}}   # 以 ContextRelevance 为例
# value = answers["rating"]["score"] / 2
```

### DomainSpecificRubrics / InstanceSpecificRubrics（`score` 5 级）

```python
questions = {"rubric": {"type": "score", "instructions": "按 rubric 打分",
                        "criteria": ["完全错误", "部分正确有重大错误", "基本正确缺细节",
                                     "正确仅轻微遗漏", "完全正确"]}}
# value = answers["rubric"]["score"] + 1   # 0 基 → 1~5（或 /4 → 0~1）
# feedback 文本 → 改用 answers["rubric"]["probabilities"]（每级置信度，更可审计）
```

### SQLSemanticEquivalence / AgentGoalAccuracyWithReference（`noul`）

```python
questions = {"ok": {"type": "noul", "instructions": "两条 SQL 语义等价吗？"}}
# value = answers["ok"]["noul"]   # 连续 0~1（也可阈值化回 1/0）
```

## 关键决策

| # | 决策 | 结论 |
| --- | --- | --- |
| 1 | Jev 角色 | judge 后端（非「评估 Jev」） |
| 2 | 接入方式 | **方案 B**：`Judge` 协议 + `LLMJudge`/`JevJudge`，指标构造时收 `judge: Judge`（生成型步骤仍收 `provider`） |
| 3 | `noul` 概率怎么用 | 判定型直接当连续 verdict（比阈值更标定）；需要硬判定时再阈值化 |
| 4 | rubric 的 feedback | 用 `probabilities`（每级置信度）替代自由文本 feedback |
| 5 | 混合型指标 | 生成段仍走 `provider`，判定段走 `judge`（默认 LLMJudge，可换 JevJudge） |
| 6 | Jev 优先 | `resolve_judge(settings, provider, kind)`：有 `JEV_BASE_URL` 用 Jev，否则用 LLM；护栏与混合型指标都收 `settings` 以启用 |

## 分期

### 第一步 —— JevJudge 基座 ✅
1. `sec/llm/judge.py`：`JevJudge`（`noul`/`choice`/`score` 三个薄封装）。

### 第二步 —— 7 个判定型指标接入（参数 A）✅
`ContextPrecision*` / `ContextRelevance` / `ResponseGroundedness` / `AnswerAccuracy` /
`SQLSemanticEquivalence` / `AgentGoalAccuracyWithReference` / `DomainSpecificRubrics` / `InstanceSpecificRubrics`
各加 `jev: JevJudge | None = None`，`jev` 非空走 Jev 路径。

### 第三步 —— 混合型指标 ✅
保留 LLM 生成段，判定段切 `JevJudge`：`Faithfulness` / `FactualCorrectness` / `NoiseSensitivity` /
`AnswerCorrectness` / `TopicAdherence` / `ContextRecall` / `AgentGoalAccuracyWithoutReference`。

### 第四步 —— Judge 协议（方案 B）✅
`sec/llm/judge.py`：`Judge` 协议 + `LLMJudge` + `JevJudge`。判定型指标收 `judge: Judge`，
混合型指标收 `provider`（生成）+ `judge`（判定，默认 `LLMJudge(provider)`）。

## 解析契约：认不出来就报错

`Judge` 的四个原语都会把**模型/后端输出**翻译成结构化答案。翻译失败时**必须报错**
（`ValueError`），不能返回一个「看起来像判定」的默认值——否则报告里会出现
「0 分」或「不通过」，而真相是**根本没判出来**（见 [[工程质量门禁]] 静默失效）。

| 原语 | 解析规则 | 失败时 |
| --- | --- | --- |
| `noul` | 前缀匹配：`YES/TRUE/Y/T/1/是/对` → 1.0；`NO/FALSE/N/F/0/否` → 0.0 | `ValueError("判定输出不是 YES/NO：…")` |
| `score` | 抽第一个整数当等级序号；超出范围夹到 `[0, len(levels)-1]` | `ValueError("打分输出里没有等级序号：…")` |
| `decide` | 每问一答的 JSON；缺任何一个问题的答案都算失败 | `ValueError("缺少这些问题的答案：[…]")` |
| `choice` | 原样返回，由分类器校验是否在 labels 内 | 分类器记 `status="error"` |

两个刻意的取舍：

- **中文只认「是 / 对 / 否」开头，不收「不」**——「不错」是好评，`startswith("不")` 会把它判成否。
- **越界序号夹取而不是报错**：模型给 `5` 而只有 3 档，是尺度理解偏差，夹到最后一档比整条失败更有用。

## 相关

- [[evaluation/评估总览]]（MOC）
- [[evaluation/指标速查]]（判定型 / 混合型指标的后端三档）
- [[evaluation/指标详解]]（全部指标的计算逻辑）
- [[prompt/提示词总览]]（LLM judge 的 prompt 组件）
- [[llm/jev]]（Jev 客户端）
