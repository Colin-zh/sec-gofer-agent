---
tags: [storage, design, rag]
所属模块: src/sec/storage/vector_store.py
---

# 向量存储设计

> 对应源码：`src/sec/storage/vector_store.py`（P3 实现）
> 单文件：协议 + SQLite 实现 + 原生 vector 实现，与 [[session_store]] 层级对齐。

## 职责（先看这个）

**VectorStore = 底层向量检索**：文本向量化 + 相似度 + top_k 召回。记忆（[[记忆总览]]）和知识库共用；多实现遵循同一协议，可插拔。

```python
store = create_vector_store(embedder, db, row_cls, backend="sqlite")
await store.add("客户偏好简短回复", type="preference", scope="user", source="user")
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
    metadata: dict = field(default_factory=dict)  # 差异字段（source/subject/...）

class VectorStore(Protocol):
    async def prepare(self, content: str) -> Vector: ...
    async def add(
        self, content: str, *, type: str, scope: str = "default",
        expires_at: float | None = None, transaction: AsyncSession | None = None,
        **extra: Any,
    ) -> str: ...
    def session(self) -> Any: ...  # 底层数据库会话（供包「向量+BM25」同一事务）
    async def add_prepared(
        self, content: str, embedding: Vector, *, transaction: AsyncSession,
        type: str, scope: str = "default", expires_at: float | None = None,
        **extra: Any,
    ) -> str: ...
    async def search(
        self, query: str, top_k: int = 5, *, type: str | None = None,
        scopes: tuple[str, ...] | None = None, source: str | None = None,
        session_id: str | None = None, corpora: tuple[str, ...] | None = None,
        document_id: str | None = None, transaction: AsyncSession | None = None,
    ) -> list[VectorHit]: ...
    #   scopes=("alice",) → WHERE scope IN ('alice')；None=不过滤；()=ValueError
    async def search_by_embedding(
        self, embedding: Vector, top_k: int = 5, *,
        scopes: tuple[str, ...] | None = None,
        type: str | None = None, transaction: AsyncSession | None = None,
    ) -> list[VectorHit]: ...
        # 幂等判断用：写入时向量化后，检索 top1 判相似度（见 [[semantic]] 决策 2）
    async def recent(
        self, top_k: int = 5, *, type: str | None = None,
        scopes: tuple[str, ...] | None = None, source: str | None = None,
        session_id: str | None = None, corpora: tuple[str, ...] | None = None,
        document_id: str | None = None, transaction: AsyncSession | None = None,
    ) -> list[VectorHit]: ...
        # 时间召回：ORDER BY updated_at DESC，score=0（纯排名，供 [[branch]] 的 TimeBranch）
    async def delete(self, id, transaction: AsyncSession | None = None) -> None: ...
    async def update(
        self, vector_id: str, *, transaction: AsyncSession | None = None, **fields: Any,
    ) -> None: ...
```

