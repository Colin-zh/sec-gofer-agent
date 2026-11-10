---
tags: [retrieval, design, branch]
所属模块: src/sec/retrieval/branch.py
---

# 召回分支设计

> 对应源码：`src/sec/retrieval/branch.py`。

## 职责（先看这个）

**Branch = 召回分支 = 召回方式 × 底层索引**。三路召回（向量 / BM25 / 时间）各自一个 Branch，是 [[fusion]]（RRFFusion）的可组合单元。召回只取候选（candidate_k），融合与截断交给策略层。

```python
branches = [
    VectorBranch(semantic_source),   # 向量召回
    BM25Branch(keyword_index),       # BM25 召回（阶段2）
    TimeBranch(time_order),          # 时间召回（阶段2）
]
```

## 核心抽象（重点代码 + 说明）

```python
class VectorBranch:
    """向量召回分支（语义）。"""
    def __init__(self, source: Source):
        self.source = source
    async def recall(self, request: SearchRequest) -> list[SearchHit]:
        return await self.source.vector_search(request.query, request.candidate_k, request.filters)

class BM25Branch:
    """关键词召回分支（BM25），接受跨源共享的 KeywordSource（KeywordIndex）。"""
    def __init__(self, source: KeywordSource):
        self.source = source
    async def recall(self, request: SearchRequest) -> list[SearchHit]:
        return await self.source.search(request.query, request.candidate_k, request.filters)

class TimeBranch:
    """时间召回分支（最近优先）。"""
    def __init__(self, source: Source):
        self.source = source
    async def recall(self, request: SearchRequest) -> list[SearchHit]:
        return await self.source.time_search(request.candidate_k, request.filters)
```

## 关键决策

### 决策 1：Branch 只取候选，不截断 top_k

- Branch.recall 返回 candidate_k 条候选，最终 top_k 截断由 [[fusion]]（RRF 融合后）做。
- 若 Branch 内部就截断到 top_k，后续重排/融合无提升空间（[[检索总览]] 决策 6）。

### 决策 2：Branch 依赖 Source 协议，不依赖底层实现

- Branch 只调 `Source.vector_search/keyword_search/time_search`，不 import 底层具体类；底层可换实现，Branch 零改动。

### 决策 3：BM25/时间的底层内联在分支层，不单独建 storage 文件

| 分支 | 底层实现 | 位置 |
| --- | --- | --- |
| VectorBranch | 向量余弦 | `storage.vector_store`（已有） |
| BM25Branch | 倒排索引（阶段2 内存倒排 → 后置 FTS5） | 内联在分支层 / Store.keyword_search |
| TimeBranch | SQL `ORDER BY updated_at DESC` | 内联在 Store.time_search |

- BM25/时间是「召回分支」，不是独立的存储抽象——不单独建 `keyword_store.py`/`time.py`。
- 倒排数据：写入时 Store.add 同步更新（阶段2 内存倒排，后置 FTS5 外部内容表）。
- 时间召回：复用已有 `updated_at` 列，几行 SQL，无需新表/新索引。

## 对应实现

> `src/sec/retrieval/branch.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 8 | `class VectorBranch` | 向量召回分支（语义）。 |
| 18 | `class BM25Branch` | 关键词召回分支（BM25），接受跨源共享的 KeywordSource（KeywordIndex）。 |
| 28 | `class TimeBranch` | 时间召回分支（最近优先，底层 SQL ORDER BY updated_at 内联）。 |

## 相关

- [[types]]（Source 协议 + SearchRequest/SearchHit）
- [[fusion]]（RRFFusion 组合 Branch）
- [[检索总览]]（导航）
