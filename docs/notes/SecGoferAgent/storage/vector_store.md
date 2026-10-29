---
tags: [storage, design, rag]
所属模块: src/sec/storage/vector_store.py
---

# 向量存储设计

> 对应源码：`src/sec/storage/vector_store.py`（P3 实现）
> 单文件：协议 + SQLite 实现（P3）+ pgvector 实现（后置），与 [[session_store]] 层级对齐。

## 职责（先看这个）

**VectorStore = 底层向量检索**：文本向量化 + 相似度 + top_k 召回。记忆（[[记忆总览]]）和知识库共用；多实现遵循同一协议，可插拔。

```python
store = create_vector_store(embedder, db, row_cls, backend="sqlite")
await store.add("客户偏好简短回复", type="preference", scope="user", origin="user")
hits = await store.search("客户喜欢什么？", top_k=3)
```

## 核心抽象（重点代码 + 说明）

### 1. 协议

```python
class VectorStore(Protocol):
    async def add(self, content, *, type, scope="default", origin=None, expires_at=None) -> str: ...
    async def search(self, query, top_k=5, *, type=None, scope=None, origin=None) -> list[VectorHit]: ...
    async def search_by_embedding(self, embedding, top_k=5) -> list[VectorHit]: ...
        # 幂等判断用：写入时向量化后，检索 top1 判相似度（见 [[semantic]] 决策 2）
    async def delete(self, id) -> None: ...
```

### 2. 实现（多实现，可插拔）

```python
class SqliteVectorStore(VectorStore):
    # P3：SQLite + 暴力余弦 + numpy 矩阵乘法（数据量小够用）

class PgvectorStore(VectorStore):
    # 后置：Postgres + pgvector（HNSW 索引，大规模高效）
```

### 3. 工厂

```python
def create_vector_store(embedder, db, row_cls, backend="sqlite") -> VectorStore:
    # backend="sqlite" → SqliteVectorStore；backend="pgvector" → PgvectorStore
```

## 关键决策

### 决策 1：协议 + 多实现（后端可插拔），而非绑死一种

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 绑死 SQLite | 只实现暴力检索 | 简单 | 数据量大时卡死 |
| B. 协议 + 多实现 | VectorStore 协议 + sqlite/pgvector 实现 | 后端可换，上层无感 | 多一层抽象 |

**选择 B**。上层（[[semantic]]/[[episodic]]）依赖 `VectorStore` 协议，换后端（sqlite→pgvector）零改动。多实现放单文件（对齐 [[session_store]] 的 Database/InMemory 多实现单文件）。

### 决策 2：SQLite 暴力 + numpy（P3），pgvector HNSW（后置）

| 后端 | 检索 | 适用 | 阶段 |
| --- | --- | --- | --- |
| SqliteVectorStore | 暴力余弦 + numpy 矩阵乘法 | 几千~几万条（毫秒级） | P3 |
| PgvectorStore | HNSW 索引（O(log N) 近似） | 几十万条 | 后置 |

暴力用 numpy 矩阵乘法（一次性算所有余弦），非 Python 循环；数据量到几十万条时切 pgvector，接口不变。

### 决策 3：过滤字段独立列，差异字段独立列（不用 JSON）

见 [[models]] 决策 0：全部独立列，type/scope/origin/expires_at 是过滤字段，其余差异字段各表独立列。

### 决策 4：归一化向量，点积即余弦

add 时归一化，search 时点积即余弦（省模长计算）。

## 相关

- [[embedding]]（向量化）
- [[models]]（三张向量表）
- [[检索总览]]（reranker/keyword/hybrid 消费本层）
- [[记忆总览]]（semantic/episodic 消费它）
- [[存储总览]]（本组件所属）
- [[存储总览]]
