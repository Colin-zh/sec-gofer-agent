---
tags: [cognition, knowledge, design, api]
所属模块: src/sec/cognition/knowledge/api.py
status: implemented
---

# 知识库门面（api）

> 对应源码：`src/sec/cognition/knowledge/api.py`（124 行）
> 依赖：[[cognition/knowledge/models]]、[[cognition/knowledge/ingestion]]、[[cognition/knowledge/publication]]

## 职责

`Knowledge` 是知识库的**唯一入口**：录入、归档、检索。

```python
kb = Knowledge(create_vector_store(embedder, db, KnowledgeRow), db)

await kb.ingest(Document(document_id="handbook", text="发布前要过 CI。"))   # 写
await kb.version("handbook", "v2", scopes=("public",))                      # 归档
# 读：不在本类，走 Memory.retrieve（见下）
```

## 关键设计：**读操作不在这里**

| 操作 | 在哪 |
| --- | --- |
| `ingest` / `version` | `Knowledge`（本文件） |
| **检索** | `Memory.retrieve()` → `Retriever` → `Knowledge.vector_search()` |
| 写库 | `VectorStore` |

**为什么检索不暴露成 `kb.search()`**：

```
Memory.retrieve(scopes=, corpora=)
    → gate 门控（LLM 判断要不要查）
    → Retriever（策略：VectorBranch / RRFFusion / ...）
    → 跨源融合（semantic + episodic + knowledge）
    → 按来源加权（knowledge ×1.5）
    → EvidenceBundle
```

知识库只是**其中一个检索源**。让它有独立 `search()` 会导致：
- 调用方要自己决定「先查记忆还是先查知识」
- 跨源融合逻辑重复实现
- gate 门控被绕过

所以 `Knowledge` 只实现 `Source` 协议（`vector_search` / `keyword_search` / `time_search`），
**检索编排归 `Memory`**。

## 三个协议方法：`public` 自动并入

```python
class Knowledge(VectorStoreBacked):
    kind = "knowledge"
    PUBLIC_SCOPE = "public"

    @classmethod
    def _with_public(cls, filters: SearchFilters) -> SearchFilters:
        """把 public 并入 scopes（已包含时原样返回）。"""
        if filters.scopes is None:
            return filters
        if cls.PUBLIC_SCOPE in filters.scopes:
            return filters
        return replace(filters, scopes=(cls.PUBLIC_SCOPE, *filters.scopes))

    async def vector_search(self, query, top_k, filters):
        return await super().vector_search(query, top_k, self._with_public(filters))
    # keyword_search / time_search 同理
```

**为什么自动并入**：

| | 不自动 | 自动（我们） |
| --- | --- | --- |
| 调用方 | 每次记得写 `("public", "alice")` | 只写 `("alice",)` |
| 漏写后果 | 用户查不到公司制度，以为「知识库坏了」 | —— |
| 是否可选项 | —— | ❌ **不是选项**，制度对所有人可见是产品前提 |

**私有文档反过来**：必须显式出现在 `scopes` 里才可见。

## `ingest` —— 录入

```python
async def ingest(self, document: Document, *, chunk_size: int = 800) -> int:
    """切分 → 嵌入 → 索引（content_hash 幂等 + 向量/BM25 同一事务）。"""
    chunks = split_text(document.text, chunk_size)
    for i, (text, content_hash) in enumerate(zip(chunks, content_hashes(chunks), strict=True)):
        if await self._content_hash_exists(content_hash):
            continue                                    # 幂等跳过
        async with self._store.session() as tx:         # 同一事务
            doc_id = await self._store.add(text, type="knowledge", ..., transaction=tx)
            if self._keyword_index is not None:
                await self._keyword_index.add(doc_id, text, self.kind, ..., transaction=tx)
            await tx.commit()
```

**三个要点**：

| 要点 | 说明 |
| --- | --- |
| `chunk_size=800` 字符 | 约 400 token，对齐 embedding 输入上限 |
| **向量 + BM25 同一事务** | 否则「向量查得到但关键词查不到」（或反之） |
| `content_hash` 幂等 | 重复 ingest 跳过（见 [[cognition/knowledge/ingestion]]） |

**为什么向量和 BM25 要原子**：两者是同一份内容的两条索引。只成功一半会导致
检索结果依赖策略（`VectorBranch` 查到、`BM25Branch` 查不到）。

## `version` —— 归档

```python
async def version(self, document_id: str, new_version: str, *, scopes: tuple[str, ...]) -> None:
    await archive_document(self._store, document_id, scopes=scopes)
    del new_version
```

**`scopes` 必填**——这是破坏性操作，漏传会连带归档他人数据（真实 bug，已修）。

**`new_version` 不写内容**：只表达调用方意图。要发布 v2 必须先 `ingest` v2 内容。
正确顺序：

```python
await kb.version("handbook", "v2", scopes=("public",))    # ① 先归档旧的
await kb.ingest(Document(document_id="handbook", text="v2 内容", version="v2"))  # ② 再插新的
```

反了就全没了。见 [[cognition/knowledge/publication]]。

## `_to_chunk` —— 从存储行转领域模型

```python
@staticmethod
def _to_chunk(hit: VectorHit) -> KnowledgeChunk:
    meta = hit.metadata
    return KnowledgeChunk(
        text=hit.content,
        document_id=meta.get("document_id", ""),
        ...
        valid_until=meta.get("expires_at"),
    )
```

**字段映射**：存储层的 `expires_at` → 领域的 `valid_until`。
命名不一致是历史原因（一个描述「何时失效」，一个描述「有效期到何时」）。

## 未实现（明确记录）

| 能力 | 状态 |
| --- | --- |
| ACL（文档级权限） | ❌ 只有 `scope` 过滤 |
| `KnowledgeQuery` / `retrieve()` | ❌ 检索统一走 `Memory` |
| 独立 `search()` | ❌ 见上文「读操作不在这里」 |

## 参考分析

| 框架 | 知识库 API | 借鉴点 | 差异 |
| --- | --- | --- | --- |
| **LlamaIndex** | `VectorStoreIndex.query()` | 独立检索入口 | 我们的检索统一在 Memory |
| **LangChain** | `VectorStore.similarity_search()` | 同上 | 同上 |
| **Dify** | 数据集 + 命中测试 | 分「数据集」概念 | 我们用 `corpus` 字符串 |
| **Claude Code** | 无知识库（靠读文件） | —— | —— |

**差异根源**：我们把「知识」当**记忆的一个来源**（CoALA 的 Semantic 静态扩展），
所以检索必须和记忆统一（gate 门控 + 跨源融合 + 来源加权）。
独立检索入口的框架通常把知识当「另一个数据库」。

## 对应实现

> `src/sec/cognition/knowledge/api.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 23 | `class Knowledge` | 知识门面（静态知识，录入分路径 ingestion）。 |

## 相关

- [[cognition/knowledge/models]]（`Document` / `KnowledgeChunk`）
- [[cognition/knowledge/ingestion]]（幂等判定）
- [[cognition/knowledge/publication]]（归档）
- [[cognition/memory/api]]（`Memory.retrieve` 是检索入口）
- [[retrieval/api]]（`Retriever` 策略）
