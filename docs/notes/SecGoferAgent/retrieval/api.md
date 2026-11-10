---
tags: [retrieval, design, api]
所属模块: src/sec/retrieval/api.py
---

# 检索入口设计（Retriever）

> 对应源码：`src/sec/retrieval/api.py`。

## 职责（先看这个）

**Retriever = 唯一检索入口**：既是「检索决策者」（持源 + 策略 + 重排器），又是「preset 工厂」（vector/hybrid classmethod）。不单独建门面层——preset 组装和执行合一。

```python
r = Retriever.hybrid([semantic, episodic], keyword_index=kw_index)
hits = await r.retrieve("客户偏好", top_k=5, filters=SearchFilters(scope="alice"))
```

## 核心抽象（重点代码 + 说明）

```python
class Retriever:
    """唯一检索入口（持源 + 策略 + 重排器）+ preset 工厂。"""

    def __init__(
        self,
        sources: Sequence[Source],
        strategy: FusionStrategy,
        reranker: Reranker | None = None,
        candidate_k: int = 50,
    ):
        self.sources = list(sources)
        self.strategy = strategy
        self.reranker = reranker
        self.candidate_k = candidate_k

    @classmethod
    def vector(cls, sources, fusion=RRFFusion, fusion_kwargs=None, **kw) -> Retriever:
        """单路向量；fusion 可换策略（如 WeightedFusion）。"""
        branches = [VectorBranch(s) for s in sources]
        return cls(sources, fusion(*branches, **(fusion_kwargs or {})), **kw)

    @classmethod
    def hybrid(
        cls,
        sources,
        keyword_index: Any | None = None,
        time_order: bool = True,
        fusion: type[FusionStrategy] = RRFFusion,
        fusion_kwargs: dict[str, Any] | None = None,
        **kw,
    ) -> Retriever:
        """三路（默认）：BM25 + 向量 + 时间；缺省降级，fusion 可换策略。"""
        branches: list = []
        if keyword_index is not None:
            branches.append(BM25Branch(keyword_index))      # BM25 底层
        branches.extend(VectorBranch(s) for s in sources)
        if time_order:
            branches.extend(TimeBranch(s) for s in sources)  # 时间召回
        return cls(sources, fusion(*branches, **(fusion_kwargs or {})), **kw)

    async def retrieve(
        self, query: str, top_k: int = 5, *, filters: SearchFilters | None = None
    ) -> list[SearchHit]:
        request = SearchRequest(
            query=query,
            top_k=top_k,
            candidate_k=self.candidate_k,
            filters=filters or SearchFilters(),
        )
        result = await self.strategy.search(request)
        if self.reranker is not None:
            result = await self.reranker.rerank(query, result)
        return list(result.hits[:top_k])
```

## 关键决策

### 决策 1：preset 工厂与执行器合一，不单独建门面层

- `Retriever` 既是执行器（`retrieve`），又是工厂（`vector`/`hybrid` classmethod）。
- 之前拆「门面（纯工厂）+ Retriever（执行器）」会重合（两者都持源+策略+重排器），合并后职责单一。

### 决策 2：preset 两个（vector / hybrid），不引入 DSL

- `vector`（单路向量，阶段1行为不变）+ `hybrid`（三路 RRF，阶段2默认）。
- preset 是「命名的一组 Branch」，后续加 preset 加一个 classmethod 即可，不建配置 DSL / 注册中心。

### 决策 3：底层索引按需注入，缺省降级

- `hybrid(sources)` 不传 keyword_index → 退化为「向量 + 时间」；不传 time_order → 纯向量。
- 底层能力（BM25/时间）缺省时降级，不报错——preset 组合能力而非强依赖。

### 决策 4：candidate_k 是构造配置，top_k 是调用参数

- `candidate_k=50` 构造时定（策略实例配置）；`top_k=5` 每次调用传（上层语义）。
- 上层（Memory/Loop）只关心 top_k，不感知召回候选数（[[检索总览]] 决策 6）。

## 对应实现

> `src/sec/retrieval/api.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 20 | `class Retriever` | 唯一检索入口（持源 + 策略 + 重排器）+ preset 工厂。 |

## 相关

- [[types]]（FusionStrategy/Source/SearchRequest 契约）
- [[branch]]（vector/hybrid 组合的 Branch）
- [[fusion]]（RRFFusion）
- [[检索总览]]（导航）
