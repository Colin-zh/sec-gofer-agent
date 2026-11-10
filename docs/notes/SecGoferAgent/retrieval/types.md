---
tags: [retrieval, design, types]
所属模块: src/sec/retrieval/types.py
---

# 检索契约设计

> 对应源码（规划）：`src/sec/retrieval/types.py`。

## 职责（先看这个）

**types = 检索域的纯契约**：数据契约（SearchFilters/Request/Hit/Result）+ 四个协议（FusionStrategy/Source/KeywordSource/Reranker）。不含任何具体实现，是 [[branch]] / [[fusion]] / [[api]] 共同依赖的抽象层。

## 核心抽象（重点代码 + 说明）

### 1. 数据契约

```python
@dataclass(frozen=True, slots=True)
class SearchFilters:
    """统一过滤字段（必须进召回，SQL WHERE，不是取完再过滤）。

    scopes 语义：None=不过滤（内部）；("alice",)=WHERE scope IN (...)
    ("public", "alice")=公共+私有并列。公开入口必须传非空元组。
    """
    scopes: tuple[str, ...] | None = None
    corpora: tuple[str, ...] | None = None   # 语料库多值（None=不过滤；()=ValueError）
    type: str | None = None
    source: str | None = None
    session_id: str | None = None
    corpus: str | None = None
    document_id: str | None = None

@dataclass(frozen=True, slots=True)
class SearchRequest:
    query: str
    top_k: int = 5          # 最终返回数量（上层语义）
    candidate_k: int = 50   # 召回阶段候选数（策略实例配置）
    filters: SearchFilters = field(default_factory=SearchFilters)

@dataclass(frozen=True, slots=True)
class SearchHit:
    """检索命中（跨源归一化；源特有结构化字段进 metadata）。"""
    id: str
    content: str
    score: float
    score_type: str = "cosine"  # cosine / bm25 / rrf / reranker
    source_kind: str = ""       # semantic / episodic / knowledge
    metadata: dict[str, Any] = field(default_factory=dict)

@dataclass(frozen=True, slots=True)
class SearchResult:
    """检索结果（评估元信息不进证据文本）。"""
    hits: tuple[SearchHit, ...]
    strategy: str = ""
    failed_branches: tuple[str, ...] = ()  # 失败 ≠ empty
```

### 2. 四个协议

```python
class FusionStrategy(Protocol):
    """检索策略协议（只读）。"""
    async def search(self, request: SearchRequest) -> SearchResult: ...

class Source(Protocol):
    """只读检索源：按过滤取候选。

    - vector_search 必选；keyword_search / time_search 可选（不支持返回空）。
    """
    kind: str
    async def vector_search(self, query, top_k, filters) -> list[SearchHit]: ...
    async def keyword_search(self, query, top_k, filters) -> list[SearchHit]: ...
    async def time_search(self, top_k, filters) -> list[SearchHit]: ...

class KeywordSource(Protocol):
    """BM25 关键词召回源（跨源共享的 KeywordIndex，或实现 search 的对象）。"""
    async def search(self, query, top_k, filters) -> list[SearchHit]: ...

class Reranker(Protocol):
    """重排器协议。"""
    async def rerank(self, query: str, result: SearchResult) -> SearchResult: ...
```

## 关键决策

### 决策 1：契约与实现分离（strategy/source 合并为 types）

- 原 `strategy.py`（数据 + FusionStrategy 协议）和 `source.py`（Source 协议）都是契约，合并为 `types.py`。
- 实现层（Branch/RRFFusion/Retriever/Reranker 实现）各自独立文件，依赖 types，不反向。

### 决策 2：SearchHit 跨源归一化，结构化字段进 metadata

- 跨源 RRF 需要统一表示，`SearchHit` 只有 id/content/score/score_type/source_kind 通用字段。
- 源特有的结构化字段（type/subject/confidence/entry_id/...）进 `metadata`，cognition 层按 source_kind 从 metadata 重建业务对象。

### 决策 3：score_type 区分分数语义（评估公平）

- cosine / bm25 / rrf / reranker 不可混比；RRF 融合只看排名，不看原始分数。

## 对应实现

> `src/sec/retrieval/types.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 10 | `class SearchFilters` | 统一过滤字段（必须进召回，SQL WHERE，不是取完再过滤）。 |
| 43 | `class SearchRequest` | 检索请求：最终 top_k 属于上层语义，candidate_k 属于策略配置。 |
| 53 | `class SearchHit` | 检索命中（跨源归一化；源特有结构化字段进 metadata）。 |
| 65 | `class SearchResult` | 检索结果（评估元信息不进证据文本）。 |
| 73 | `class FusionStrategy` | 融合策略协议（只读）：融合多路召回分支，返回最终 SearchResult。 |
| 79 | `class Source` | 只读检索源：按过滤取候选。 |
| 101 | `class KeywordSource` | BM25 关键词召回源（跨源共享的 KeywordIndex，或实现 search 的对象）。 |
| 107 | `class Reranker` | 重排器协议：融合后精排。 |

## 相关

- [[api]]（Retriever，消费契约）
- [[branch]] / [[fusion]] / [[api]]（实现层，依赖本契约）
- [[检索总览]]（导航）
