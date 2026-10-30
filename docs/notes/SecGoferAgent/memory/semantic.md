---
tags: [memory, design, rag]
所属模块: src/sec/memory/semantic.py
---

# 语义记忆设计（Semantic）

> 对应源码：`src/sec/memory/semantic.py`（P3 实现）

## 职责（先看这个）

**SemanticStore = 稳定事实的存储（Semantic 语义记忆，个人记忆部分）**：存「是什么」（客户偏好、事实），带来源区分与幂等去重。世界知识（文档/手册）由 knowledge_base 承担——同为 Semantic，**检索统一、录入分路径**（见 [[记忆总览]] 决策 2）。

> type 与 layer 正交：layer=Semantic（本 store），type=内容标签（7 种子集）。

```python
store = SemanticStore(vector_store)
await store.add(MemoryEntry(content="客户偏好简短回复", origin="user", subject="客户A"))
hits = await store.search("客户喜欢什么？", top_k=3)
```

## 核心抽象（重点代码 + 说明）

```python
MemoryOrigin = Literal["user", "assistant"]
Confidence = Literal["high", "medium", "low"]
SemanticType = Literal[
    "preference", "profile", "fact", "constraint", "goal",
    "decision", "relationship",
]  # semantic 层的 7 种 type（episode→episodic，procedure/skill→procedural）

@dataclass(frozen=True)
class MemoryEntry:  # 输入对象（add 时构造，id 由底层生成）
    content: str              # 内容
    type: SemanticType        # ★ 内容类型（semantic 子集，7 种）
    origin: MemoryOrigin      # ★ 谁说的（来源：user=事实 / assistant=推断）
    confidence: Confidence = "high"  # 置信度
    subject: str | None = None  # 关于谁（内容的归属，冲突检测用）
    scope: str = "default"    # 作用域（多租户）
    expires_at: float | None = None  # 过期时间（null=永久）

@dataclass(frozen=True)
class MemoryHit:  # 输出对象（search 返回，含 id + score）
    id: str
    entry: MemoryEntry
    score: float

class SemanticStore:
    async def add(self, entry: MemoryEntry) -> str: ...        # 幂等（向量相似度）+ 冲突覆盖
    async def search(self, query, *, top_k, scope=None, type=None) -> tuple[MemoryEntry, ...]: ...
    async def delete(self, memory_id: str) -> bool: ...
```

> **输入/输出分离**：`MemoryEntry` 是「输入对象」（add 时构造，无 id，`updated_at` 由底层自动生成）；`MemoryHit` 是「输出对象」（search 返回，含 id + score）。
>
> **subject vs origin（两个正交维度）**：
> - subject = 记忆「关于谁」（内容的归属，如「客户 A」）——冲突检测用（同 subject 才可能冲突）
> - origin = 记忆「谁说的」（来源，user/assistant）——可信度用（user 比 assistant 可靠）
> - 一条记忆既有「关于谁」也有「谁说的」，两者正交。
>
> **时间管理**：只用 `updated_at`（每次更新刷新，首次写入即创建时间）+ `expires_at`（过期，null=永久），不设单独的 created_at。

## 关键决策

### 决策 1：来源区分（origin），事实与推断分开存

| origin | 含义 | 可信度 | 检索 |
| --- | --- | --- | --- |
| `user` | 用户明确陈述 = 事实 | 高 | 优先 |
| `assistant` | agent 推理 = 推断 | 低（可能错） | 参考，可纠正 |

两者都存但区分；推断被用户纠正后，origin 从 `assistant` 升级为 `user`。

### 决策 2：幂等去重（向量相似度，而非 hash 列）

| 方案 | 匹配 | 效果 | 代价 |
| --- | --- | --- | --- |
| A. dedup_key（hash 列） | content 逐字相同 | 只去逐字重复 | 多一列 |
| B. 向量相似度（检索 top1） | embedding 相似 | 去逐字 + 语义重复 | 写入时检索一次 |

**选择 B**。写入时本来就要向量化，检索 top1 判相似度是「顺便的」；`相似度 > 阈值（默认 0.95）` 视为重复，更新而非新增。

**幂等分层（三层）**：

| 层级 | 匹配方式 | 解决什么 | 实现 | 状态 |
| --- | --- | --- | --- | --- |
| 精确去重 | content 逐字相同 | 逐字重复 | dedup_key / WHERE | 被向量相似度覆盖（逐字→相似度 1.0） |
| 语义去重 | embedding 相似 | 语义重复（同义改写） | 向量相似度 > 阈值 | ✅ 采用（默认 0.95） |
| LLM 判断 | 语义判断 | 最准（模糊同义） | LLM 判定 | 后置（成本高） |

阈值可调：1.0=精确，0.9=宽松语义。一个 threshold 参数覆盖前两层。

### 决策 3：作用域隔离（scope）

多租户场景按 scope 隔离检索。

### 决策 4：类型标签（type）的三种价值

| 价值 | 说明 |
| --- | --- |
| 检索过滤 | `search(..., type="procedure")` 定向检索某类 |
| 冲突检测 | 只有「同 type + 同 subject」才可能冲突 |
| 优先级 | constraint > preference；user 明确 > agent 推断 |

### 决策 5：冲突交给独立的 ConflictResolver（见 [[conflict]]）

写入时调 `conflict.detect` 检测冲突（同 subject + 同 type 矛盾），有则按策略解决（新覆盖旧/置信度升级）。冲突逻辑独立成模块，不埋进 SemanticStore。

### 决策 6：有效性管理（过期 + 维护）

| 机制 | 触发 | 动作 |
| --- | --- | --- |
| 过期 | expires_at 到期 | 检索时过滤 / 定期清理 |
| 降级 | 长期未确认的推断 | confidence 降低（low → 淘汰） |
| 维护 | 定期任务 | 清理过期 + 淘汰低置信度 + 冲突标记 |

P3 先做过期过滤；降级/维护后置。

## 与 procedural 的边界（陈述性 vs 程序性）

| | semantic（Semantic 语义） | procedural（Procedural 程序性） |
| --- | --- | --- |
| 本质 | 陈述性（是什么，可判对/错） | 程序性（怎么做，可执行） |
| 例子 | 「客户 A 是 VIP」「喜欢简短」 | 「发布步骤：1.测试 2.部署」 |

判断标准：能问「这句话对吗？」→ 陈述性 → semantic；能问「怎么做？」→ 程序性 → procedural。

## 参考分析

| 框架 | 语义记忆 | 借鉴点 |
| --- | --- | --- |
| **sec-main** | MemoryEntry（origin/dedup/scope/source） | 来源区分、幂等、作用域 |

## 相关

- [[vector_store]]（底层，本 store 基于它）
- [[记忆总览]]（Semantic 定位 + 检索统一/录入分路径）
