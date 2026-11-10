---
tags: [retrieval, design, fusion]
所属模块: src/sec/retrieval/fusion.py
---

# 融合策略设计（RRFFusion）

> 对应源码：`src/sec/retrieval/fusion.py`。

## 职责（先看这个）

**RRFFusion = 统一 RRF 融合多路召回分支（跨源）**。多路 Branch 各取候选（候选可能有不同分数语义），RRF 只看**排名**融合成单一排序，取最终 top_k。

```python
strategy = RRFFusion(VectorBranch(semantic), VectorBranch(episodic))
result = await strategy.search(SearchRequest(query="客户偏好", top_k=5))
```

## 核心抽象（重点代码 + 说明）

```python
def _rrf(rankings: Sequence[Sequence[SearchHit]], k: int = 60) -> list[SearchHit]:
    """RRF：score = Σ 1/(k + rank)，多路排名融合 + 去重（id 相同合并）。"""
    scores: dict[str, float] = {}
    by_id: dict[str, SearchHit] = {}
    for ranking in rankings:
        for rank, hit in enumerate(ranking, start=1):
            scores[hit.id] = scores.get(hit.id, 0.0) + 1.0 / (k + rank)
            by_id[hit.id] = hit
    ordered = sorted(scores, key=lambda i: scores[i], reverse=True)
    return [replace(by_id[i], score=scores[i], score_type="rrf") for i in ordered]

class RRFFusion:
    """多路召回分支统一融合（FusionStrategy 实现）。"""
    def __init__(self, *branches, k: int = 60):
        self.branches = branches
        self.k = k

    async def search(self, request: SearchRequest) -> SearchResult:
        results = await asyncio.gather(
            *(b.recall(request) for b in self.branches), return_exceptions=True
        )
        rankings = [r for r in results if not isinstance(r, BaseException)]
        failed = tuple(
            b.__class__.__name__
            for b, r in zip(self.branches, results, strict=False)
            if isinstance(r, BaseException)
        )
        merged = _rrf(rankings, self.k)
        return SearchResult(
            hits=tuple(merged[: request.top_k]),
            strategy="rrf",
            failed_branches=failed,
        )

class WeightedFusion:
    """加权融合（可选，评估用）：score = Σ w_i / (k + rank_i)，权重相等时退化为 RRF。"""
    def __init__(self, *branches, weights=None, k: int = 60):
        self.branches = branches
        self.weights = list(weights) if weights is not None else [1.0] * len(branches)
        self.k = k

    async def search(self, request: SearchRequest) -> SearchResult:
        # 同 RRFFusion，只是 _rrf 换成 _weighted_rrf（按权重 Σ w_i/(k+rank_i)）
        ...
```

## 关键决策

### 决策 1：RRF 默认，加权融合作为可选（权重难调、评估不公平）

- RRF 只依赖排名（`1/(k+rank)`），无需归一化不同分数（cosine/BM25 不可比）——**默认策略**。
- `WeightedFusion` 用「加权 RRF」（`Σ w_i/(k+rank_i)`）作为可选实现：权重相等时退化为 RRF，供「某路召回更可信」的场景显式使用；默认不引入（权重是超参，调权重污染公平对比）。
- 两者都实现 [[types]] 的 `FusionStrategy` 协议，换策略 = 换 `Retriever` 的 strategy 参数。

### 决策 2：融合后统一 score_type="rrf"，失败分支显式记录

- 融合后分数是 RRF 分数，`score_type="rrf"` 与 cosine/bm25 区分。
- `failed_branches` 记录失败的分支（失败 ≠ 无结果），评估时可见（[[检索总览]] 决策 6）。

### 决策 3：去重按 id（跨源同记录合并）

- semantic/episodic/knowledge 的 id 全局唯一，RRF 按 id 合并（同记录在多路命中时分数累加）。

## 对应实现

> `src/sec/retrieval/fusion.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 41 | `class RRFFusion` | 统一 RRF 融合多路召回分支（跨源，默认）。 |
| 73 | `class WeightedFusion` | 加权融合（可选，评估用）：score = Σ w_i / (k + rank_i)，权重相等时退化为 RRF。 |

## 相关

- [[types]]（FusionStrategy 协议 + SearchResult）
- [[branch]]（Branch 是可组合单元）
- [[api]]（持有 strategy）
- [[api]]（门面组装 strategy）
- [[检索总览]]（导航）
