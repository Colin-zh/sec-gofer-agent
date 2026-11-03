"""retrieval 包 —— 通用检索（策略层，记忆/知识库共用）。"""

from sec.retrieval.api import Retriever
from sec.retrieval.branch import BM25Branch, TimeBranch, VectorBranch
from sec.retrieval.fusion import RRFFusion, WeightedFusion
from sec.retrieval.reranker import IdentityReranker
from sec.retrieval.types import (
    FusionStrategy,
    KeywordSource,
    Reranker,
    SearchFilters,
    SearchHit,
    SearchRequest,
    SearchResult,
    Source,
)

__all__ = [
    "Retriever",
    "Source",
    "VectorBranch",
    "BM25Branch",
    "TimeBranch",
    "RRFFusion",
    "WeightedFusion",
    "Reranker",
    "IdentityReranker",
    "FusionStrategy",
    "KeywordSource",
    "SearchFilters",
    "SearchRequest",
    "SearchHit",
    "SearchResult",
]
