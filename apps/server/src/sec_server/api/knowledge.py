"""知识库：语料库列表 / 录入文档 / 检索试跑 / 删除文档。

和记忆的区别：知识是**静态资料**（制度、手册），记忆是**从对话里沉淀的**。
所以知识有 `corpus`（语料库）概念，记忆没有。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field

from sec.cognition.block import PUBLIC_SCOPE
from sec.cognition.knowledge.models import Document
from sec_server.deps import CognitionDep, UserDep

router = APIRouter(tags=["knowledge"])


class CorpusOut(BaseModel):
    corpus: str
    documents: int
    chunks: int
    updated_at: float


class CorporaOut(BaseModel):
    items: list[CorpusOut]


class IngestBody(BaseModel):
    document_id: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=1)
    corpus: str = Field(default="default", max_length=100)
    version: str = Field(default="v1", max_length=50)
    public: bool = Field(
        default=False,
        description="true = scope 写 public（所有人可见）；false = 只对当前用户可见",
    )
    chunk_size: int = Field(default=800, ge=100, le=8000)


class IngestOut(BaseModel):
    document_id: str
    chunks: int


class SearchHitOut(BaseModel):
    """一条检索证据。

    字段来自 `EvidenceRef`（SDK 的统一证据引用）——它**不复制全文**，只存
    引用 + 摘要。所以这里没有 `corpus`：`source_id` 是知识块的存储 id，
    要 corpus 得回表查（试跑用不上）。
    """

    content: str
    source_id: str
    score: float
    locator: str = ""


class SearchOut(BaseModel):
    items: list[SearchHitOut]


def _require(cognition: Any) -> Any:
    if cognition is None or cognition.knowledge is None:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "知识库未启用：需要在 .env 配置 EMBEDDING_BASE_URL / EMBEDDING_MODEL",
        )
    return cognition.knowledge


def _scopes(cognition: Any, user_id: str) -> tuple[str, ...]:
    """用户私有 + 公开。`public` 必须显式并进来（引擎只看传入的 scopes）。"""
    return (user_id, PUBLIC_SCOPE) if user_id != PUBLIC_SCOPE else (PUBLIC_SCOPE,)


@router.get("/knowledge/corpora")
async def list_corpora(cognition: CognitionDep, user_id: UserDep) -> CorporaOut:
    knowledge = _require(cognition)
    rows = await knowledge.corpora(scopes=_scopes(cognition, user_id))
    return CorporaOut(items=[CorpusOut(**row) for row in rows])


@router.post("/knowledge/ingest", status_code=status.HTTP_201_CREATED)
async def ingest(body: IngestBody, cognition: CognitionDep, user_id: UserDep) -> IngestOut:
    knowledge = _require(cognition)
    scope = PUBLIC_SCOPE if body.public else user_id
    chunks = await knowledge.ingest(
        Document(
            document_id=body.document_id,
            text=body.text,
            corpus=body.corpus,
            version=body.version,
            scope=scope,
        ),
        chunk_size=body.chunk_size,
    )
    return IngestOut(document_id=body.document_id, chunks=chunks)


@router.get("/knowledge/search")
async def search(
    cognition: CognitionDep,
    user_id: UserDep,
    q: str = Query(min_length=1),
    corpus: str | None = Query(default=None),
    top_k: int = Query(default=5, ge=1, le=50),
) -> SearchOut:
    _require(cognition)
    # 走 `Cognition.retrieve`（三源融合 + 来源加权）；**`Knowledge` 没有 search 门面**，
    # 它只有 vector_search / keyword_search 两条底层检索 —— 那要调用方自己做融合。
    bundle = await cognition.retrieve(
        q,
        top_k=top_k,
        scopes=_scopes(cognition, user_id),
        corpora=None if corpus is None else (corpus,),
        # 管理界面的「试跑」不该被门控拦住（用户明确想查）
        use_gate=False,
    )
    return SearchOut(
        items=[
            SearchHitOut(
                content=ref.content,
                source_id=ref.source_id,
                score=float(ref.score),
                locator=ref.locator or "",
            )
            for ref in bundle.knowledge
        ]
    )


@router.delete("/knowledge/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(document_id: str, cognition: CognitionDep, user_id: UserDep) -> None:
    knowledge = _require(cognition)
    deleted = await knowledge.delete_document(document_id, scopes=_scopes(cognition, user_id))
    if deleted == 0:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"document not found: {document_id}")


__all__ = ["router"]
