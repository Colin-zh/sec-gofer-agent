"""知识库数据模型：文档 / 块 / 检索命中。

全部是纯数据（`frozen`），不含存储与索引逻辑。
"""

from __future__ import annotations

from dataclasses import dataclass

from sec.cognition.evidence import EvidenceRef


@dataclass(frozen=True, slots=True)
class Document:
    """ingest 的输入文档。"""

    document_id: str
    text: str
    version: str = "v1"
    corpus: str = "default"
    scope: str = "default"
    authority: str = "project_policy"


@dataclass(frozen=True, slots=True)
class KnowledgeChunk:
    """知识块（检索单位）。"""

    text: str
    document_id: str
    document_version: str = "v1"
    corpus: str = "default"
    scope: str = "default"
    locator: str = ""
    authority: str = "project_policy"
    content_hash: str = ""
    valid_until: float | None = None


@dataclass(frozen=True, slots=True)
class KnowledgeHit:
    """检索命中的知识块。"""

    id: str
    chunk: KnowledgeChunk
    score: float

    def to_ref(self) -> EvidenceRef:
        """转统一证据引用（source_kind=knowledge）。"""
        return EvidenceRef(
            source_kind="knowledge",
            source_id=self.id,
            content=self.chunk.text,
            score=self.score,
            source_version=self.chunk.document_version,
            locator=self.chunk.locator,
        )
