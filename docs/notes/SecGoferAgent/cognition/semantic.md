---
tags: [memory, design, rag]
所属模块: src/sec/cognition/semantic.py
---

# 语义记忆设计（Semantic）

> 对应源码：`src/sec/cognition/semantic.py`（P3 实现）

## 职责（先看这个）

**SemanticStore = 稳定事实的存储（Semantic 语义记忆，个人记忆部分）**：存「是什么」（客户偏好、事实），带来源区分与幂等去重。世界知识（文档/手册）由 [[knowledge]] 承担——同为 Semantic，**检索统一、录入分路径**（见 [[记忆总览]] 决策 2）。

> **type 与 layer（归属关系）**：本 store 的 layer 固定 = Semantic（由存储类决定，非字段）；type 是 Semantic 层的内容细分（preference / fact / decision ... 7 种，每条记忆选一个）。episode 是 type（内容类型）不是 layer（层级）。

```python
store = SemanticStore(create_vector_store(embedder, db, SemanticRow))
mid = await store.add(
    MemoryEntry(content="客户偏好简短回复", source="user", subject="客户A")
)
hits = await store.search("客户喜欢什么？", top_k=3, type="preference")  # 按 type 过滤
await store.expire(mid)   # supersede 时标记旧记忆失效
```

## 核心抽象（重点代码 + 说明）

```python
MemorySource = Literal["user", "assistant"]
Confidence = Literal["high", "medium", "low"]
SemanticType = Literal[
    "preference", "profile", "fact", "constraint", "goal",
    "decision", "relationship",
]  # semantic 层的 7 种 type；Procedural 行为资源分类见对应设计

@dataclass(frozen=True)
class MemoryEntry:  # 输入对象（add 时构造，id 由底层生成）
    content: str              # 内容
    type: SemanticType        # ★ 内容类型（semantic 子集，7 种）
    source: MemorySource = "user"  # ★ 来源（user=显式表达 / assistant=推断）
    event_id: str | None = None  # 来源事件 ID（证据绑定，后置 EvidenceRef）
    confidence: Confidence = "high"  # 置信度
    subject: str | None = None  # 关于谁（内容的归属，冲突检测用）
    scope: str = "default"    # 作用域（多租户）
    expires_at: float | None = None  # 过期时间（null=永久）
    supersedes: tuple[str, ...] = ()  # 取代的旧记忆 ID（冲突解决记录）

@dataclass(frozen=True)
class MemoryHit:  # 输出对象（search 返回，含 id + score）
    id: str
    entry: MemoryEntry
    score: float

class SemanticStore:
    async def add(self, entry: MemoryEntry) -> str: ...        # 写入（find_duplicate 判重 + keyword 同步）
    async def find_duplicate(self, content, type, scope) -> str | None: ...  # 写入判重（固定向量 >0.95，不进策略层）
    async def search_related(self, content, type, scope) -> tuple[MemoryHit, ...]: ...  # 维护冲突检测
    async def vector_search(self, query, top_k, filters) -> list[SearchHit]: ...  # 读（[[types]] 的 Source 协议）
    async def delete(self, memory_id: str) -> None: ...
```

> **读写分离**：`search` 已删除——读检索走 `vector_search`（Source 协议，由 [[api]]（retrieval）的 Retriever 编排）；写入判重/冲突检测走 `find_duplicate`/`search_related`（固定向量余弦，不走进检索策略层）。

> **输入/输出分离**：`MemoryEntry` 是「输入对象」（add 时构造，无 id，`updated_at` 由底层自动生成）；`MemoryHit` 是「输出对象」（search 返回，含 id + score）。
>
> **subject vs source（两个独立维度）**：
> - subject = 记忆「关于谁」（内容的归属，如「客户 A」）——冲突检测用（同 subject 才可能冲突）
> - source = 记忆「来源」（user=显式表达 / assistant=推断）——可信度用（显式比推断可靠）
> - 两者独立填写，不互相决定。
>
> **时间管理**：只用 `updated_at`（每次更新刷新，首次写入即创建时间）+ `expires_at`（过期，null=永久），不设单独的 created_at。

## 关键决策

### 决策 1：来源区分（source），显式表达与推断分开存

| source | 含义 | 可信度 | 检索 |
| --- | --- | --- | --- |
| `user` | 用户显式表达 = 事实 | 高 | 优先 |
| `assistant` | agent 推断 | 低（可能错） | 参考，可纠正 |

两者都存但区分；推断被用户纠正后，source 从 `assistant` 升级为 `user`。`event_id` 字段记录来源事件（证据绑定，后置 EvidenceRef 统一）。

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

