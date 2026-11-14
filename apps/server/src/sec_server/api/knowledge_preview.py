"""知识库预览：按语料库列文档、按文档看分块。

`GET /knowledge/corpora` 只给聚合数字；用户点进一个语料库时要知道
「里面到底是哪几篇、每篇被切成了什么样子」——不然没法判断检索为什么命中/不命中。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel

from sec.cognition.block import PUBLIC_SCOPE
from sec_server.deps import CognitionDep, UserDep

router = APIRouter(tags=["knowledge"])


class DocumentOut(BaseModel):
    document_id: str
    version: str
    corpus: str
    scope: str
    chunks: int
    updated_at: float


class DocumentsOut(BaseModel):
    items: list[DocumentOut]


class ChunkOut(BaseModel):
    id: str
    content: str
    locator: str
    document_version: str
    authority: str
    valid_until: float | None


class ChunksOut(BaseModel):
    document_id: str
    items: list[ChunkOut]


def _require(cognition: Any) -> Any:
    if cognition is None or cognition.knowledge is None:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "知识库未启用：需要在 .env 配置 EMBEDDING_BASE_URL / EMBEDDING_MODEL",
        )
    return cognition.knowledge


def _scopes(user_id: str) -> tuple[str, ...]:
    """用户私有 + 公开。`public` 显式并进来（引擎只看传入的 scopes）。"""
    return (PUBLIC_SCOPE,) if user_id == PUBLIC_SCOPE else (user_id, PUBLIC_SCOPE)


@router.get("/knowledge/documents")
async def list_documents(
    cognition: CognitionDep,
    user_id: UserDep,
    corpus: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
) -> DocumentsOut:
    """某个语料库下的文档（按 `updated_at` 倒序，聚合掉分块）。"""
    knowledge = _require(cognition)
    rows = await knowledge.list_rows(
        scopes=_scopes(user_id),
        corpora=None if corpus is None else (corpus,),
        limit=limit,
    )
    buckets: dict[str, dict[str, Any]] = {}
    for row in rows:
        document_id = str(row.get("document_id") or "")
        if not document_id:
            continue
        bucket = buckets.setdefault(
            document_id,
            {
                "document_id": document_id,
                "version": str(row.get("document_version") or row.get("version") or "v1"),
                "corpus": str(row.get("corpus") or "default"),
                "scope": str(row.get("scope") or "default"),
                "chunks": 0,
                "updated_at": 0.0,
            },
        )
        bucket["chunks"] = int(bucket["chunks"]) + 1
        bucket["updated_at"] = max(
            float(bucket["updated_at"]), float(str(row.get("updated_at") or 0.0))
        )
    return DocumentsOut(
        items=[
            DocumentOut(**item)
            for item in sorted(buckets.values(), key=lambda x: float(x["updated_at"]), reverse=True)
        ]
    )


@router.get("/knowledge/documents/{document_id}/chunks")
async def list_chunks(
    document_id: str,
    cognition: CognitionDep,
    user_id: UserDep,
    limit: int = Query(default=200, ge=1, le=500),
) -> ChunksOut:
    """一个文档的全部分块（按存储顺序 —— 就是原文顺序，切块时是顺序生成的）。"""
    knowledge = _require(cognition)
    rows = await knowledge.list_rows(scopes=_scopes(user_id), document_id=document_id, limit=limit)
    if not rows:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"document not found: {document_id}")
    rows = sorted(rows, key=lambda row: float(str(row.get("updated_at") or 0.0)))
    return ChunksOut(
        document_id=document_id,
        items=[
            ChunkOut(
                id=str(row.get("id") or ""),
                content=str(row.get("content") or ""),
                locator=str(row.get("locator") or ""),
                document_version=str(row.get("document_version") or "v1"),
                authority=str(row.get("authority") or ""),
                valid_until=(
                    None if row.get("valid_until") is None else float(str(row["valid_until"]))
                ),
            )
            for row in rows
        ],
    )


__all__ = ["router"]
