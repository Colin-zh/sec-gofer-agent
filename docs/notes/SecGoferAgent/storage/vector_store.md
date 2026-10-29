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
@dataclass(frozen=True)
class VectorHit:  # 检索命中（含差异字段 metadata，供上层还原完整对象）
    id: str
    content: str
    score: float               # 余弦相似度
    metadata: dict = field(default_factory=dict)  # 差异字段（origin/subject/...）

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
    # P3：SQLite + 暴力余弦（Python 内建点积，数据量小够用）

class NativeVectorStore(VectorStore):
    # 已实现：Postgres(pgvector) / openGauss(DataVec) 原生 vector，SQL `<=>` 余弦距离
```

> **pgvector vs DataVec**：pgvector 不能直接用于 openGauss（需社区移植，未充分测试）；openGauss 用原生 DataVec（6.0.3+），语法类似 pgvector（`vector` 类型 + `vector_cosine_ops`）。
>
> **HNSW 索引是部署步骤**：检索用 SQL `<=>`（余弦距离），但 HNSW 索引需部署时 DDL（`CREATE INDEX ... USING hnsw (embedding vector_cosine_ops)`），不在代码里自动建（对齐「索引属于部署/迁移」的惯例）。

### 3. 工厂

```python
def create_vector_store(embedder, db, row_cls, backend="sqlite") -> VectorStore:
    # backend="sqlite" → SqliteVectorStore；backend="postgres"/"opengauss" → NativeVectorStore
```

## 关键决策

### 决策 1：协议 + 多实现（后端可插拔），而非绑死一种

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 绑死 SQLite | 只实现暴力检索 | 简单 | 数据量大时卡死 |
| B. 协议 + 多实现 | VectorStore 协议 + sqlite/pgvector 实现 | 后端可换，上层无感 | 多一层抽象 |

**选择 B**。上层（[[semantic]]/[[episodic]]）依赖 `VectorStore` 协议，换后端（sqlite→pgvector）零改动。多实现放单文件（对齐 [[session_store]] 的 Database/InMemory 多实现单文件）。

### 决策 2：能力对齐——SQLite 和 Postgres/openGauss 都做向量检索

| 后端 | 存储 | 检索 | 阶段 |
| --- | --- | --- | --- |
| SqliteVectorStore | Text（JSON 向量） | 暴力余弦（Python 内建点积） | P3 |
| NativeVectorStore | 原生 vector 列 | SQL `<=>` 余弦距离（HNSW 索引加速） | 已实现（需 Postgres 环境测试） |

**不搞「SQLite 只用关键词」的降级**（对比 sec-main 的 SQLite FTS5）——两个后端都是向量检索，只是「存储格式 + 检索方式」不同（SQLite 暴力，Postgres 索引）。

### 决策 3：embedding 列 models 静态声明（with_variant），维度不固定

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 运行时 ALTER TABLE（sec-main） | 原生 DDL 添加 vector 列 | 不动 models | 表结构不在代码里，隐式 |
| B. models 静态声明 + with_variant | embedding 列 `Text().with_variant(Vector())` | 表结构显式、统一 | 需后端特定 Vector 类型 |

**选择 B**。embedding 列在 [[models]] 静态声明：

```python
embedding = mapped_column(
    Text().with_variant(pgvector_Vector(), "postgresql")
          .with_variant(datavec_Vector(), "opengauss"),
    nullable=False,
)
```

**无维度 vector**（不写死 1536）：`Vector()` 不带维度，维度由 embedding 模型决定。

### 决策 4：归一化向量，点积即余弦

add 时归一化，search 时点积即余弦（省模长计算）。

### 决策 5：过期过滤（检索时排除到期记忆）

`search` 和 `search_by_embedding` 都过滤 `expires_at` 为 null（永久）或未到期的记录；过期的记忆不返回、也不算重复（幂等判断时过期的可重新写入）。

### 决策 6：过滤字段独立列，差异字段独立列（不用 JSON）

见 [[models]] 决策 0：全部独立列，type/scope/origin/expires_at 是过滤字段，其余差异字段各表独立列。

## 相关

- [[embedding]]（向量化）
- [[models]]（三张向量表）
- [[检索总览]]（reranker/keyword/hybrid 消费本层）
- [[记忆总览]]（semantic/episodic 消费它）
- [[存储总览]]（本组件所属）
