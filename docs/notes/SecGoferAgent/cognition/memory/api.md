---
tags: [cognition, memory, design, api]
所属模块: src/sec/cognition/memory/api.py
status: implemented
---

# 记忆门面（api）

> 对应源码：`src/sec/cognition/memory/api.py`（338 行）
> 依赖：[[cognition/memory/semantic]]、[[cognition/memory/episodic]]、[[cognition/memory/gate]]、[[cognition/memory/consolidation]]

## 职责

`Memory` 是**事实记忆的唯一入口**（semantic + episodic）：检索、整理、维护。

**它不认识 `Knowledge` / `Procedural`**——那两个是同级组件，由 [[cognition/api]] 的
`Cognition` 门面组合。跨源融合检索也在门面层，不在这里。

```python
memory = Memory(embedder, db, provider)      # 只有事实记忆

# 读（单源：semantic + episodic）
bundle = await memory.retrieve("客户偏好", scopes=("alice",), corpora=("handbook",))
# 写（从对话提取）
result = await memory.remember(messages, scope="alice")
# 维护（处理未整理的完整 turn，原子提交）
result = await memory.maintain(session, store, scope="alice")
```

**一个对象服务多用户**：用户 scope 随操作传入，不在共享对象中保存可变状态。

**要知识库 / 技能**：用门面包一层，不要在 `Memory` 上加参数。

```python
cognition = Cognition(memory=memory, knowledge=kb, procedural=store)
bundle = await cognition.retrieve(...)       # 三源融合
```

## 四个公开方法

| 方法 | 方向 | 说明 |
| --- | --- | --- |
| `retrieve(query, *, scopes, corpora=, use_gate=, context=)` | 读 | gate 门控 → 检索 → 加权 → 证据 |
| `remember(messages, *, scope=)` | 写 | 提取 → 门控 → 冲突 → 写入（一次事务） |
| `clear(*, scopes=)` | 删 | 按 scope 清事实记忆（含 BM25 独立表） |
| `maintain(session, store, *, scope=)` | 写 | 处理未整理的 turn，逐 turn 原子提交 |
| `validate_maintenance(store, scope)` | — | 前置校验（DB 一致 / scope 非空） |

**供门面组合用的只读属性**：`sources`（`Retriever` 可消费的两个 store）、
`keyword_index`（BM25 实例）、`gate`（门控）、`provider`、`database`。

## `retrieve` —— 检索的完整链路

```python
async def retrieve(self, query, top_k=5, *, scopes, corpora=None) -> EvidenceBundle:
    # ① 参数校验（scopes 必填、corpora 非空）
    decision = await self._gate.decide(query)              # ② 门控
    if not decision.retrieve:
        return EvidenceBundle(status="empty")
    # ③ 候选翻倍（给来源加权留重排空间）
    hits = await self._retriever.retrieve(
        decision.query, top_k=top_k * 2,
        filters=SearchFilters(scopes=scopes, corpora=corpora),
    )
    # ④ 按来源加权重排（knowledge ×1.5）
    hits = _rerank_by_source(hits, self._source_weights)[:top_k]
    return _to_bundle(hits)
```

### 为什么候选要翻倍

```
top_k=5 → 检索 10 条 → 加权重排 → 取前 5
```

如果只检索 5 条就重排，**权重无法改变结果集**（只能换顺序）。
翻倍后，低分的 knowledge 命中可以被权重提升进前 5。

### 为什么 knowledge 默认 ×1.5

| 来源 | 权重 | 理由 |
| --- | --- | --- |
| `knowledge` | 1.5 | 制度优先于个人偏好 |
| `semantic` / `episodic` | 1.0 | 基准 |

**可覆盖**：`Memory(..., source_weights={"knowledge": 2.0})`。

### `_to_bundle` —— 按来源分组

```python
def _to_bundle(hits) -> EvidenceBundle:
    return EvidenceBundle(
        status="ok",
        knowledge=tuple(ref for h in hits if h.source_kind == "knowledge"),
        semantic_memories=tuple(...),
        episodic_records=tuple(...),
        refs=tuple(all_refs),       # 全部，按分数
    )
```

**为什么要分组**：渲染时按来源分段（`[知识库]` / `[相关记忆]` / `[历史片段]`），
**不把用户偏好伪装成权威知识**。

## `remember` —— 一次事务写入

```python
async def remember(self, messages, *, scope: str) -> ConsolidationResult:
    if not scope.strip():
        raise ValueError("memory scope must be nonempty")
    return await self._consolidator.consolidate(messages, scope=scope)
```

**`scope` 无默认值**——多租户下 `"default"` 会让所有用户写进同一 scope。

## `maintain` —— 逐 turn 原子提交

```python
async def maintain(self, session, store, *, scope) -> MaintenanceResult:
    self.validate_maintenance(store, scope)
    turns = session.unconsolidated_turns(scope)      # 取未整理的完整 turn
    await self._validate_persisted(session, store, turns)   # 校验一致
    for turn in turns:
        records, prepared = await self._prepare_turn(...)   # 事务外
        completed.append(await self._commit_turn(...))      # 事务内
    return MaintenanceResult(session.id, scope, tuple(completed))
```

