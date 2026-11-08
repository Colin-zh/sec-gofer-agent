"""知识库包：模型 / 录入 / 发布 / 门面。

外部保持 `from sec.cognition.knowledge import Knowledge, Document` 可用。
"""

from __future__ import annotations

from sec.cognition.knowledge.api import Knowledge
from sec.cognition.knowledge.models import Document, KnowledgeChunk, KnowledgeHit

__all__ = ["Knowledge", "Document", "KnowledgeChunk", "KnowledgeHit"]
