---
tags: [cognition, memory, design, semantic]
所属模块: src/sec/cognition/memory/semantic.py
status: implemented
---

# 语义记忆（semantic）

> 对应源码：`src/sec/cognition/memory/semantic.py`（203 行）

## 职责

**事实 / 偏好 / 画像的长期存储**（CoALA 的 L3 Semantic）。

```python
store = SemanticStore(vector_store, keyword_index)
await store.add(entry)                              # 写
hits = await store.search("客户偏好", scopes=("alice",))   # 读
```

## 核心类型

```python
MemorySource = Literal["user", "assistant", "tool"]
Confidence = Literal["high", "medium", "low"]
SemanticType = Literal["preference", "profile", "fact", "decision", "relationship"]

@dataclass(frozen=True, slots=True)
class MemoryEntry:
    """一条记忆（写入单位）。"""
    content: str                    # 自包含的陈述句（不依赖上下文）
    type: SemanticType
    source: MemorySource
    scope: str = "default"          # 归属（用户）
    subject: str | None = None      # 关于谁（合并/冲突判断）
    confidence: Confidence = "medium"
    event_id: str | None = None     # 来源 turn 的结束节点（可追溯）

@dataclass(frozen=True, slots=True)
class MemoryHit:
    """检索命中。"""
    id: str
    entry: MemoryEntry
    score: float
```

## 字段设计

### `type` 的 5 种

| 类型 | 例子 | 谁写 |
| --- | --- | --- |
| `preference` | 「回答要简短」 | 从对话提取 |
| `profile` | 「是 VIP 客户」 | 从对话提取 |
| `fact` | 「公司在北京」 | 从对话提取 |
| `decision` | 「决定用 PostgreSQL」 | 从对话提取 |
| `relationship` | 「A 是 B 的上司」 | 从对话提取 |

**为什么分类**：检索时可以按类型过滤（`SearchFilters(type="preference")`），
且冲突检测按类型判断（见 [[cognition/memory/conflict]]）。

### `subject` —— 合并与冲突的键

```python
MemoryEntry(content="喜欢 Python", type="preference", subject="用户")
MemoryEntry(content="喜欢 Rust",  type="preference", subject="用户")
# → 同 subject + 同 type → 可判定为「改口」（supersede）
```

**`subject=None` 时退化为按 `content` 完全相同判断**——见 `_find_related`。

### `content` 必须「自包含」

> content 是自包含的陈述句（不依赖上下文），每条只含一个事实/偏好，不合并多主题（原子性）。

**为什么**：

| 不佳 | 问题 |
| --- | --- |
| 「他喜欢 Python」 | 「他」是谁？脱离上下文无意义 |
| 「喜欢 Python 且讨厌 Java」 | 两件事混一条 → 改一个就冲突 |

**原子性**：一条记忆一个事实，才能精确 supersede。

### `confidence` —— 置信度

| 值 | 来源 |
| --- | --- |
| `high` | 用户明确陈述 |
| `medium`（默认） | 模型推断 |
| `low` | 间接线索 |

**当前用途**：只记录。**预留**给「低置信度不参与检索」的策略。

### `event_id` —— 可追溯到 turn

```python
MemoryEntry(..., event_id="01a1ab...")   # 来源 turn 的结束节点 id
```

**用途**：从记忆能回溯到「哪次对话产生的」。删除/审计时用。

## 写方向：`add` + `add_prepared`

```python
# 普通写入（内部 embed）
await store.add(entry)

# 维护流程：事务外 prepare，事务内 add_prepared
embedding = await store.prepare(entry.content)      # 事务外（慢）
async with db.session() as tx:
    doc_id = await store.add_prepared(entry, embedding, tx)   # 事务内
```

**为什么要拆分**：embedding 是网络调用（几十 ms），不能放进 DB 事务——
会把事务持有时间从毫秒级拉到几十毫秒，阻塞并发。

## 读方向：两个入口

```python
class SemanticStore(VectorStoreBacked):
    # 写方向
    async def add(self, entry: MemoryEntry) -> str: ...
    async def add_prepared(self, entry, embedding, transaction) -> str: ...
    async def delete(self, memory_id: str) -> None: ...
    async def expire(self, memory_id: str) -> None: ...      # supersede 用

    # 查「相关事实」（冲突检测：同 subject + 同 type）
    async def search_related(self, content, type, scope) -> tuple[MemoryHit, ...]: ...

    # 事务内重评估（维护时用已算好的 embedding，不重复 embed）
    async def search_prepared(self, entry, embedding, transaction) -> tuple[MemoryHit, ...]: ...

    # 幂等（content 相同则视为重复）
    async def find_duplicate(self, content: str, scope: str) -> MemoryHit | None: ...

# 检索（vector_search / keyword_search / time_search）
# 由 VectorStoreBacked 基类提供 —— SemanticStore 只实现「写 + 语义查询」
```

**注意**：`SemanticStore` **没有** `search()` 方法。普通检索走基类的
`vector_search(query, top_k, filters)`（`Source` 协议），由 `Retriever` 调用。
`search_related` / `search_prepared` 是**语义特定**的查询（供冲突检测与维护）。

| 方法 | 用途 |
| --- | --- |
| `search` | 正常检索（走 `VectorStore.search`） |
| `search_related` | 冲突检测：同 subject + 同 type 的已有事实 |
| `search_prepared` | 维护时避免重复 embed（用已算好的向量） |

## 与 `Memory` 的关系

```
Memory.retrieve()
  → Retriever → SemanticStore.vector_search()   ← 本模块实现 Source 协议
Memory.remember(messages, scope=)
  → MemoryConsolidator.consolidate() → SemanticStore.add()
Memory.maintain(session, store, scope=)
  → prepare (embedding) → commit (add_prepared + 冲突检测)
```

**`SemanticStore` 不决定「要不要写」**——那是 `MemoryGate` + `ConflictResolver` 的事。

## 未实现（明确记录）

| 能力 | 状态 |
| --- | --- |
| `SemanticFact` 的 `append_revision`（版本链） | ❌ 当前是 supersede（旧记录标记失效） |
| 事实的「有效期」 | ❌ 只靠 supersede |
| 按 `confidence` 过滤检索 | ❌ 预留 |
| 实体关系图（graph） | ❌ `relationship` 只是文本描述 |

## 对应实现

> `src/sec/cognition/memory/semantic.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 30 | `class MemoryEntry` | 语义记忆（事实/推断）。 |
| 45 | `class MemoryHit` | 检索命中的记忆。 |
| 53 | `class SemanticStore` | 语义记忆存储（基于 [[vector_store]] 底层）。 |

## 相关

- [[cognition/memory/api]]（`Memory` 门面）
- [[cognition/memory/gate]]（要不要写）
- [[cognition/memory/conflict]]（冲突判定）
- [[cognition/memory/consolidation]]（从对话提取）