**每个 turn 一个事务**：turn 内的「索引 + 整理 + 进度标记」原子提交。
失败时已完成的部分保留（见 [[cognition/memory/maintenance]]）。

### `_validate_persisted` —— 防止内存与库不一致

```python
snapshot = await store.load(session.id)
if snapshot.version != session.version or snapshot.active_leaf_id != session.active_leaf_id:
    raise ValueError("sources are not the persisted current Session")
```

**为什么**：维护必须基于**已落盘**的状态。如果内存里的 session 比库新
（有几条消息没写成功），建索引会和实际历史不一致。

## 关键决策

### 决策 1：`scopes` 必填，`corpora` 可选但空元组报错

| 参数 | 默认 | 空值 |
| --- | --- | --- |
| `scopes` | **必填** | `()` → `ValueError` |
| `corpora` | `None` | `()` → `ValueError` |

**`None` vs `()` 的区别**：

| 值 | 语义 |
| --- | --- |
| `None` | 不按该维度过滤（内部用 / 单租户） |
| `("a",)` | 按指定值过滤 |
| `()` | **编程错误**（既不是「不过滤」也不是「过滤某些」） |

**为什么 `()` 必须报错**：它会被融合层 `gather(return_exceptions=True)` 吞掉，
表现为「检索没结果」，极难排查（实测过）。

### 决策 2：读方向有门控，写方向也有门控

```
读：MemoryGate.decide(query) → retrieve: bool
写：MemoryGate.evaluate(candidate, related) → write / skip / update / conflict
```

**读方向省检索成本**（不是每句都要查记忆）；
**写方向防污染**（问候/闲聊不该进长期记忆）。

### 决策 3：`Memory` 不持有 knowledge / procedural（已迁移）

**历史**：`Memory.__init__` 曾有 `knowledge=` 和 `procedural=` 两个参数，把三种组件拧在一起。
症状是依赖方向反了：

```python
# 曾经的 cognition/memory/api.py
from sec.cognition.procedural import ProceduralStore    # 同级组件反向依赖
knowledge: Any | None = None                            # 不敢再引入第二个环，类型退化成 Any
```

**现在**：两个参数删除，组合职责上移到 [[cognition/api]]。

| 组合 | 构造 |
| --- | --- |
| 只有事实记忆 | `Memory(embedder, db, provider)` |
| + 知识库 | `Cognition(memory=..., knowledge=kb)` |
| + 规则/技能 | `Cognition(memory=..., procedural=store)` |
| 纯技能（无 db） | `Cognition(procedural=Procedural(skills=...))` |

**为什么这是对的**：`Memory` 只依赖 `semantic` / `episodic` 两个 store 和 `db`，
不依赖文件系统、不依赖知识库授权模型。组合是门面的事。

### 决策 4：`maintain` 要求 `store.database is self._db`

```python
if store.database is not self._db:
    raise ValueError("memory maintenance requires the same Database as SessionStore")
```

**为什么**：维护要在**同一事务**里写「语义记忆 + 情景索引 + turn 进度标记」。
不同 Database 无法共享事务。

## 参考分析

| 框架 | 记忆门面 | 借鉴点 | 差异 |
| --- | --- | --- | --- |
| **Mem0** | `add` / `search` / `get_all` | 提取-去重-写入闭环 | 它无「门控」（总是检索） |
| **Letta (MemGPT)** | 分页记忆 + 自我编辑 | 模型主动管理 | 我们从对话被动提取 |
| **Zep** | 自动抽取 + 时序 | 时间维度 | 我们用 supersede |
| **LangChain** | `ConversationSummaryMemory` | 摘要式 | 它是「压缩对话」不是「提取事实」 |

**我们的独有组合**：
1. 读方向 gate（省成本）——对齐「不是每句都要查记忆」
2. 候选翻倍 + 来源加权——让「制度优先于偏好」可调
3. 按来源分组渲染——不混淆权威等级

## 未实现

| 能力 | 状态 |
| --- | --- |
| `MemoryBinding` / `MemoryResult`（目标名） | ❌ 当前是 `Memory(scopes=)` / `EvidenceBundle` |
| 独立 `Memory` 门面（不依赖 embedding） | ❌ 当前必须传 embedder |
| 记忆的「遗忘」策略 | ❌ 只有 supersede，无时间衰减 |
| 跨用户的「公共记忆」 | ❌ 只有 knowledge 有 `public` |

## 对应实现

> `src/sec/cognition/memory/api.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 42 | `class Memory` | 记忆统一门面：事实记忆（检索/整理/维护）+ 程序记忆（可选）。 |

## 相关

- [[cognition/memory/semantic]] / [[cognition/memory/episodic]]（两个存储）
- [[cognition/memory/gate]] / [[cognition/memory/conflict]] / [[cognition/memory/consolidation]]（写闭环）
- [[cognition/memory/maintenance]]（维护契约）
- [[cognition/knowledge/api]]（知识是检索源之一）
- [[retrieval/api]]（`Retriever` 策略）
