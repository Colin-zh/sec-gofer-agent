---
tags: [runtime, design, context]
所属模块: src/sec/runtime/context.py
status: implemented
---

# 模型视图与压缩（context）

> 对应源码：`src/sec/runtime/context.py`（306 行）
> 上游：[[runtime/loop]]　下游：`session`（树操作）

## 职责

两件事：**组装给模型看的消息视图**、**超阈值时压缩**。

```
session.history()（完整树）
    + system_prompt
    + evidence（临时证据）
    + procedural（规则/技能正文）
        ↓  ContextManager.assemble()
    req_messages（本次发给模型的视图）
        ↓  evaluate() → compact()
    树层面 append summary 节点 + firstKeptEntryId
```

**不负责**：树的存储（`session`）、决策要不要压缩（`ContextBudget` 按比例判断）、
摘要的语义质量（`Summarizer` 实现）。

## 核心抽象（9 个类型）

### 估算层

| 类型 | 用途 |
| --- | --- |
| `TokenEstimator`（Protocol） | 估算消息的 token 数 |
| `CharCountEstimator` | 默认实现：按字符数粗估（**不调 tokenizer，O(n) 且零依赖**） |

```python
class CharCountEstimator:
    """字符数 / 系数 ≈ token 数。

    为什么不用 tiktoken：
    - 各厂商分词器不同，用一个近似总有误差
    - 引入 200MB 依赖，只为「判断要不要压缩」
    - 压缩阈值本身是模糊的（0.8 还是 0.75 都行），不值得精确
    """
```

### 预算层

```python
class ContextBudget:
    """三级压力决策：allow / compact / request_final。"""

    def __init__(
        self,
        context_window_tokens: int,
        max_output_tokens: int = 4096,
        compression_threshold: int | None = None,
    ) -> None: ...

    def evaluate(self, estimated: int) -> PressureDecision: ...
```

| 决策 | 条件 | 动作 |
| --- | --- | --- |
| `allow` | 用量 < 阈值 | 正常请求 |
| `compact` | 阈值 ≤ 用量 < 硬上限 | 压缩后重试 |
| `request_final` | 靠近硬上限 | 让模型收尾（不再追问） |

**为什么三级而不是二级**：压缩后可能还是超——`request_final` 是最后的逃生口，
比「直接报错」对用户体验好。

### 摘要层

| 类型 | 用途 |
| --- | --- |
| `Summarizer`（Protocol） | 把一段消息摘要成文本 |
| `TruncatingSummarizer` | 默认：直接截断（不调模型，零成本） |
| `LlmSummarizer` | 调模型生成结构化摘要（`## Goal` / `## Progress` / `## Next`） |
| `SummaryResult` | 摘要结果（含 `tokens_before` / `tokens_after`） |

`LlmSummarizer` 的默认模板（`_DEFAULT_SUMMARY_FORMAT`）刻意用**结构化三问**：

```markdown
## Goal        [用户目标]
## Progress
### Done      [已完成]
### In Progress  [进行中]
## Next Steps  [下一步]
```

**为什么结构化**：自由文本摘要容易丢「还差什么」，而续跑最需要知道的就是这个。

### 结果层

| 类型 | 用途 |
| --- | --- |
| `ContextFragment` | 一段可组装的上下文（来源 + 内容） |
| `CompactResult` | 压缩结果：`summary` / `tokens_before` / `tokens_after` / `dropped` |
| `ContextManager` | 门面：`assemble()` / `evaluate()` / `compact()` / `estimate()` |

## 关键决策

### 决策 1：压缩是**树操作**，不是消息操作

```python
path = session.collect(stop_at_first_kept=True)   # 树上当前路径
result = await context_manager.compact(path)
session.append_summary(result.summary, first_kept_id=...)
```

| 方案 | 问题 |
| --- | --- |
| A. 改写消息列表（删掉旧消息） | 破坏审计；续跑读回时「历史消失」 |
| B. 只改发给模型的视图（不动树） | 每 turn 都要重算，且树无限增长 |
| **C. 树上 append summary + `firstKeptEntryId`** | ✅ 原始消息保留（可回溯），视图按 summary 起 |

