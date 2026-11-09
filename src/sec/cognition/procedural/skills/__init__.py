"""技能包：方法包发现与正文加载。

外部保持 `from sec.cognition.procedural import SkillSource` 可用（procedural 再导出）。
"""

from __future__ import annotations

from sec.cognition.procedural.skills.models import Skill
from sec.cognition.procedural.skills.source import SkillSource

__all__ = ["Skill", "SkillSource"]
