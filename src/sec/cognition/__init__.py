"""cognition 包 —— 认知层：事实记忆、知识、程序记忆。

三个组件平级、互不依赖；`Cognition` 是唯一知道如何组合它们的门面
（跨源融合检索 + 转发写入）。
"""

from sec.cognition.api import Cognition, as_skill_source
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
    "Cognition",
    "as_skill_source",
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
