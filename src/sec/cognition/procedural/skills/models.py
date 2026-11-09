"""技能数据模型：技能目录项 + 内部 catalog 条目。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class Skill:
    """技能目录项；资源根目录默认是正文文件的父目录。"""

    name: str
    description: str
    path: Path
    when_to_use: str = ""
    package_root: Path | None = None

    def __post_init__(self) -> None:
        if not self.name.strip() or not self.description.strip():
            raise ValueError("skill name and description must not be empty")
        path = Path(self.path).resolve()
        root = Path(self.package_root).resolve() if self.package_root is not None else path.parent
        object.__setattr__(self, "path", path)
        object.__setattr__(self, "package_root", root)


@dataclass(frozen=True, slots=True)
class _CatalogEntry:
    skill: Skill
    repository_package: str | None = None
