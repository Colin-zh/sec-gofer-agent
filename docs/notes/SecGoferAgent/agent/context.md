---
tags: [agent, design, context]
所属模块: src/sec/agent/context.py
---

# 上下文窗口管理设计

> 对应源码：`src/sec/agent/context.py`（P2 实现）

## 职责（先看这个）

**context = 管好「送给模型的东西」**，回答三个问题：**该送什么、什么时候送不下、送不下了怎么办**。

五项职责：组装（拼 system+历史+工具）、token 估算、压力评估、窗口裁剪、历史压缩。

## 核心抽象（重点代码 + 说明）

### 1. TokenEstimator：可插拔估算

```python
class TokenEstimator(Protocol):
    def estimate_tokens(self, messages, tools) -> int: ...
```

P1 用启发式估算，P2 起按模型 tokenizer 精确。

### 2. ContextBudget：压力评估（三级决策）

```python
type PressureAction = Literal["allow", "compact", "request_final"]

class ContextBudget:
    def evaluate(self, *, estimated_tokens, context_window_tokens,
                 compression_threshold, max_output_tokens, already_compacted) -> PressureDecision: ...
```

| 条件 | action |
| --- | --- |
| 低于阈值 | `allow`（正常发送） |
| 超阈值且未压缩过 | `compact`（触发压缩） |
| 超阈值且已压缩过 | `request_final`（请模型直接收尾） |

### 3. 组装 / 裁剪 / 压缩

- `assemble`：system prompt + 历史 + 工具 + 检索知识 → 完整输入
- `trim`：超限时按优先级保留（system → 最近消息 → 关键工具结果）
- `compact`：对过早历史做摘要（P1 截断式，P2 模型摘要注入）

## 关键决策

### 决策 1：TokenEstimator 用 Protocol

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. 固定实现 | 硬编码一种估算 | 简单 | 不同模型 tokenizer 不同 | 低 |
| B. Protocol | 可插拔 | 适配不同模型 | 需定义契约 | 高 |

**选择 B**。

### 决策 2：三级压力决策

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. 只裁剪 | 超限就裁 | 简单 | 无「压无可压」兜底 | 低 |
| B. 三级（allow/compact/request_final） | 分级决策 | 覆盖「有空间/该压/压无可压」 | 决策逻辑 | 高 |

**选择 B**。

### 决策 3：Summarizer 注入（依赖倒置）

压缩的「模型摘要」通过 `Summarizer` Protocol 注入，P1 默认截断式（不调模型），P2 起 llm 层注入模型摘要——context 不直接依赖 llm。

## 参考分析（开源框架）

| 框架 | 参考点 |
| --- | --- |
| **pi**（开源） | compaction（阈值触发、结构化摘要、cut point 规则） |
| **LangChain** | `trim_messages` / summary memory |

## 相关

- [[message]]（消费消息序列）
- [[usage]]（历史用量辅助估算）
- [[loop]]（送模型前评估压力）
- [[settings]]（窗口/阈值配置）
- [[通用Agent SDK架构]]
- [[项目目录结构]]
