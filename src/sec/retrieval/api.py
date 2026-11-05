"""检索入口：Retriever（唯一入口 + preset 工厂）。"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sec.retrieval.branch import BM25Branch, TimeBranch, VectorBranch
from sec.retrieval.fusion import RRFFusion
from sec.retrieval.types import (
    FusionStrategy,
    Reranker,
    SearchFilters,
    SearchHit,
    SearchRequest,
    Source,
)


class Retriever:
    """唯一检索入口（持源 + 策略 + 重排器）+ preset 工厂。

    两种用法：

    ① preset（常用组合，一行）：
        r = Retriever.hybrid([semantic, episodic], keyword_index=kw)
        # → RRFFusion(BM25Branch(kw), VectorBranch(semantic), VectorBranch(episodic),
        #              TimeBranch(semantic), TimeBranch(episodic))

    ② 直接实例化（自定义策略）：
        r = Retriever(
            [semantic, episodic],
            WeightedFusion(VectorBranch(semantic), BM25Branch(kw), weights=[2.0, 1.0]),
        )

    执行（两种方式一样）：
        hits = await r.retrieve("客户偏好", top_k=5, filters=SearchFilters(scopes=("alice",)))
    """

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
    def vector(
        cls,
        sources: Sequence[Source],
        fusion: type[FusionStrategy] = RRFFusion,
        fusion_kwargs: dict[str, Any] | None = None,
        **kw: Any,
    ) -> Retriever:
        """单路向量 preset。

        Example:
            r = Retriever.vector([semantic, episodic])
            # 换加权融合：
            r = Retriever.vector(
                [semantic, episodic],
                fusion=WeightedFusion, fusion_kwargs={"weights": [2.0, 1.0]},
            )
        """
        branches = [VectorBranch(s) for s in sources]
        return cls(sources, fusion(*branches, **(fusion_kwargs or {})), **kw)

    @classmethod
    def hybrid(
        cls,
        sources: Sequence[Source],
        keyword_index: Any | None = None,
        time_order: bool = True,
        fusion: type[FusionStrategy] = RRFFusion,
        fusion_kwargs: dict[str, Any] | None = None,
        **kw: Any,
    ) -> Retriever:
        """三路 preset：BM25 + 向量 + 时间；缺省降级（不传即不加该路），fusion 可换策略。

        Example:
            r = Retriever.hybrid([semantic, episodic], keyword_index=kw)
            # 换加权融合：
            r = Retriever.hybrid(
                [semantic, episodic], keyword_index=kw,
                fusion=WeightedFusion, fusion_kwargs={"weights": [1.0, 2.0, 1.0, 1.0, 1.0]},
            )
        """
        branches: list[Any] = []
        if keyword_index is not None:
            branches.append(BM25Branch(keyword_index))
        branches.extend(VectorBranch(s) for s in sources)
        if time_order:
            branches.extend(TimeBranch(s) for s in sources)
        return cls(sources, fusion(*branches, **(fusion_kwargs or {})), **kw)

    async def retrieve(
        self, query: str, top_k: int = 5, *, filters: SearchFilters | None = None
    ) -> list[SearchHit]:
        """执行检索：构造 SearchRequest → strategy.search → 可选重排 → top_k 截断。

        Example:
            hits = await r.retrieve("客户偏好", top_k=5, filters=SearchFilters(scopes=("alice",)))
        """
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
