"""动态记忆包：Semantic / Episodic / gate / conflict / consolidation / 维护契约。

外部保持 `from sec.cognition import Memory` 可用（cognition/__init__ 再导出）。
"""

from __future__ import annotations

from sec.cognition.memory.api import Memory
from sec.cognition.memory.consolidation import ConsolidationEntry, ConsolidationResult
from sec.cognition.memory.episodic import EpisodicHit, EpisodicRecord, EpisodicStore
from sec.cognition.memory.gate import MemoryGate, MemoryGateDecision, WriteGateDecision
from sec.cognition.memory.maintenance import (
    MaintenanceResult,
    MaintenanceTurnResult,
    MemoryMaintenanceError,
)
from sec.cognition.memory.semantic import (
    Confidence,
    MemoryEntry,
    MemoryHit,
    MemorySource,
    SemanticStore,
)

__all__ = [
    "Memory",
    "MaintenanceResult",
    "MaintenanceTurnResult",
    "MemoryMaintenanceError",
    "SemanticStore",
    "MemoryEntry",
    "MemoryHit",
    "MemorySource",
    "Confidence",
    "EpisodicStore",
    "EpisodicRecord",
    "EpisodicHit",
    "MemoryGate",
    "MemoryGateDecision",
    "WriteGateDecision",
    "ConsolidationResult",
    "ConsolidationEntry",
]