`Vector = tuple[float, ...]`。`extra` 对应表的独立字段（例如 source、session_id、entry_id、kind），并非任意 JSON metadata。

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
    Text().with_variant(PgVector(), "postgresql"),
)
```

**无维度 vector**（不写死 1536）：`Vector()` 不带维度，维度由 embedding 模型决定。
openGauss 工厂分支复用原生 SQL，但没有独立 DataVec 类型声明；需兼容 PostgreSQL dialect/vector 驱动，未做真实后端验证。

### 决策 4：归一化向量，点积即余弦

SQLite `prepare` 归一化，`search` 时点积即余弦；native `prepare` 保留原向量，SQL 计算余弦距离。原 `add` 仍先向量化再独立提交。

### 决策 5：过期过滤（检索时排除到期记忆）

`search` 和 `search_by_embedding` 都过滤 `expires_at` 为 null（永久）或未到期的记录；过期的记忆不返回、也不算重复（幂等判断时过期的可重新写入）。

### 决策 6：embedding 版本记录（待补）

更换 embedding 模型/维度/预处理后，已有向量和查询向量不再兼容，应重嵌入重建索引。待补：记录 `embedding_model` / `embedding_version`，结合 content_hash 判断何时重嵌入（见 [[记忆总览]] 分段向量化原则）。

### 决策 6：过滤字段独立列，差异字段独立列（不用 JSON）

见 [[models]] 决策 0：全部独立列，type/scope/source/expires_at 是过滤字段，其余差异字段各表独立列。

### 决策 7：来源幂等、范围过滤与事务参与（已实现）

**背景**：全库 top-k 后过滤可能漏掉范围内命中；先查再写不能保证并发幂等；内部 commit 无法与事实替换、来源覆盖一起回滚。

| 方案 | 优点 | 代价 |
| --- | --- | --- |
| 上层过滤、各操作独立提交 | 底层接口少 | 漏召回、部分成功与重放复杂 |
| 排名前过滤、唯一约束、可参与外部事务 | 范围与失败边界明确 | 需扩展现有接口和后端实现 |
| 通用 VectorFilter/版本重建框架 | 可扩展策略 | 增加抽象与配置 |

在现有接口扩展，不增加过滤框架。Episodic 唯一键为 `(scope, session_id, entry_id, kind)`；`add_prepared` 在调用方事务内检查来源，已存在返回原 ID（包括过期记录），不覆盖原内容。SQLite/PostgreSQL 插入使用来源唯一键 `ON CONFLICT DO NOTHING` 并查询既有 ID，避免普通 `add` 竞争插入时因来源重复抛 IntegrityError。普通 `add` 委托 `add_prepared`，重复来源同样幂等。并发维护调用方仍必须先用同一事务的 SessionStore 版本校验串行化同一来源会话，保证事实和覆盖的整体一致性；数据库锁冲突/高隔离级别序列化失败仍需调用方处理。

`search` 的 type/scope/source/session_id/corpus/document_id/过期过滤均在排名/top-k 前执行；没有来源节点、额外时间范围或状态过滤 API。非 Episodic 表传 session_id 抛 ValueError，非 Knowledge 表传 corpus/document_id 抛 ValueError，不静默扩大查询范围。原生查询显式选择所有 metadata 列。

`recent` 是时间召回：复用 `_load_rows` 的过滤逻辑 + `ORDER BY updated_at DESC` + `limit top_k`，返回 `score=0`（纯排名，RRF 只看 rank）。

`add` / `delete` 支持 `transaction` 参数参与外部事务（供 Store 把「向量 + BM25」放同一事务，失败整体回滚）；`session()` 暴露底层会话。`prepare` 在事务外调用 embedding；`add_prepared` 不调用 embedding，不 commit。`update`、`search` 和 `search_by_embedding` 可参与同一 Database 的 AsyncSession，读取未提交变化；不传 transaction 时保留独立会话行为。其他数据库的 transaction 抛 ValueError。`search` 自身仍会向量化查询；持锁期间重评估相关事实应使用 `search_by_embedding(embedding, scope=scope, type=type, transaction=transaction)`，不调用 embedding 模型，scope/type/过期过滤先于 top-k。SQLite 和 native 实现支持同一接口。`delete` 保持原接口，不参与外部事务。

```python
embedding = await vectors.prepare(content)  # 在持锁之前完成
async with db.session() as transaction:
    new_version = await sessions.update_metadata(
        session_id, version, end_entry_id,
        {"sec.turn": consolidated_turn},
        expected_metadata={"sec.turn": original_turn},
        transaction=transaction,
    )  # 版本校验先串行化来源会话
    vector_id = await vectors.add_prepared(
        content, embedding, transaction=transaction, type="episode",
        scope=scope, session_id=session_id, entry_id=entry_id, kind="message",
    )
    await transaction.commit()  # 覆盖与向量一起提交；失败整体 rollback
```

### 决策 8：向量空间与后端验证（待确认）

**背景**：不同模型/表示版本的向量不可直接混用，原生查询 metadata 和列类型差异不能仅靠接口声明认为已对齐。

仅声明已验证后端更保守但限制部署；统一各后端并做真实测试支持面更广但成本更高。倾向先明确实际验证范围，再逐后端确认。

固定 embedding 模型/表示版本、维度/有限值/零向量校验仍未实现。native 查询返回完整 metadata，三表向量列已统一，见 [[models]] 决策 6。SQLite 事务回滚和来源幂等可本地验证；真实 PostgreSQL/openGauss 查询仍需要部署环境验证，不标已通过。不预建通用过滤/版本重建框架。

## 对应实现

> `src/sec/storage/vector_store.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 27 | `class VectorHit` | 检索命中结果。 |
| 36 | `class VectorStore` | 底层向量检索协议（记忆/知识库共用，多实现可插拔）。 |
| 132 | `class SqliteVectorStore` | SQLite 实现：暴力余弦 + Python 内建点积（数据量小够用）。 |
| 419 | `class NativeVectorStore` | Postgres(pgvector) / openGauss(DataVec) 原生 vector + HNSW 索引。 |
| 505 | `def create_vector_store` | 工厂：按 backend 创建向量存储实现。 |

## 相关

- [[embedding]]（向量化）
- [[models]]（三张向量表）
- [[检索总览]]（reranker/keyword/hybrid 消费本层）
- [[记忆总览]]（semantic/episodic 消费它）
- [[存储总览]]（本组件所属）
