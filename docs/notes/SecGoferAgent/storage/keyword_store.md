---
tags: [storage, design, keyword]
所属模块: src/sec/storage/keyword_store.py
---

# BM25 关键词索引设计

> 对应源码：`src/sec/storage/keyword_store.py`（KeywordIndex 协议 + SQLite FTS5 + Postgres tsvector）。

## 职责（先看这个）

**KeywordIndex = BM25 关键词索引（底层，storage 层）**：精确词匹配（「VIP」必须出现），与向量（语义）互补。类比 [[vector_store]]（向量底层），由 `BM25Branch`（[[branch]]）消费，写入由业务 Store.add 同步更新。

## 核心抽象（重点代码 + 说明）

### 1. KeywordIndex 协议

```python
class KeywordIndex(Protocol):
    async def ensure_table(self) -> None: ...  # 建表（事务外，供 add 前调用）
    async def add(self, doc_id, content, source_kind, *, scope=None, type=None,
                  source=None, session_id=None, corpus=None, document_id=None,   # 写入：单值
                  transaction=None) -> None: ...
    async def delete(self, doc_id, transaction=None) -> None: ...
    async def search(self, query, top_k, filters) -> list[SearchHit]: ...
```

### 2. 分词：jieba 预分词（中英统一）

```python
def tokenize(text: str) -> list[str]:
    """jieba 预分词（中文按词、英文按空格），过滤标点。"""
    ...
```

- **jieba 预分词 → 空格 join** → 底层 `FTS5 unicode61` / `tsvector 'simple'`，不依赖 FTS5 trigram / tsvector zhparser，避免后端分词差异。
- 英文 nltk `word_tokenize` 作为后置可选优化（需 punkt 下载），当前用 jieba + 正则。

### 3. 双后端实现（生产级，对齐 VectorStore 多后端）

| 实现 | 后端 | 说明 |
| --- | --- | --- |
| `SqliteKeywordIndex` | SQLite **FTS5** | `CREATE VIRTUAL TABLE keyword_fts`，`bm25()` 评分，`MATCH` 查询 |
| `PostgresKeywordIndex` | Postgres **tsvector** + GIN | `to_tsvector('simple', 分词后)`，`ts_rank_cd` 评分 |

- 统一表 `keyword_fts`，`source_kind` 列区分 semantic/episodic/knowledge。
- 过滤字段（scope/type/source/session_id/corpus/document_id）UNINDEXED 列，`MATCH`/`tsv @@` + WHERE 过滤——**过滤进召回**。

### 4. 工厂

```python
def create_keyword_index(db, backend="sqlite") -> KeywordIndex:
    # sqlite → SqliteKeywordIndex(FTS5)；postgres/opengauss → PostgresKeywordIndex(tsvector)
```

## 关键决策

### 决策 1：jieba 预分词 + 底层 simple tokenizer（统一中英）

- 中文分词（jieba）在 Python 侧完成，底层 FTS5/tsvector 用最简 tokenizer（unicode61/simple）。
- 避免 FTS5 trigram 与 tsvector zhparser 的分词差异，换后端零改动。

### 决策 2：写入同步（Store.add 时同步更新，与向量同一事务）

- Store.add 成功后调 `keyword_index.add(doc_id, content, source_kind, ...)`；delete 同步 `delete`。
- **向量 + BM25 放同一事务**：`add`/`delete` 支持 `transaction` 参数，`ensure_table()` 在事务外建表；任一失败整体回滚（方案 A，见 [[vector_store]]）。

### 决策 3：分数方向统一为「越大越相关」，`score_type="bm25"`

**问题**：两种后端的原始评分数值方向相反。

| 后端 | 原始函数 | 值域 | 「更相关」 |
| --- | --- | --- | --- |
| SQLite FTS5 | `bm25()` | **≤ 0** | 更**负** |
| Postgres | `ts_rank_cd()` | **≥ 0** | 更**正** |

同一个 `SearchHit.score` 字段两种方向，调用方（评估脚本、自建加权融合）在 SQLite 上
按 score 排序会得到**相反结论**。

**修法**：SQLite 侧取反。

```sql
-- 之前（方向与 Postgres 相反）
SELECT ..., bm25(keyword_fts) AS score FROM keyword_fts
WHERE ... ORDER BY score LIMIT :k

-- 现在（统一「越大越相关」）
SELECT ..., -bm25(keyword_fts) AS score FROM keyword_fts
WHERE ... ORDER BY score DESC LIMIT :k
```

`-x DESC` 与 `x ASC` **完全等价**——顺序一点没变，只改了符号。

**为什么排序不受影响**：RRF 融合只用**名次**（`enumerate(ranking, start=1)`），
从不读 `score`。所以这个修复只改善「单路返回时 score 的可解释性」。

**FTS5 的一个坑**：`bm25()` 的 IDF 在词出现于超过一半文档时**为负**，
FTS5 会 clamp 到 0 → 小数据集上所有分数都是 0。这不是 bug，是 BM25 的数学性质；
测试要构造足够多背景文档才能看到分数区分度（见 `tests/test_keyword_score.py`）。

**`score_type`**：`SearchHit.score_type="bm25"`，与 `cosine` / `rrf` / `reranker` 区分，
调用方据此判断「这些分数能不能横向比较」。

## 参考分析（只引开源框架）

| 框架 | 借鉴点 |
| --- | --- |
| **SQLite FTS5** | 内置 bm25 评分 + MATCH 查询 |
| **Postgres tsvector** | 生产级全文检索 + GIN 索引 |
| **Hindsight** | 关键词（BM25）作为多路召回的一路 |

## 对应实现

> `src/sec/storage/keyword_store.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 68 | `def tokenize` | 中英混合分词：jieba 预分词（中文按词、英文按空格），过滤标点 + 停用词。 |
| 83 | `class KeywordIndex` | BM25 关键词索引（写入由 Store.add 同步，读由 BM25Branch 调）。 |
| 116 | `class SqliteKeywordIndex` | SQLite FTS5（生产）。统一表 keyword_fts，source_kind 区分语义/情景/知识。 |
| 247 | `class PostgresKeywordIndex` | Postgres tsvector + GIN（生产）。jieba 预分词后 to_tsvector('simple')。 |
| 402 | `def create_keyword_index` | 工厂：按 backend 创建 BM25 索引。 |

## 相关

- [[branch]]（BM25Branch 消费本层）
- [[vector_store]]（向量底层，同类）
- [[types]]（SearchHit/SearchFilters）
- [[检索总览]]（导航）
