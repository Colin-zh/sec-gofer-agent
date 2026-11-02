---
tags: [agent, design, context]
所属模块: src/sec/agent/context.py
---

# 上下文窗口管理设计

> 对应源码：`src/sec/agent/context.py`（P2 实现）
> 精华版：只记决策与关键机制。

## 职责（先看这个）

**context = 管好「送给模型的东西」**，回答三个问题：**该送什么、什么时候送不下、送不下了怎么办**。

五项职责：组装（拼 system+历史+工具）、token 估算、压力评估、窗口裁剪、历史压缩。

```python
mgr = ContextManager(estimator, budget, summarizer)
pressure = mgr.evaluate(messages, tools)     # allow / compact / request_final
messages = await mgr.compact(messages)       # 摘要旧消息 + 保留近期
```

## 边界：context 压缩 vs 长期记忆

| | context 压缩 | [[记忆总览]] 长期记忆 |
| --- | --- | --- |
| 目的 | 省 token、防超窗 | 跨会话知识复用 |
| 范围 | **当前会话内** | **跨会话** |
| 存哪 | 摘要消息（会话内） | 事实/知识向量库；Procedural 文件资源 |
| 生命周期 | 随会话 | 长期沉淀 |

长期事实整理读取持久化原始历史；压缩产物不替代来源证据。两者职责不同：压缩是「把当前对话压短」，长期记忆是「把经来源验证的知识存下来给以后用」。

## 核心抽象（重点代码 + 说明）

### 1. TokenEstimator：可插拔估算

```python
class TokenEstimator(Protocol):
    def estimate_tokens(self, messages, tools) -> int: ...

class CharCountEstimator:      # P2 启发式：字符/4（后置接 tokenizer）
    ...
```

### 2. ContextBudget：压力评估（三级决策）

```python
type PressureAction = Literal["allow", "compact", "request_final"]

class ContextBudget:
    def evaluate(self, estimated_tokens, already_compacted) -> PressureDecision: ...
```

| 条件 | action |
| --- | --- |
| 低于阈值 | `allow`（正常发送） |
| 超阈值且未压缩过 | `compact`（触发压缩） |
| 超阈值且已压缩过 | `request_final`（请模型直接收尾） |

### 3. Summarizer：依赖倒置

```python
class Summarizer(Protocol):
    async def summarize(self, messages, previous_summary=None) -> str: ...

class TruncatingSummarizer:    # 截断式（默认，不调模型）
class LlmSummarizer:           # 调 LLM 结构化摘要（P2）
```

### 4. ContextManager：门面

```python
class ContextFragment(Protocol):
    def render(self) -> str: ...

class ContextManager:
    def estimate(...) -> int
    def evaluate(...) -> PressureDecision
    def assemble(..., evidence=(), *, procedural=None) -> list[AnyMessage]
    async def compact(...) -> list[AnyMessage]   # 摘要旧 + 保留近期
```

> **assemble 定位**：是「给模型输入的组装器」（system + 检索证据 + 历史 + 工具）。P3-2 起 loop 每次模型调用前改调 `assemble`，检索证据以 `EvidenceMessage` 注入在 system 之后、历史之前——**临时上下文，不落盘**（检索轨迹走 [[hooks]] 事件，可观测）。

[[procedural]] 的规则与选中技能由 loop 按轮加载为快照，再交给 ContextManager.assemble(procedural=snapshot) 统一渲染并附加到基础 system prompt。context 通过 ContextFragment.render() 协议接收快照，不依赖具体文件来源；loop 不拼接文本。即使未启用压缩，也使用 ContextManager 的同一组装入口，只有压力评估/压缩仍由是否配置 context_manager 控制。

行为资源无论是否压缩都持续可见，并参与完整请求的 token 估算。文件正文不进入 session 历史或摘要；行为资源有独立预算，超限直接报错，不通过历史压缩或截断规则来掩盖。

assemble 不修改传入历史或基础 prompt；空片段保持原 system 文本。只有组装器负责「基础 system + 行为资源」的拼接，[[loop]] 没有第二套降级组装逻辑。ContextFragment 是结构化协议，不要求依赖或导入具体 ProceduralSnapshot。

