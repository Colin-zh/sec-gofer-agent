---
tags: [memory, design]
所属模块: src/sec/cognition/store.py
---

# Store 基类设计（VectorStoreBacked）

> 对应源码：`src/sec/cognition/store.py`

**这是过渡性的基类，不是通用 `MemoryStore`。** 它只收敛「存储引用 + 预计算向量 +
只读召回」这三件 [[cognition/memory/semantic]] / [[cognition/memory/episodic]] / [[cognition/knowledge/知识总览]]
都需要的事；写入与去重语义仍在各自的子包。新增功能不要再继承它。

## 职责（先看这个）

**VectorStoreBacked = 基于 VectorStore 的 store 基类**：收敛 [[semantic]] / [[episodic]] / [[cognition/knowledge/知识总览]] 共用的「存储引用 + 预计算向量 + 只读召回」。

```python
class VectorStoreBacked:
    kind: str = ""                       # 子类声明：semantic / episodic / knowledge
    def __init__(self, vector_store, keyword_index=None): self._store = vector_store
    async def prepare(self, content): ...          # 写方向：预计算向量
    async def vector_search(self, query, top_k, filters): ...  # 读方向：Source 协议
    async def keyword_search(self, query, top_k, filters): ... # BM25（委托 keyword_index，未注入返回空）
    async def time_search(self, top_k, filters): ...           # 时间（委托 VectorStore.recent，score=0）
    def as_source(self): return self     # 只读检索源句柄
```

## 核心抽象

```python
class VectorStoreBacked:
    kind: str = ""

    def __init__(self, vector_store: VectorStore, keyword_index: KeywordIndex | None = None) -> None:
        self._store = vector_store
        self._keyword_index = keyword_index  # BM25 底层（[[keyword_store]]），未注入时 keyword_search 返回空

    async def prepare(self, content: str) -> Vector:
        # 预计算向量（事务外），供 add_prepared 复用，避免重复 embed
        return await self._store.prepare(content)

    def session(self):
        # 底层数据库会话（供 add 包「向量+BM25」同一事务）
        return self._store.session()

    async def vector_search(self, query, top_k, filters) -> list[SearchHit]:
        # 只读向量召回（Source 协议）：过滤进 SQL WHERE，转 SearchHit（source_kind=kind）
        ...

    async def keyword_search(self, query, top_k, filters) -> list[SearchHit]:
        # BM25 召回：委托 self._keyword_index.search（未注入返回空，hybrid 缺省降级）
        ...

    async def time_search(self, top_k, filters) -> list[SearchHit]:
        # 时间召回：委托 self._store.recent（ORDER BY updated_at DESC，score=0 纯排名）
        ...

    def as_source(self) -> VectorStoreBacked:
        return self
```

## 职责边界

- **写方向**：`prepare` / 子类 `add` / `add_prepared` / `find_duplicate`（[[semantic]] 专用判重）。
- **读方向**：`vector_search` / `keyword_search` / `time_search` / `as_source` 实现 [[types]] 的 `Source` 协议，检索决策权在 `retrieval.Retriever`，不在本基类。
- `kind` 区分记忆层（semantic/episodic/knowledge），检索结果 `SearchHit.source_kind` 由它填充。

## 关键决策

### 决策：只收敛「存储引用 + prepare」，不抽象「字段映射」

| 收敛到基类 | 保留在子类 |
| --- | --- |
| `__init__`（`self._store` 引用） | `add` / `search` 的字段映射 |
| `prepare(content)`（预计算向量） | `_to_entry` / `_to_record`（metadata → 对象） |

**理由**：`add`/`search`/`add_prepared` 的「字段映射」是各 store 的差异——[[semantic]] 的 `source/subject/confidence` vs [[episodic]] 的 `session_id/entry_id/kind`，无法统一抽象。基类只收敛「完全相同的通用逻辑」（存储引用 + 预计算向量），避免「过度抽象」。

## 对应实现

> `src/sec/cognition/store.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 12 | `class VectorStoreBacked` | 基于 VectorStore 的 store 基类（semantic/episodic/knowledge 复用）。 |

## 相关

- [[semantic]]（继承方，L3 语义）
- [[episodic]]（继承方，L2 情景）
- [[vector_store]]（底层，prepare 的实现）
- [[记忆总览]]（组件导航）