**这是 pi 的做法**（`firstKeptEntryId` 同名字段）。收益：任何时刻都能「展开原文」审计。

### 决策 2：压缩后不重置 flag，run 内只压一次

```python
compacted = False   # run 级布尔
...
if pressure.action == "compact" and not compacted:
    ... compact ...
    compacted = True    # 之后不再压
```

**为什么**：连续压缩会反复调摘要模型（钱），而第二次压缩收益很小。
真到硬上限时走 `request_final`。

### 决策 3：`compact` 失败不中断 run

```python
try:
    result = await context_manager.compact(path)
except Exception:
    # dispatch compact_failed 事件；继续用原视图请求
```

**理由**：摘要失败是「辅助功能失败」，不该让主对话挂掉。
`metrics` 里 `sec.context.compact_failed` 会计数——运维能发现。

### 决策 4：证据与 procedural 是「视图补充」，不进树

```python
assembler.assemble(system_prompt, session.history(), tools, evidence, procedural=snapshot)
```

| 内容 | 在哪 |
| --- | --- |
| `session.history()` | 树（持久） |
| `evidence`（检索结果） | 只进本次 `req_messages` |
| `procedural`（规则/技能正文） | 同上 |

**为什么**：它们是「每 turn 重新计算的视图」，落盘会让树里混进重复快照。

## 参考分析

| 框架 | 压缩方式 | 借鉴点 | 差异 |
| --- | --- | --- | --- |
| **pi** | 树上 `firstKeptEntryId` + summary 节点 | **树层面切分**（我们完全对齐） | 它还有 branch summary（分支压缩），我们暂未做 |
| **Claude Code** | 自动 compact + `/compact` 手动 | 用户可主动触发 | 我们只有自动 |
| **LangChain** | `ConversationSummaryMemory` | 摘要 + 保留最近 N 条 | 它是消息列表替换，无树概念 |
| **OpenAI Assistants** | 服务端自动截断 | —— | 黑盒，无法审计 |

**共识**：**保留原文 + 视图用摘要** 是唯一不丢信息的方案；
「删除旧消息」的做法在需要审计/续跑的场景都会出问题。

## 与其他模块的关系

```
loop（每 turn）
   ├── ContextManager.assemble()   → 视图
   ├── ContextManager.evaluate()   → 压力决策
   └── ContextManager.compact()    → 树操作（调 session + summarizer）
```

## 对应实现

> `src/sec/runtime/context.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 31 | `class TokenEstimator` | 可插拔 token 估算。 |
| 39 | `class CharCountEstimator` | 字符数估算（P2：中文系数，后置接 tokenizer 精确计数）。 |
| 64 | `class PressureDecision` | 压力评估结果。 |
| 71 | `class ContextBudget` | 三级压力决策：allow（正常）/ compact（压缩）/ request_final（收尾）。 |
| 99 | `class SummaryResult` | 摘要结果（含 usage，计入会话 totals）。 |
| 106 | `class Summarizer` | 压缩摘要（依赖倒置，context 不直接依赖 llm）。 |
| 116 | `class TruncatingSummarizer` | 截断式摘要（默认，不调模型）：拼接近期消息文本。 |
| 150 | `class LlmSummarizer` | 模型摘要（P2）：调 LLM 生成结构化摘要，工具结果截断，迭代摘要。 |
| 195 | `class ContextFragment` | 可渲染的行为上下文快照；context 不依赖具体资源来源。 |
| 202 | `class CompactResult` | 压缩结果（树层面）。 |
| 212 | `class ContextManager` | 上下文管理门面：估算 / 评估 / 组装 / 压缩。 |

## 相关

- [[runtime/loop]]（谁调 assemble / evaluate / compact）
- [[session]]（树的 `collect` / `append_summary`）
- [[messages/usage]]（`Usage` 与 token 计量）
- [[runtime/hooks]]（`before_compact` / `after_compact` / `compact_failed`）
