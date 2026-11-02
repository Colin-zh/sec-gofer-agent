---
tags: [memory, design]
所属模块: src/sec/cognition/store.py
---

# Store 基类设计（VectorStoreBacked）

> 对应源码：`src/sec/cognition/store.py`

## 职责（先看这个）

**VectorStoreBacked = 基于 VectorStore 的 store 基类**：收敛 [[semantic]] / [[episodic]] 共用的「存储引用 + 预计算向量」，消除重复。

```python
class VectorStoreBacked:
    def __init__(self, vector_store): self._store = vector_store
    async def prepare(self, content): return await self._store.prepare(content)
```

## 核心抽象

```python
class VectorStoreBacked:
    def __init__(self, vector_store: VectorStore) -> None:
        self._store = vector_store   # 底层 VectorStore 引用（子类 add/search 用）

    async def prepare(self, content: str) -> Vector:
        # 预计算向量（事务外），供 add_prepared/search_prepared 复用，避免重复 embed
        return await self._store.prepare(content)
```

## 关键决策

### 决策：只收敛「存储引用 + prepare」，不抽象「字段映射」

| 收敛到基类 | 保留在子类 |
| --- | --- |
| `__init__`（`self._store` 引用） | `add` / `search` 的字段映射 |
| `prepare(content)`（预计算向量） | `_to_entry` / `_to_record`（metadata → 对象） |

**理由**：`add`/`search`/`add_prepared` 的「字段映射」是各 store 的差异——[[semantic]] 的 `source/subject/confidence` vs [[episodic]] 的 `session_id/entry_id/kind`，无法统一抽象。基类只收敛「完全相同的通用逻辑」（存储引用 + 预计算向量），避免「过度抽象」。

## 相关

- [[semantic]]（继承方，L3 语义）
- [[episodic]]（继承方，L2 情景）
- [[vector_store]]（底层，prepare 的实现）
- [[记忆总览]]（组件导航）
