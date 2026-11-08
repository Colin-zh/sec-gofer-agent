"""memory 包 —— 事实记忆、静态知识与文件型行为资源。

事实检索/写入门面 + 行为资源发现/加载门面。
"""

from sec.cognition.evidence import EvidenceBundle, EvidenceRef
from sec.cognition.knowledge import Document, Knowledge, KnowledgeChunk, KnowledgeHit
from sec.cognition.memory.api import (
    MaintenanceResult,
    MaintenanceTurnResult,
    Memory,
    MemoryMaintenanceError,
)
from sec.cognition.memory.conflict import ConflictResolution, ConflictResolver
from sec.cognition.memory.consolidation import (
    ConsolidationEntry,
    ConsolidationResult,
    MemoryConsolidator,
)
from sec.cognition.memory.episodic import EpisodicHit, EpisodicRecord, EpisodicStore
from sec.cognition.memory.gate import MemoryGate, MemoryGateDecision, WriteGateDecision
from sec.cognition.memory.semantic import (
    Confidence,
    MemoryEntry,
    MemoryHit,
    MemorySource,
    SemanticStore,
    SemanticType,
)
from sec.cognition.procedural import (
    PLATFORM_SCOPE,
    ExecutionRules,
    Procedural,
    ProceduralBlock,
    ProceduralCategory,
    ProceduralContext,
    ProceduralMaintainer,
    ProceduralMaintenanceError,
    ProceduralMaintenanceResult,
    ProceduralSnapshot,
    ProceduralSource,
    ProceduralStore,
    ProceduralTarget,
    ProceduralTurnResult,
    ScopedRepoStore,
    Skill,
    SkillSource,
    UserProfile,
)
from sec.storage.repo_store import RepoStore

__all__ = [
    "Memory",
    "MaintenanceResult",
    "MaintenanceTurnResult",
    "MemoryMaintenanceError",
    "SemanticStore",
    "EpisodicStore",
    "MemoryGate",
    "ConflictResolver",
    "MemoryConsolidator",
    "Knowledge",
    "KnowledgeChunk",
    "KnowledgeHit",
    "Document",
    "Procedural",
    "ProceduralBlock",
    "ProceduralCategory",
    "ProceduralContext",
    "ProceduralSnapshot",
    "ProceduralSource",
    "ProceduralStore",
    "UserProfile",
    "ExecutionRules",
    "Skill",
    "SkillSource",
    "PLATFORM_SCOPE",
    "ScopedRepoStore",
    "RepoStore",
    "ProceduralMaintainer",
    "ProceduralTarget",
    "ProceduralTurnResult",
    "ProceduralMaintenanceResult",
    "ProceduralMaintenanceError",
    "MemoryEntry",
    "MemoryHit",
    "EpisodicRecord",
    "EpisodicHit",
    "MemoryGateDecision",
    "WriteGateDecision",
    "ConflictResolution",
    "ConsolidationEntry",
    "ConsolidationResult",
    "EvidenceBundle",
    "EvidenceRef",
    "MemorySource",
    "SemanticType",
    "Confidence",
]
