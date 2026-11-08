"""程序记忆包：选择 / 加载 / 维护。

外部保持 `from sec.cognition.procedural import ...` 可用（本包再导出）。
"""

from __future__ import annotations

from sec.cognition.block import PLATFORM_SCOPE, HasUserId, ProceduralBlock, ProceduralCategory
from sec.cognition.procedural.api import Procedural, ProceduralStore
from sec.cognition.procedural.maintenance import (
    ProceduralMaintainer,
    ProceduralMaintenanceError,
    ProceduralMaintenanceResult,
    ProceduralTarget,
    ProceduralTurnResult,
)
from sec.cognition.procedural.selection import ProceduralContext, ProceduralSource
from sec.cognition.procedural.snapshot import ProceduralSnapshot
from sec.cognition.procedural.sources import (
    ExecutionRules,
    ScopedRepoStore,
    UserProfile,
    _safe_user_segment,
)
from sec.cognition.skills import Skill, SkillSource

__all__ = [
    "PLATFORM_SCOPE",
    "HasUserId",
    "ProceduralBlock",
    "ProceduralCategory",
    "Procedural",
    "ProceduralStore",
    "ProceduralContext",
    "ProceduralSource",
    "ProceduralSnapshot",
    "UserProfile",
    "ExecutionRules",
    "ScopedRepoStore",
    "Skill",
    "SkillSource",
    "ProceduralMaintainer",
    "ProceduralTarget",
    "ProceduralTurnResult",
    "ProceduralMaintenanceResult",
    "ProceduralMaintenanceError",
    "_safe_user_segment",  # 供测试/平台路径校验复用
]
