"""融合策略：多路召回分支统一融合（RRF + 加权）。"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import replace

from sec.retrieval.branch import BM25Branch, TimeBranch, VectorBranch
from sec.retrieval.types import SearchHit, SearchRequest, SearchResult

type Branch = VectorBranch | BM25Branch | TimeBranch


def _rrf(rankings: Sequence[Sequence[SearchHit]], k: int = 60) -> list[SearchHit]:
    """RRF 融合：score = Σ 1/(k + rank)，多路排名融合 + 去重（id 相同合并）。"""
    scores: dict[str, float] = {}
    by_id: dict[str, SearchHit] = {}
    for ranking in rankings:
        for rank, hit in enumerate(ranking, start=1):
            scores[hit.id] = scores.get(hit.id, 0.0) + 1.0 / (k + rank)
            by_id[hit.id] = hit
    ordered = sorted(scores, key=lambda i: scores[i], reverse=True)
    return [replace(by_id[i], score=scores[i], score_type="rrf") for i in ordered]


def _weighted_rrf(
    rankings: Sequence[Sequence[SearchHit]], weights: Sequence[float], k: int = 60
) -> list[SearchHit]:
    """加权 RRF：score = Σ w_i / (k + rank_i)，权重相等时退化为 RRF。"""
    scores: dict[str, float] = {}
    by_id: dict[str, SearchHit] = {}
    for weight, ranking in zip(weights, rankings, strict=False):
        for rank, hit in enumerate(ranking, start=1):
            scores[hit.id] = scores.get(hit.id, 0.0) + weight / (k + rank)
            by_id[hit.id] = hit
    ordered = sorted(scores, key=lambda i: scores[i], reverse=True)
    return [replace(by_id[i], score=scores[i], score_type="weighted") for i in ordered]


class RRFFusion:
    """统一 RRF 融合多路召回分支（跨源，默认）。"""

    def __init__(self, *branches: Branch, k: int = 60):
        self.branches = branches
        self.k = k

    async def search(self, request: SearchRequest) -> SearchResult:
        rankings, failed = await self._recall(request)
        merged = _rrf(rankings, self.k)
        return SearchResult(
            hits=tuple(merged[: request.top_k]),
            strategy="rrf",
            failed_branches=failed,
        )

    async def _recall(
        self, request: SearchRequest
    ) -> tuple[list[list[SearchHit]], tuple[str, ...]]:
        results = await asyncio.gather(
            *(b.recall(request) for b in self.branches),
            return_exceptions=True,
        )
        rankings = [r for r in results if not isinstance(r, BaseException)]
        failed = tuple(
            b.__class__.__name__
            for b, r in zip(self.branches, results, strict=False)
            if isinstance(r, BaseException)
        )
        return rankings, failed


class WeightedFusion:
    """加权融合（可选，评估用）：score = Σ w_i / (k + rank_i)，权重相等时退化为 RRF。

    默认不引入（权重难调、评估不公平），供「某路召回更可信」的场景显式使用。
    """

    def __init__(self, *branches: Branch, weights: Sequence[float] | None = None, k: int = 60):
        self.branches = branches
        self.weights = list(weights) if weights is not None else [1.0] * len(branches)
        self.k = k

    async def search(self, request: SearchRequest) -> SearchResult:
        results = await asyncio.gather(
            *(b.recall(request) for b in self.branches),
            return_exceptions=True,
        )
        rankings = [r for r in results if not isinstance(r, BaseException)]
        failed = tuple(
            b.__class__.__name__
            for b, r in zip(self.branches, results, strict=False)
            if isinstance(r, BaseException)
        )
        merged = _weighted_rrf(rankings, self.weights, self.k)
        return SearchResult(
            hits=tuple(merged[: request.top_k]),
            strategy="weighted",
            failed_branches=failed,
        )
