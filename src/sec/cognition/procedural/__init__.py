"""程序记忆包：选择 / 加载 / 维护。

外部保持 `from sec.cognition.procedural import ...` 可用（本包再导出）。
"""

from __future__ import annotations

from sec.cognition.block import PLATFORM_SCOPE, HasUserId, ProceduralBlock, ProceduralCategory
from sec.cognition.procedural.api import Procedural, ProceduralStore
from sec.cognition.procedural.contract import (
    ProceduralContext,
    ProceduralSnapshot,
    ProceduralSource,
)
from sec.cognition.procedural.execution_rules import ExecutionRules
from sec.cognition.procedural.maintenance import (
    ProceduralMaintainer,
    ProceduralMaintenanceError,
    ProceduralMaintenanceResult,
    ProceduralTarget,
    ProceduralTurnResult,
)
from sec.cognition.procedural.repository import ScopedRepoStore, _safe_user_segment
from sec.cognition.procedural.skills import Skill, SkillSource
from sec.cognition.procedural.user_profile import UserProfile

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
