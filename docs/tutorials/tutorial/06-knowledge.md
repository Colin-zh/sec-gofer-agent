# 第 6 课：知识库

> 📁 代码：`tutorial/06-knowledge.py`
> ⏱ 15 分钟
> 前提：`.env` 里配好 `EMBEDDING_*`

## 🎯 目标

让它基于**你喂的文档**回答，而不是靠训练时的记忆瞎猜。

关键概念：`scope`（谁能看）× `corpora`（哪个语料库）。

---

## 🔀 存储后端：SQLite / PostgreSQL

本课**不用额外开关**，直接用 `.env` 里的 `SEC_DATABASE_URL`：

```python
db_url = settings.database_url or "sqlite+aiosqlite:///:memory:"
```

**检索后端自动跟随**：`Database.backend` 按 URL 推断（`sqlite` → FTS5 + 暴力余弦，
`postgresql` → tsvector + pgvector），不用手写 `backend=`。

| `.env` 里的 `SEC_DATABASE_URL` | 实际用的后端 |
| --- | --- |
| `postgresql+asyncpg://...` | **PostgreSQL**（pgvector 原生向量 + HNSW） |
| 空 / 没配 | **SQLite**（`sqlite+aiosqlite:///:memory:`，零依赖） |

两条路都实测跑通过——行为一致，只有延迟和规模不同。
PostgreSQL 需要 `pgvector` 扩展（本仓库 `.env` 已配好）。

---

## 📝 代码

```python
kb = Knowledge(create_vector_store(embedder, db, KnowledgeRow), db)

# 灌入两份文档，分属两个语料库
await kb.ingest(Document(
    document_id="handbook",
    text="发布前必须过 CI。禁止裸 except。",
    corpus="handbook",
    scope="public",        # ← 所有人可读
))
await kb.ingest(Document(
    document_id="contract",
    text="本合同有效期为一年。",
    corpus="legal",
    scope="alice",         # ← 只有 alice 可读
))

cognition = Cognition(
    memory=Memory(embedder, db, provider),
    knowledge=kb,
)
memory = cognition

# 只查 handbook 语料库
bundle = await memory.retrieve(
    "发布前要做什么", top_k=3,
    scopes=("alice",),
    corpora=("handbook",),      # ← 限定语料库
    use_gate=False,             # 教程要确定性（生产一般开着门控）
)
```

实测（`.env` 指向 PostgreSQL 时）：

```text
② 查 handbook：
  发布前必须过 CI。禁止裸 except。公共函数必须有 docstring。

③ 查 handbook + legal：
  本合同有效期为一年，续签需提前 30 天通知。
  发布前必须过 CI。禁止裸 except。公共函数必须有 docstring。

④ bob 查：1 条，其中合同内容 0 条（应为 0）

⑤ Agent 回答： 根据提供的知识证据：
- 发布前必须过 CI。
- 禁止裸 except。
- 公共函数必须有 docstring。
```

---

## 🔍 逐行讲

### 代码 0：检索后端自动跟随数据库

```python
kb = Knowledge(create_vector_store(embedder, db, KnowledgeRow), db)
```

**不用传 `backend=`**：`Database.backend` 从 URL 推断，
`create_vector_store` / `create_keyword_index` 默认读它。

| 数据库 | 向量列 | 关键词索引 |
| --- | --- | --- |
| `sqlite+aiosqlite://` | `TEXT`（JSON） | FTS5 |
| `postgresql+asyncpg://` | `vector`（pgvector） | tsvector + GIN |

**为什么重要**：PG 的 `vector` 列只认 list/ndarray。如果误用 SQLite 实现，
写入时报 `ValueError: expected list or ndarray`——而且要到第一次 `ingest` 才炸。
自动推断把这类错误提前消灭了。

### 代码 1：`scope` 和 `corpus` 是两个正交的维度

| 字段 | 回答 | 例子 |
| --- | --- | --- |
| `scope` | **谁能看** | `public` / `alice` |
| `corpus` | **属于哪个语料库** | `handbook` / `legal` |

```python
Document(scope="public", corpus="handbook")    # 公司手册（所有人）
Document(scope="alice",  corpus="legal")       # alice 的合同
```

检索时两个都能过滤：

```python
await memory.retrieve(
    q,
    scopes=("alice",),                    # → scope IN ('public', 'alice')
    corpora=("handbook", "legal"),        # → corpus IN ('handbook', 'legal')
)
```

**`public` 自动并入 `scopes`**——制度对所有人可见是产品前提，不传也会加。

