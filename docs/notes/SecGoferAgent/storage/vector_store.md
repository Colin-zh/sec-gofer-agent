---
tags: [storage, design, rag]
所属模块: src/sec/storage/vector_store/
---

# 向量存储设计

> 对应源码：`src/sec/storage/vector_store/`（目录，P3 实现）
> 协议 + 多实现：sqlite（暴力，P3）+ pgvector（HNSW，后置）。

## 职责（先看这个）

**VectorStore = 底层向量检索**：文本向量化 + 相似度 + top_k 召回。记忆（[[记忆总览]]）和知识库**共用**，是两者的底层存储能力。

```python
store = SqliteVectorStore(embedder, db, row_cls=SemanticRow)
await store.add("客户偏好简短回复", type="preference", scope="user")
hits = await store.search("客户喜欢什么？", top_k=3)
```

## 核心抽象（重点代码 + 说明）

### 1. 协议（多实现的上层依赖）

```python
class VectorStore(Protocol):
    async def add(self, content, *, type, scope="default", metadata=None) -> str: ...
    async def search(self, query, top_k=5, *, type=None, scope=None) -> list[VectorHit]: ...
    async def delete(self, id) -> None: ...
```

### 2. 实现（后端可插拔）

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

**选择 B**。上层（semantic/episodic）依赖 `VectorStore` 协议，换后端（sqlite→pgvector）零改动。

### 决策 2：SQLite 暴力 + numpy（P3），pgvector HNSW（后置）

| 后端 | 检索 | 适用 | 阶段 |
| --- | --- | --- | --- |
| SqliteVectorStore | 暴力余弦 + numpy 矩阵乘法 | 几千~几万条（毫秒级） | P3 |
| PgvectorStore | HNSW 索引（O(log N) 近似） | 几十万条 | 后置 |

暴力用 numpy 矩阵乘法（一次性算所有余弦），非 Python 循环。

### 决策 3：过滤字段独立列（type/scope），差异字段放 metadata

type/scope 独立列（SQL WHERE 过滤）；origin/confidence/时间等差异字段放 metadata JSON（检索命中后 Python 读）。

### 决策 4：归一化向量，点积即余弦

add 时归一化，search 时点积即余弦（省模长计算）。

## 检索能力演进（预留）

```
P3：SqliteVectorStore（暴力 + numpy）→ top_k 直接返回
  ↓ 数据量大
后置1：PgvectorStore（HNSW）
  ↓ 精度不够
后置2：Reranker（见 [[reranker]]，粗召回 + 精排）
  ↓ 需要关键词
后置3：混合检索（见 [[hybrid]]，向量 + 关键词）
```

## 参考分析

| 框架 | 向量存储 | 借鉴点 |
| --- | --- | --- |
| **LangChain** | VectorStore 抽象 | 协议 |
| **pgvector** | Postgres 的 HNSW/IVFFlat | 后置 ANN 索引 |
| **FAISS/Chroma** | HNSW | 后置参考 |

## 相关

- [[embedding]]（向量化）
- [[engine]] / [[models]]（存储）
- [[reranker]] / [[hybrid]] / [[keyword]]（检索能力演进）
- [[记忆总览]]（semantic/episodic 消费它）
- [[项目目录结构]]
