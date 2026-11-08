"""检索契约：数据契约 + 三个协议（SearchStrategy / Source / Reranker）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True, slots=True)
class SearchFilters:
    """统一过滤字段（必须进召回，SQL WHERE，不是取完再过滤）。

    `scopes` 语义：
    - `None` → 不按 scope 过滤（仅存储层内部 / 单租户工具使用）
    - `("alice",)` → `WHERE scope IN ('alice')`
    - `("public", "alice")` → 公共 + 私有并列（知识库场景）

    公开入口（`Memory.retrieve` / `Knowledge.search`）必须传非空元组——
    `None` 在多租户下等价「查所有用户」，是最危险的默认值。
    """

    scopes: tuple[str, ...] | None = None
    type: str | None = None
    source: str | None = None
    session_id: str | None = None
    # 语料库多值（对齐 scopes）：None=不过滤；("a","b") → WHERE corpus IN (...)
    # 一个 Agent 绑定多个知识库时必需；() → ValueError。
    corpora: tuple[str, ...] | None = None
    document_id: str | None = None

    def __post_init__(self) -> None:
        """空元组是编程错误 —— 在构造点就报，不让它被融合层当「分支失败」吞掉。"""
        for name, value in (("scopes", self.scopes), ("corpora", self.corpora)):
            if value is None:
                continue
            if not value:
                raise ValueError(f"{name} must not be empty; pass None to skip filtering")
            if any(not item.strip() for item in value):
                raise ValueError(f"{name} must contain nonempty strings")


@dataclass(frozen=True, slots=True)
class SearchRequest:
    """检索请求：最终 top_k 属于上层语义，candidate_k 属于策略配置。"""

    query: str
    top_k: int = 5
    candidate_k: int = 50
    filters: SearchFilters = field(default_factory=SearchFilters)


@dataclass(frozen=True, slots=True)
class SearchHit:
    """检索命中（跨源归一化；源特有结构化字段进 metadata）。"""

    id: str
    content: str
    score: float
    score_type: str = "cosine"  # cosine / bm25 / rrf / reranker
    source_kind: str = ""  # semantic / episodic / knowledge
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class SearchResult:
    """检索结果（评估元信息不进证据文本）。"""

    hits: tuple[SearchHit, ...]
    strategy: str = ""
    failed_branches: tuple[str, ...] = ()  # 失败 ≠ empty


class FusionStrategy(Protocol):
    """融合策略协议（只读）：融合多路召回分支，返回最终 SearchResult。"""

    async def search(self, request: SearchRequest) -> SearchResult: ...


class Source(Protocol):
    """只读检索源：按过滤取候选。

    - `vector_search` 必选（向量召回）
    - `keyword_search` / `time_search` 可选，不支持时返回空列表
    """

    kind: str

    async def vector_search(
        self, query: str, top_k: int, filters: SearchFilters
    ) -> list[SearchHit]: ...

    async def keyword_search(
        self, query: str, top_k: int, filters: SearchFilters
    ) -> list[SearchHit]:
        return []

    async def time_search(self, top_k: int, filters: SearchFilters) -> list[SearchHit]:
        return []


class KeywordSource(Protocol):
    """BM25 关键词召回源（跨源共享的 KeywordIndex，或实现 search 的对象）。"""

    async def search(self, query: str, top_k: int, filters: SearchFilters) -> list[SearchHit]: ...


class Reranker(Protocol):
    """重排器协议：融合后精排。"""

    async def rerank(self, query: str, result: SearchResult) -> SearchResult: ...
