---
tags: [memory, design, rag]
所属模块: src/sec/cognition/consolidation.py
---

# 记忆整合设计（Consolidation）

> 对应源码：`src/sec/cognition/consolidation.py`（P3-3 实现）

## 职责（先看这个）

**MemoryConsolidator = 写入闭环**：从对话提取候选记忆，经「写入门控 → 冲突解决 → 写入」三级处理写入 [[semantic]]。

```
对话 → 提取候选 → gate.evaluate（新颖性）→ conflict（supersedes）→ 写入
```

对齐 CoALA 的 `learning`（写入记忆）内部动作。

```python
consolidator = MemoryConsolidator(provider, semantic, gate, conflict)
result = await consolidator.consolidate(messages)   # → 提取 + 门控 + 冲突 + 写入
```

## 核心抽象（P3-3 实现）

```python
@dataclass(frozen=True)
class ConsolidationEntry:
    content: str          # 候选内容
    action: str           # write / skip / upgrade / supersede
    memory_id: str | None = None    # 写入的新记忆 id
    related_id: str | None = None   # 相关旧记忆 id（upgrade/supersede 时）
    reason: str = ""

@dataclass(frozen=True)
class ConsolidationResult:
    extracted: int      # 提取的候选数
    written: int        # 实际写入数
    skipped: int        # 跳过（重复）数
    superseded: int     # 取代旧记忆数
    entries: tuple[ConsolidationEntry, ...] = ()  # 逐条明细（可审计每条处理结果）

class MemoryConsolidator:
    def __init__(
        self,
        provider: ModelProvider,
        semantic: SemanticStore,
        gate: MemoryGate,          # 写方向（新颖性评估）
        conflict: ConflictResolver,  # 冲突解决（supersedes）
    ): ...

    async def consolidate(self, messages) -> ConsolidationResult:
        # 1. 提取候选：LLM 从对话提取（content + type + source + subject）
        #    - source=user（用户显式表达）/ source=assistant（agent 推断）
        #    - event_id 绑定来源消息（证据绑定）
        # 2. 写入门控：gate.evaluate(candidate, existing) → write/skip/update/conflict
        # 3. 冲突解决：update/conflict 时 conflict.resolve → supersedes 旧记忆
        # 4. 写入：semantic.add（幂等去重）
```

## 关键决策

### 决策 1：LLM 提取候选，不全自动归档

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 全量归档 | 整段对话存 episodic | 零丢失 | 无结构化，检索弱 |
| B. LLM 提取候选 | 从对话提取「稳定事实/偏好」候选 | 结构化、可复用 | 多一次 LLM 调用 |

**选择 B**。只提「可复用的稳定信息」，一次性检索命中、未验证猜测、模型内部推理不作为候选。

> **原子性要求**：一条候选只含一个事实/偏好，不合并多主题。提取 prompt 应明确「每条 content 是自包含的单主题陈述」——对齐「分段向量化原则」（见 [[记忆总览]]）：单条含多主题会一个向量混多个意思，检索不准。

### 决策 2：source 区分（显式表达 vs 推断）

- 从 user 消息提取 → `source="user"`（显式表达，高可信）
- 从 assistant 消息提取 → `source="assistant"`（推断，低可信）
- `event_id` 绑定来源消息（证据绑定，后置 EvidenceRef）

### 决策 3：写入门控（gate.evaluate）在提取后、写入前

提取的候选不是「都写」，经 gate 写方向判断新颖性（见 [[gate]] 决策 3）：

```
candidate vs existing：
  - 重复 → skip（不写）
  - 变化 → update（supersede 旧）
  - 矛盾 → conflict（冲突处理）
  - 全新 → write（写入）
```

### 整理调用与事务接口