### 代码 2：`ingest` 的三个特性

```python
await kb.ingest(Document(document_id="handbook", text="...", corpus="handbook"))
```

| 特性 | 行为 |
| --- | --- |
| **切分** | 按 `chunk_size=800` 字符切块（约 400 token） |
| **幂等** | `content_hash` 已存在 → 跳过（改一段只插新增） |
| **原子** | 向量 + BM25 同一事务（否则「向量查得到、关键词查不到」） |

### 代码 3：知识是 `Cognition` 的一个检索源（`Memory` 不认识它）

```python
cognition = Cognition(
    memory=Memory(embedder, db, provider),
    knowledge=kb,
)
memory = cognition
bundle = await memory.retrieve(...)
bundle.knowledge              # ← 知识库命中
bundle.semantic_memories      # ← 事实记忆命中
bundle.episodic_records       # ← 历史片段命中
```

**为什么不直接 `kb.search()`**：

| 直接查知识库 | 走 Memory |
| --- | --- |
| 没有 gate 门控（每句都查） | ✅ 门控先判断要不要查 |
| 知识不会被「来源加权」 | ✅ knowledge ×1.5（制度优先于偏好） |
| 跨源融合要自己实现 | ✅ 一次调用三源融合 |

### 代码 4：`corpora` 的优先级

```python
# 调用方直接给
agent.run(..., corpora=("handbook",))

# 从 AgentDefinition 的 bindings 推
run_definition(definition, ...)     # → resolved.corpora

# 两者都有：定义优先
```

**为什么定义优先**：知识库绑定是 Agent 的能力边界，调用方不该临时扩大范围。

### 代码 5：模型仍然可能「编造」

实测时如果提示词写「根据知识库回答」，模型可能**加进去训练时知道的事**：

```
❌ 不加约束时（模型的回答里出现文档里没有的「PostgreSQL」「回滚流程」）
✅ 加约束后
   "只能根据提供的知识证据回答。证据里没有的信息就说不知道，不要用你自己的知识补充。"
```

**知识库不能防止模型编造**——它只是提供证据。防止编造要靠：

| 手段 | 效果 |
| --- | --- |
| 强约束的 `instructions` | 🟡 有效但不保证 |
| 要求引用 `Source` | 🟡 能看出编造 |
| 后置校验（答案里的关键实体必须在证据里） | ✅ 但需自己实现 |

---

## ✋ 练习

### 练习 1：观察「幂等」（2 分钟）

```python
n1 = await kb.ingest(doc)
n2 = await kb.ingest(doc)       # 同样内容
print(n1, n2)                   # 比如 3, 0
```

**观察**：第二次返回 0（全部被 `content_hash` 跳过）。

### 练习 2：改一段再灌（3 分钟）

```python
await kb.ingest(Document(document_id="handbook", text="发布前必须过 CI。新增一条：必须双人 review。", corpus="handbook"))
```

**观察**：只插入改动的 chunk，原有 chunk 保留。

### 练习 3：验证语料库隔离（2 分钟）

```python
a = await memory.retrieve("有效期", scopes=("alice",), corpora=("legal",), use_gate=False)
b = await memory.retrieve("有效期", scopes=("alice",), corpora=("handbook",), use_gate=False)
print(len(a.knowledge), len(b.knowledge))
```

**观察**：合同只在 `legal` 里；手册只在 `handbook` 里。

---

## ⚠️ 常见坑

### 坑 1：`corpora=()` 静默返回空

**已在当前版本修复**（构造点报 `ValueError`）。

### 坑 2：`ingest` 后立刻检索不到

**原因**：向量和 BM25 是同一事务，但**事务提交后**才可查。如果你的 `ingest` 用了外部事务没提交，就查不到。

### 坑 3：文档太长，检索只命中开头

**原因**：`chunk_size=800` 是按字符硬切，可能把一个逻辑段切断。

**调法**：`kb.ingest(doc, chunk_size=1500)`（更大块，但每块语义更杂）。

**更好的做法**：自己按章节切成多个 `Document`。

---

## 📌 小结

1. **`scope` × `corpus` 正交**：谁能看 / 哪个语料库
2. **`public` 自动并入**（不传也会加），私有必须显式
3. **知识只是 Memory 的一个源**——gate / 融合 / 加权统一在 `retrieve`
4. **知识库不能防止编造**，要靠强约束的 `instructions`

---

## 下一课

第 7 课：**技能**——把「怎么做事」写成文件，让模型按需加载。
