---
tags: [messages, design, context]
所属模块: src/sec/agent/context.py
---

# 上下文窗口管理设计

> 对应源码：`src/sec/agent/context.py`
> 参考 sec-main `_types/context.py`（TokenEstimator）与 `_runtime/budget.py`（context_pressure），**仅作思路参考，不照搬**。

## 职责

上下文窗口管理，回答三个问题：**该送什么给模型、什么时候送不下、送不下了怎么办**。

五项职责：

1. **组装（Assembly）**：把 system prompt、历史消息、工具定义、检索知识拼成完整输入
2. **Token 估算**：估算完整输入的 token 数
3. **压力评估**：判断是否达到压缩阈值
4. **窗口裁剪（Trim）**：超限时按策略删减历史
5. **历史压缩（Compaction）**：对过早历史做摘要

## 模块结构决策

**五项职责都在 `agent/context.py`（单文件）**。

context 归属 agent 层（运行时）：
- messages 包保持纯数据（message、usage），context 是运行时逻辑，不属于数据层
- context 的消费方是 [[loop]]，放同一层内聚

依赖约束：agent 层可依赖 messages / llm / tools，但 context 仍用两个手段保持可插拔与可测试：
- **可插拔抽象**：`TokenEstimator`、`Summarizer` 用 Protocol，P1 默认实现（启发式/截断式）不调模型
- **参数化**：`assemble` 的工具定义用参数传入

拆分信号：文件超 ~500 行，或某职责需独立演化时，再拆成 `context/` 包。

## 核心抽象

### 1. TokenEstimator（可插拔估算契约）

```python
@runtime_checkable
class TokenEstimator(Protocol):
    def estimate_tokens(
        self,
        messages: Sequence[AnyMessage],
        tools: Sequence[ToolDefinition],
    ) -> int:
        """估算完整模型输入的 token 数（消息 + 系统指令 + 工具定义）。"""
```

- **Protocol**（结构化子类型）：不同模型可插拔实现
- 估算**完整输入**（含工具定义，JSON Schema 也占 token）
- P1 默认：启发式估算；P2 起按模型 tokenizer 精确

### 2. 上下文压力评估（ContextBudget）

```python
type PressureAction = Literal["allow", "compact", "request_final"]

@dataclass(frozen=True)
class PressureDecision:
    action: PressureAction
    reason: str
    estimated_tokens: int
    threshold_tokens: int
```

```python
class ContextBudget:
    def evaluate(
        self,
        *,
        estimated_tokens: int,
        context_window_tokens: int,
        compression_threshold: float,   # 如 0.8
        max_output_tokens: int,
        already_compacted: bool,
    ) -> PressureDecision: ...
```

三级决策：

| 条件 | action | 含义 |
| --- | --- | --- |
| `estimated < threshold` | `allow` | 有空间，正常发送 |
| 超阈值且未压缩过 | `compact` | 触发压缩 |
| 超阈值且已压缩过 | `request_final` | 压无可压，请模型直接收尾 |

阈值：`min(int(window * threshold), window - max_output)`（预留输出空间）。

### 3. 组装（assemble）

```python
def assemble(
    system_prompt: str,
    history: Sequence[AnyMessage],
    tools: Sequence[ToolDefinition],      # 参数传入，不 import tools
    retrieved: Sequence[AnyMessage],      # 检索知识（来自 memory，见边界）
) -> list[AnyMessage]: ...
```

组装顺序：`system → 历史（裁剪后）→ 检索知识 → …`。这是 context 的**正向职责**——不只是删，更是拼。

### 4. 裁剪（trim）

```python
def trim(
    messages: Sequence[AnyMessage],
    *,
    keep_system: bool = True,
    max_messages: int | None = None,
    max_tokens: int | None = None,
) -> list[AnyMessage]: ...
```

保留优先级：`system` → 最近消息 → 关键工具结果 → 裁掉中间最旧的普通消息。

### 5. 压缩（Compaction + Summarizer）

```python
@runtime_checkable
class Summarizer(Protocol):
    def summarize(self, messages: Sequence[AnyMessage]) -> str: ...

def compact(
    messages: Sequence[AnyMessage],
    summarizer: Summarizer,
) -> list[AnyMessage]: ...
```

- **Summarizer 注入**（依赖倒置）：P1 默认「截断式摘要」（纯字符串，不调模型），P2 起 llm 层注入「模型摘要」
- 摘要产物承载：context 只产出摘要文本，由 [[loop]] 决定注入方式（不新增消息角色）

## 与 message / memory / budget 的边界

| 层 | 关注 | 职责 |
| --- | --- | --- |
| [[message]] | 内容 | 谁在何时说了什么（数据） |
| **context（本模块）** | **空间 + 窗口** | 组装、估算、压力评估、裁剪、压缩 |
| [[short_term]] 等（memory 包） | **持久** | 跨会话记忆，检索结果注入 context |
| loop / budget（agent 层） | **次数** | 调用步数、重试、收尾 |

**分离派原则**：

> - context = **临时窗口**：「这次送什么」
> - memory = **持久信息**：「长期记住什么」
> - 连接：memory 的**检索结果**在 assemble 阶段注入 context

context 管「空间」（token 预算），loop 管「次数」（调用步数）——两个维度，互不越界。

## 设计决策表

| 决策 | 理由 |
| --- | --- |
| TokenEstimator 用 Protocol | 可插拔，不同模型 tokenizer 不同 |
| 估算含工具定义 | 工具 JSON Schema 也占 token，漏算导致超窗 |
| 三级压力决策 | allow / compact / request_final 覆盖「有空间 / 该压 / 压无可压」 |
| `already_compacted` 标记 | 防止重复压缩死循环 |
| 阈值预留输出空间 | 确保模型有空间生成回答 |
| Summarizer 注入 | 依赖倒置，messages 包不依赖 llm |
| 组装工具定义参数化 | 不 import tools，保持 messages 底层 |
| 决策与执行分离 | context 只评估不执行；压缩/裁剪由 [[loop]] 触发 |

## 演进 roadmap

| 特性 | 时机 |
| --- | --- |
| 精确 tokenizer（tiktoken 等） | P2 |
| 模型生成摘要（注入 Summarizer） | P2 |
| 多级压缩策略 | P3 |
| 拆分为 `context/` 包 | 文件超 500 行时 |

## 依赖关系

- 依赖：[[message]]（消息序列）、[[usage]]（历史实际用量辅助估算）、[[settings]]（窗口大小 / 阈值配置）
- P1 不依赖 llm（截断式摘要）；P2 起通过 [[base]] 注入模型摘要
- 被调用：[[loop]]（送模型前评估压力）

## 相关

- [[通用Agent SDK架构]]
- [[项目目录结构]]
- [[message]]
- [[usage]]
- [[loop]]
- [[settings]]
- [[short_term]]