## 关键决策

### 决策 1：摘要用新增 SummaryContent + SummaryMessage，不用 UserMessage 装

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 复用 UserMessage | 摘要塞进 user 消息 | 零改动 | 语义混淆：无法区分「用户真说的」vs「系统摘要」 |
| B. 新增 Summary 类型 | `SummaryContent` + `SummaryMessage` | 语义清晰、可审计 | 改动 messages 层 |

**选择 B**。理由：[[message]] 用「独立角色类 + type Literal 固定」正是为杜绝错配，把摘要塞进 UserMessage 是错配。pi 用专门 `CompactionEntry` 印证。

### 决策 2：压缩是 loop 内步骤 + 三类 hook 事件（对齐 pi + 可观测性）

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 纯 hook | 压缩交给外部订阅 | 灵活 | 无默认行为 |
| B. loop 内步骤（无事件） | loop 内触发/执行 | 有默认 | 外部无法拦截/观测 |
| C. loop 步骤 + 完整事件生命周期 | loop 执行，发 before/after/failed 三类事件 | 默认 + 可拦截 + 可观测 | 多事件 |

**选择 C**。压缩在 loop 内执行，同时发三个事件对齐我们 hooks 的「通知型 + 干预型」分类：

| 事件 | 时机 | 类型 | 能力 |
| --- | --- | --- | --- |
| `session_before_compact` | 压缩前 | 干预型 | 可取消（Block）或自定义摘要（replacement） |
| `session_after_compact` | 压缩成功后 | 通知型 | 携带压缩前/后 token 数（可观测） |
| `session_compact_failed` | 压缩失败/中止 | 通知型 | 携带原因（telemetry 配对） |

### 决策 3：三级压力决策（比 pi 多 request_final 兜底）

pi 只两级（压缩/不压缩），我们加 `request_final`：压无可压（已压缩仍超阈值）时请模型直接收尾，避免死循环压缩。

**时序固定**：先压缩（救），压缩后仍超阈值才 request_final（放弃）——顺序永远是「先救、后放弃」，不反着来。

### 决策 4：摘要旧消息 + 保留近期（cut point + keep_recent）

对齐 pi：从后往前累积 token，保留 `keepRecentTokens` 近期消息，cut point 之前的旧消息摘要。

### 决策 5：压缩后旧消息保留在树上，不丢弃（对齐 pi omitted）

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 丢弃旧消息 | compact 直接返回摘要+近期 | 简单 | 旧消息永久丢失，无法回溯/审计 |
| B. 保留在树 | summary 节点 + 旧消息 omitted | 可回溯、可审计 | 需树集成 |

**选择 B**（对齐 pi 的「omitted raw entries remain stored」）。实时建树：旧消息已在树上（每条 append 落盘），压缩时只「追加 summary 节点 + firstKeptEntryId 标记」到树，不删任何旧消息（见 [[session]] 决策 4）。

### 决策 6：already_compacted 状态怎么追踪

`request_final` 依赖「已压缩过」状态，追踪方式三选一：

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. run 内布尔标志 | 一次 run 压缩过一次即置位，后续超阈值就 request_final | 简单 | 极端场景可能过早收尾 |
| B. 去掉 request_final（对齐 pi 两级） | 只 allow/compact，超阈值就压，压后还超再压（限一次） | 对齐 pi，无状态追踪 | 无「压无可压」显式收尾 |
| C. token 下降检测 | compact 后比较 token 前后，无下降则 request_final | 准确判断「压无可压」 | 需多一次估算 |

**选择 A**（run 内布尔标志：一次 run 压缩过一次即置位，后续超阈值直接 request_final）。

### 决策 7：摘要 usage 是否计入会话 totals

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 计入 | Summarizer 返回 usage，累加到 session | 成本完整（对齐 pi） | Summarizer 接口加返回 |
| B. 不计入 | 忽略摘要成本 | 简单 | 成本漏记 |

**选择 A**（计入，Summarizer 返回 usage 累加到 session，对齐 pi）。

