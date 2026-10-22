"""打包工作区知识在运行时所需的组件，供 Harness 与 trace_loop 统一注入。"""

from __future__ import annotations

from dataclasses import dataclass

from sec.knowledge.gate import KnowledgeGate
from sec.knowledge.retrieval import KnowledgeRetriever


@dataclass(frozen=True)
class KnowledgeRuntime:
    """组合 gate 与 retriever（读路径）。"""

    gate: KnowledgeGate | None = None
    retriever: KnowledgeRetriever | None = None

    @property
    def has_retrieval(self) -> bool:
        return self.gate is not None and self.retriever is not None