维护路径使用显式用户 scope；prepare(entry) 在事务外生成向量，search_prepared(entry, embedding, transaction) 在事务内按 scope/type 返回 MemoryHit，subject/内容关系统一由 Consolidator._find_related 筛选，普通整理与维护不重复实现关系判断。add_prepared 与 expire(transaction=...) 参与同一事务，不自行提交；prepare/commit 路径不使用独立 add 的相似度去重作为来源覆盖依据，来源进度由完整 turn 标记保证。不同用户的内容即使向量相同也不能合并。

### 决策 4：类型标签（type）的三种价值

| 价值 | 说明 |
| --- | --- |
| 检索过滤 | `search(..., type="preference")` 定向检索某类 |
| 冲突检测 | 只有「同 type + 同 subject」才可能冲突 |
| 优先级 | constraint > preference（同 type 内的优先级） |

### 决策 5：写入闭环（gate 写方向 → conflict → 写入）

写入时经过两级判断（对齐 [[consolidation]] 的写入流程）：

```
候选 → gate.evaluate（新颖性四分类）→ conflict（supersedes）→ 写入
        write/skip/update/conflict        supersede 旧记忆
```

- gate 写方向：判断新颖性（write/skip/update/conflict，见 [[gate]] 决策 3）
- conflict：update/conflict 时 supersede 旧记忆（见 [[conflict]]）
- 冲突逻辑独立成模块，不埋进 SemanticStore

### 决策 6：有效性管理（过期 + 维护）

| 机制 | 触发 | 动作 |
| --- | --- | --- |
| 过期 | expires_at 到期 | 检索时过滤 / 定期清理 |
| 降级 | 长期未确认的推断 | confidence 降低（low → 淘汰） |
| 维护 | 定期任务 | 清理过期 + 淘汰低置信度 + 冲突标记 |

P3 先做过期过滤；降级/维护后置。

### 决策 7：来源校验与可靠写入（待确认）

**背景**：相似度高不证明两条陈述是同一命题；expire/add 独立提交可能在新增失败时丢失有效旧事实。

| 方案 | 优点 | 代价 |
| --- | --- | --- |
| 相似度直接去重、独立提交 | 接口简单 | 可能吞掉独立事实，部分失败难恢复 |
| 相似度找候选、语义关系确认、同事务提交 | 保留独立事实，写入失败可回滚 | 需要来源校验与共享事务能力 |
| 完整事实本体/版本框架 | 关系与时间表达精细 | 增加建模及使用成本 |

**倾向（待确认）**：保留 MemoryEntry/MemoryHit，相似度只发现候选，关系规则见 [[conflict]]；不确定不覆盖，不新增完整本体。拟补来源 session/entry 引用与待确认状态，来源角色由输入原消息核验；自动学习允许来源见 [[consolidation]] 决策 5，不视为已确认。

按已确认的同事务契约，embedding/判断在事务外准备，旧事实失效、新事实新增及来源覆盖一起提交；覆盖状态落点见 [[记忆总览#决策 5：怎样记录已经整理的来源（已确认）]]，复用已有 turn 结束节点，不新增专用表列。事务接线尚未实现。

倾向默认检索排除过期/待确认记录，按 scope 先过滤；来源删除后的失效/复核以及跨会话共享语义仍需确认。切换会话路径不直接解释为回滚长期认识。

**验证边界**：来源、独立事实并存、更正、回滚和过滤。原决策 2 的相似度直接去重是现有方案，本节为替代提案，确认前不修改实现；有效时间/as_of 与版本模型另行确认。

## 与 procedural 的边界（陈述性 vs 程序性）

| | semantic（Semantic 语义） | procedural（Procedural 程序性） |
| --- | --- | --- |
| 本质 | 陈述性：提供事实、认识 | 被采纳的行为指导：长期偏好指令、执行规则、技能 |
| 例子 | 「客户 A 是 VIP」「用户喜欢简短回复」 | 「今后默认简短回复」「执行发布时采用该流程」 |
| 获取方式 | 动态记忆 / 静态 Knowledge，按需检索 | 文件为权威来源；规则按范围加载，技能按需选择 |

**静态/动态是来源与更新方式，不是 Semantic/Procedural 的分类依据。** Semantic 包含动态记忆和静态 [[knowledge]]；Procedural 也可以来自人工配置或后续确认/验证的整理。

判断依据是使用角色，而非文档是否包含步骤：查询发布手册的规定时，手册是 Knowledge 资料；采用其中的方法执行任务时，该方法发挥 Procedural 作用。外部资料、模型推断或陈述性偏好不能自动提升为长期行为指令；详细边界见 [[procedural]]。

## 参考分析

| 框架 | 语义记忆 | 借鉴点 |
| --- | --- | --- |
| **sec-main** | MemoryEntry（origin/dedup/scope） | 来源区分、幂等、作用域（本 SDK 命名为 source） |

## 相关

- [[vector_store]]（底层，本 store 基于它）
- [[记忆总览]]（Semantic 定位 + 检索统一/录入分路径）
