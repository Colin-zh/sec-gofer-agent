"""Selection：一次运行的适用范围（谁、哪个 workspace、选哪些技能）。

`ProceduralContext` 是 procedural 的**唯一输入**；它不含执行状态。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from sec.cognition.block import (
    ProceduralBlock,
)


@dataclass(frozen=True, slots=True)
class ProceduralContext:
    """调用方指定的适用范围；相对相关路径以 workspace 为基准。"""

    user_id: str | None = None
    workspace: Path | None = None
    related_paths: tuple[Path, ...] = ()
    selected_skills: tuple[str, ...] = ()
    _repository_revisions: tuple[tuple[str, str], ...] = field(
        default=(), repr=False, compare=False
    )


class ProceduralSource(Protocol):
    """加载当前范围适用的行为规则，不依赖事实记忆检索 gate。"""

    async def load(self, context: ProceduralContext) -> tuple[ProceduralBlock, ...]: ...