### 决策 8：工具结果是否截断后摘要

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 截断 2000 字符（对齐 pi） | 摘要前截断大工具结果 | 防摘要请求本身撑爆 | 截断丢细节 |
| B. 全文摘要 | 不截断 | 信息完整 | 大文件/大输出撑爆摘要 |

**选择 A**（截断 2000 字符，对齐 pi）。

### 决策 9：是否迭代摘要

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 带上次 summary（对齐 pi） | 多次压缩传上次摘要作 context | 摘要连续不丢信息 | 需维护 summary 状态 |
| B. 每次独立摘要 | 各批独立 | 简单 | 跨批次信息可能丢 |

**选择 A**（带上次 summary，对齐 pi）。

### 决策 10：token 估算策略

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 字符/4（英文） | 英文经验值 | 简单 | 中文偏小（1 字符≈1~2 token） |
| B. 中文系数 | 字符/1.5 或直接字符数 | 中文更准 | 需双语处理 |
| C. 接 tokenizer（后置） | 模型精确计数 | 精确 | 需模型依赖 |

**选择 B（P2 中文系数）+ C（后置接 tokenizer）**。

### 决策 11：压缩失败降级为截断式摘要

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 失败保持原样 | catch 异常，不压缩继续 | 简单 | 超长消息继续送模型，撑爆上下文 |
| B. 失败中止 run | 压缩失败报错退出 | 不撑爆 | 一次摘要失败就中止，脆弱 |
| C. 降级截断式 | LLM 摘要失败 → TruncatingSummarizer（不调 LLM） | 压缩总能完成，不撑爆 | 降级摘要质量低 |

**选择 C**。TruncatingSummarizer 只拼接文本不调 LLM，理论上不会失败；降级后压缩闭环不破，只有「降级也失败」（几乎不可能）才落到 request_final。

### 决策 12：事实证据统一组装与预算（待确认）

**背景**：base system、ProceduralSnapshot、evidence refs 和活跃历史共同占用上下文；loop 逐处拼接容易重复注入、挤掉规则或覆盖 hook 修改。

| 方案 | 优点 | 代价 |
| --- | --- | --- |
| loop 分别拼接资源 | 接入直接 | 预算和去重分散，难追查最终输入 |
| ContextManager 统一组装 | 来源、预算和最终校验集中 | 需要扩展现有组装输入 |
| 独立 InjectionPolicy/审计框架 | 策略扩展方便 | 增加模块和维护成本 |

**倾向（待确认）**：沿用 ContextManager，loop 只获取资源，不增加文本补丁。context 根据来源节点去除 history 已可见证据，按独立 evidence budget 保留完整条目或带来源的截断摘录；行为预算独立，强制规则不能被事实挤掉。关闭压缩不等于关闭证据预算。

压缩只改变活跃视图，不改变 SessionStore 原始节点或派生覆盖状态。hook 修改必须进入最终组装结果，最终发送前重新校验预算；tokenizer 选择与实际注入审计需确认，不承诺字符估算等于真实 tokens。不预建 TaskState/InjectionPolicy 或注入审计表。

## 参考分析（开源框架）

| 框架 | 压缩机制 | 借鉴点 |
| --- | --- | --- |
| **pi**（开源） | compaction：阈值 + cut point + `firstKeptEntryId` + CompactionEntry 树节点 | 阈值/cut point/保留 omitted/迭代摘要/工具截断 |
| **LangChain** | `trim_messages` / `ConversationSummaryMemory` | 裁剪 + 摘要 |
| **OpenAI Agents SDK** | 会话截断 | 窗口裁剪 |

本设计对齐 pi 的 compaction 机制，加 `request_final` 三级兜底。

## 相关

- [[message]]（新增 SummaryContent / SummaryMessage）
- [[session]]（summary 节点进树 + omitted 保留，决策 4 B 方案）
- [[loop]]（压缩接入点 + session_before_compact 事件）
- [[session]]（L1 工作记忆，窗口裁剪配合）
- [[记忆总览]]（边界：跨会话知识）
- [[usage]]（摘要 usage 计入 totals）
- [[settings]]（窗口/阈值配置）
- [[运行总览]]
