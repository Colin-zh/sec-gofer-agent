---
tags: [retrieval, design, rag]
所属模块: src/sec/retrieval/keyword.py
---

# 关键词检索设计

> 对应源码：`src/sec/retrieval/keyword.py`（后置实现）

## 职责（先看这个）

**Keyword = 关键词检索**：BM25 词频匹配（精确关键词，如「VIP」必须出现），与向量检索（语义）互补。

```python
keyword = KeywordSearch(db)
hits = await keyword.search("VIP 客户", top_k=5)   # 关键词精确匹配
```

## 核心抽象（待实现，后置）

```python
class KeywordSearch(Protocol):
    async def search(self, query: str, top_k: int = 5) -> list[KeywordHit]: ...

class SqliteKeywordSearch(KeywordSearch):
    # SQLite FTS5（内置 BM25）

class PostgresKeywordSearch(KeywordSearch):
    # Postgres tsvector（生产）
```

## 关键决策（预留）

- **后端**：SQLite 用 FTS5，Postgres 用 tsvector（FTS5 是 SQLite 特有，换库要换实现）
- **与向量的关系**：关键词（精确）+ 向量（语义）互补，混合检索见 [[hybrid]]

## 相关

- [[hybrid]]（混合检索：关键词 + 向量）
- [[vector_store]]（向量检索）
- [[项目目录结构]]