触发策略统一见 [[记忆总览#决策 6：自动维护在哪调用（已确认 A+C）]]。不默认每 turn 抽取，也不在压缩时提取：宿主显式 maintain 或开启 turn_end 阈值监听器后才维护。

consolidate(messages, *, scope="default") 为独立整理入口；prepare(messages, *, scope, event_id) 事务外提取候选和 embedding，commit(prepared, transaction) 在已有事务内查找相关事实并执行门控/冲突写入。两条路径共享候选处理逻辑；维护的 event_id 绑定完整 turn 结束节点。事务内检索使用已准备向量，不调用 embedding 模型。

提取器仅接受正常完成响应，非法 JSON、entries 形状、类型/source 或空正文明确报错，不再降级成 []；合法 entries=[] 与被过滤的无记忆标记表示无候选。维护遇错停止，由 Memory 包装失败阶段和原异常供宿主处理。

**当前实现核对**：remember 是显式调用，loop 不自动按 turn 整理；提取输入没有 SessionEntry ID，event_id 未绑定。提取异常/非法结果可能变成空候选，expire/add 分别提交。以上原有流程图中的自动触发、证据绑定和完整新颖性判断应理解为设计目标，不是全部已兑现的能力。

### 决策 5：来源与学习策略（待确认）

**背景**：摘要可压缩但有损；用户明示、工具观察与 assistant 推断可靠性不同。

| 方案 | 优点 | 缺点 |
| --- | --- | --- |
| 原 AnyMessage/摘要输入 | 兼容现有接口 | 无来源 ID 或有损 |
| 原始 SessionEntry + 输入内 ID 校验 | 证据可回查、路径明确 | 需扩展输入/候选 |
| 所有候选人工确认 | 控制最好 | 交互成本高 |

**倾向**：从树读取带 ID 原文，自动学习默认用户明示长期信息，其他来源保留验证/确认途径；来源策略由你确认。用户陈述不自动等于权威世界事实。[[记忆总览#决策 4：整理按什么单位触发]] 已确认完整用户 turn，批次阈值 N 仍待确认，不预设 N=5。

### 决策 6：事实与覆盖提交（待确认）

**背景**：先标已处理再写事实可能漏学；先写事实再标已处理可能重学。

| 方案 | 优点 | 缺点 |
| --- | --- | --- |
| 同 Database 事务写事实与来源覆盖 | 成功/失败边界清楚 | 存储需支持共享事务 |
| 事实幂等后独立标覆盖 | 可跨存储 | 部分成功与重放复杂 |

**配合契约**：结果与成功进度同事务提交，模型/embedding 在事务外准备、提交时复核旧事实。状态落点按 [[记忆总览#决策 5：怎样记录已经整理的来源（已确认）]]，不需要通用提交框架；事务接线尚未实现。

合法 entries=[] 是成功；模型/JSON/来源错误不能冒充无事实。批次部分候选非法时全部回滚或逐来源覆盖，各有简洁性/可用性取舍，需你确认。长输入分批保留相邻上下文，仅覆盖实际处理范围，不能截断后标整段成功。

**验证边界**：来源校验、空/非法结果、互补事实并存、明确更正、不确定不覆盖、回滚和崩溃重放；不承诺模型恰好调用一次。

## 可观测性（后置 P4）

当前：同步返回 `ConsolidationResult.entries`（逐条明细，调用方可审计每条处理结果）。

后置（P4 观测层）：写入事件（对齐 [[hooks]] 的检索事件），与事件持久化一起落地：

| 事件 | 触发 | 记录 |
| --- | --- | --- |
| `memory.candidate_extracted` | 提取候选后 | 候选数 |
| `memory.write_succeeded` | 写入成功 | 写入的 id |
| `memory.superseded` | 取代旧记忆 | 新旧 id |
| `memory.deleted` | 删除 | 删除的 id |

> 写入事件「现在不做」：记忆已落盘 + 返回值明细已可追溯，事件是锦上添花；且事件不持久化（见 [[记忆总览]] 风险 1），单独加是半成品。

## 相关

- [[semantic]]（写入目标，决策 5 写入闭环）
- [[gate]]（写方向：新颖性评估）
- [[conflict]]（update/conflict 时 supersede）
- [[episodic]]（原始对话的归属，consolidation 不替代）
- [[记忆总览]]（P3-3 定位）
