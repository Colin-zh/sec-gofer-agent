"""技能来源：发现（目录 / 仓库 / 显式）、按名加载正文、mtime 指纹缓存。

**为什么 catalog 与 loader 不拆成两个类**：发现阶段（扫描 + 缓存）和读取阶段
（取正文 + 资源）共享同一份 `catalog` 与 pinned revision——拆成两个类会引入
「谁持有 catalog、缓存如何同步」的状态成本。本文件内以方法分组体现两阶段；
无状态的解析原语已提到 `package.py`。
"""

from __future__ import annotations

import asyncio
import os
import threading
from collections.abc import Sequence
from pathlib import Path, PureWindowsPath
from typing import Any

from sec.cognition.block import (
    HasUserId,
    ProceduralBlock,
    _block,
    _file_stamp,
    _read_text,
    _repository_path,
    validate_repository_scope,
)
from sec.cognition.procedural.skills.models import Skill, _CatalogEntry
from sec.cognition.procedural.skills.package import (
    checked_path,
    package_skill,
    parse_metadata,
)
from sec.exceptions.errors import ProceduralError
from sec.storage.repo_store import RepoStore


class SkillSource:
    """发现显式技能及注册目录中的包，不执行辅助资源。

    Package metadata uses a strict frontmatter subset: ``name`` and ``description``
    are required, ``when_to_use`` is optional, and other lowercase keys such as
    ``verification_status`` are validated as scalars but ignored. Each value is a
    plain, single-quoted, JSON-style double-quoted, or literal/folded (``|``/``>``)
    scalar. Duplicate keys, nested YAML, collections, tags, anchors, and other YAML
    features are unsupported. Resource
    reads are limited to 1 MB of UTF-8 text and remain inside the package root.

    With ``repository``, published ``<repository_prefix>/<name>/SKILL.md`` files are
    also packages; the frontmatter name must equal ``<name>``. Each discovery, load,
    or resource read pins one published revision for metadata, body, and resources.
    Names must be unique across explicit, directory, and repository skills. Only
    paths under the declared repository prefix are listed. Call ``validate_context``
    before using a repository-backed catalog for a run; ``Procedural.load`` does so.
    """

    _RESOURCE_SIZE_LIMIT = 1_000_000

    def __init__(
        self,
        skills: Sequence[Skill] = (),
        *,
        directories: Sequence[str | Path] = (),
        repository: RepoStore | None = None,
        repository_prefix: str = "skills",
    ) -> None:
        self._skills = tuple(skills)
        explicit_names = [skill.name for skill in self._skills]
        if len(set(explicit_names)) != len(explicit_names):
            raise ValueError("skill names must be unique")
        self._directories = tuple(Path(directory) for directory in directories)
        self._repository = repository
        self._repository_prefix = _repository_path(
            repository_prefix.removesuffix("/"), label="skill repository prefix"
        )
        # 目录指纹缓存：key = (目录/文件 mtime 指纹, 仓库 revision)
        self._cache_lock = threading.Lock()
        self._cache: tuple[tuple[Any, ...], dict[str, _CatalogEntry], str | None] | None = None

    @property
    def directories(self) -> tuple[Path, ...]:
        """配置的技能目录（只读视图，供序列化 / 诊断用）。"""
        return self._directories

    def _directory_skills(self) -> tuple[Skill, ...]:
        discovered: list[Skill] = []
        for configured in self._directories:
            try:
                root = configured.resolve(strict=True)
            except OSError as exc:
                raise ProceduralError(
                    f"registered skill directory does not exist: {configured}"
                ) from exc
            if not root.is_dir():
                raise ProceduralError(
                    f"registered skill directory is not a directory: {configured}"
                )
            if (root / "SKILL.md").exists() or (root / "SKILL.md").is_symlink():
                discovered.append(package_skill(root, root))
                continue
            try:
                children = sorted(root.iterdir(), key=lambda child: child.name)
            except OSError as exc:
                raise ProceduralError(
                    f"could not list registered skill directory {root}: {exc}"
                ) from exc
            for child in children:
                if not child.is_dir() and not child.is_symlink():
                    continue
                if child.is_symlink():
                    try:
                        resolved_child = child.resolve(strict=True)
                    except OSError as exc:
                        raise ProceduralError(
                            f"could not resolve skill package directory {child}: {exc}"
                        ) from exc
                    if not resolved_child.is_relative_to(root):
                        raise ProceduralError(
                            f"skill package directory escapes registered directory: {child}"
                        )
                try:
                    skill_file = child / "SKILL.md"
                    has_skill_file = skill_file.exists() or skill_file.is_symlink()
                except OSError as exc:
                    raise ProceduralError(
                        f"could not inspect skill package {child}: {exc}"
                    ) from exc
                if has_skill_file:
                    discovered.append(package_skill(child, root))
        return tuple(discovered)

    def _repository_entries(self, revision: str) -> list[_CatalogEntry]:
        repository = self._repository
        if repository is None:
            return []
        prefix = f"{self._repository_prefix}/"
        entries: list[_CatalogEntry] = []
        for path in repository.files(prefix, revision=revision):
            parts = path[len(prefix) :].split("/")
            if len(parts) != 2 or parts[1] != "SKILL.md":
                continue
            package = f"{prefix}{parts[0]}"
            content = repository.read(path, revision=revision)
            skill_file = Path(repository.path) / path
            if content is None:
                raise ProceduralError(f"published skill disappeared: {skill_file}")
            name, description, when_to_use = parse_metadata(content, skill_file)
            if name != parts[0]:
                raise ProceduralError(
                    f"repository skill name {name!r} must match its directory: {skill_file}"
                )
            skill = Skill(
                name, description, skill_file, when_to_use, Path(repository.path) / package
            )
            entries.append(_CatalogEntry(skill, package))
        return entries

    def refresh(self) -> None:
        """丢弃目录指纹缓存，强制下次 `discover()` / `load()` 全量重扫。

        正常不需要：目录或 `SKILL.md` 变化会改 mtime，缓存自动失效。
        用于 mtime 不可靠的场景（网络盘、容器挂载、粗粒度时间戳）。
        对齐 pi 的 `/reload` 与 sleuth 的 `refresh_skills()`。
        """
        with self._cache_lock:
            self._cache = None

    def _stamp(self) -> tuple[Any, ...]:
        """目录结构指纹：目录 mtime + 每个 `SKILL.md` 的 (mtime_ns, size)。

        遍历顺序与 `_directory_skills()` 一致；100 个技能约 0.5ms，
        而全量扫描（读文件 + 解析 frontmatter）约 13ms。
        """
        parts: list[Any] = []
        for configured in self._directories:
            try:
                root = configured.resolve(strict=True)
            except OSError:
                parts.append((str(configured), None))
                continue
            try:
                parts.append((str(root), root.stat().st_mtime_ns))
                has_root_skill = (root / "SKILL.md").exists() or (root / "SKILL.md").is_symlink()
            except OSError:
                parts.append((str(root), "unreadable"))
                continue
            if has_root_skill:
                parts.append((str(root), _file_stamp(root / "SKILL.md")))
                continue
            try:
                # os.scandir 的 DirEntry 自带类型缓存：比 iterdir + is_dir + is_symlink 快约 2 倍
                with os.scandir(root) as entries:
                    children = sorted(entries, key=lambda entry: entry.name)
            except OSError:
                parts.append((str(root), "unreadable"))
                continue
            for entry in children:
                if not entry.is_dir() and not entry.is_symlink():
                    continue
                parts.append((entry.path, _file_stamp(Path(entry.path) / "SKILL.md")))
        return tuple(parts)

    def _catalog(self, revision: str | None = None) -> tuple[dict[str, _CatalogEntry], str | None]:
        if self._repository is not None and revision is None:
            revision = self._repository.revision
        key = (self._stamp(), revision)
        with self._cache_lock:
            cached = self._cache
        if cached is not None and cached[0] == key:
            return cached[1], cached[2]
        all_entries = [
            *(_CatalogEntry(skill) for skill in self._skills),
            *(_CatalogEntry(skill) for skill in self._directory_skills()),
            *(self._repository_entries(revision) if revision is not None else ()),
        ]
        by_name: dict[str, _CatalogEntry] = {}
        for entry in sorted(all_entries, key=lambda item: (item.skill.name, str(item.skill.path))):
            skill = entry.skill
            previous = by_name.get(skill.name)
            if previous is not None:
                sources = sorted((str(previous.skill.path), str(skill.path)))
                raise ProceduralError(
                    f"duplicate skill name {skill.name!r} in registered sources: "
                    f"{sources[0]} and {sources[1]}"
                )
            by_name[skill.name] = entry
        with self._cache_lock:
            self._cache = (key, by_name, revision)
        return by_name, revision

    @staticmethod
    def _skills_of(catalog: dict[str, _CatalogEntry]) -> tuple[Skill, ...]:
        return tuple(catalog[name].skill for name in sorted(catalog))

    def validate_context(self, context: HasUserId) -> None:
        """Reject a run user that does not own the repository-backed catalog."""
        validate_repository_scope(self._repository, context)

    def package_root(self, name: str) -> Path | None:
        """技能的包根目录（第三层资源读取用）；单个 SKILL.md 注册时退回其父目录。"""
        entry = self._catalog()[0].get(name)
        if entry is None:
            return None
        return entry.skill.package_root or entry.skill.path.parent

    def discover(self) -> tuple[Skill, ...]:
        return self._skills_of(self._catalog()[0])

    def _load_entry(
        self, catalog: dict[str, _CatalogEntry], revision: str | None, name: str
    ) -> ProceduralBlock:
        entry = catalog.get(name)
        if entry is None:
            raise ProceduralError(f"unknown skill: {name}")
        skill = entry.skill
        if entry.repository_package is not None:
            assert self._repository is not None and revision is not None
            relative = f"{entry.repository_package}/SKILL.md"
            content = self._repository.read(relative, revision=revision)
            skill_path = Path(self._repository.path) / relative
            if content is None:
                raise ProceduralError(f"published skill disappeared: {skill_path}")
        else:
            root = skill.package_root
            if root is None:
                raise ProceduralError(f"skill has no registered package root: {name}")
            skill_path = checked_path(skill.path, root, label="skill content file")
            content = _read_text(skill_path)
        blocks = _block(content, skill_path, skill.name, "skill")
        if not blocks:
            raise ProceduralError(f"selected skill has empty content: {skill_path}")
        return blocks[0]

    def _load_snapshot(
        self, names: Sequence[str], revision: str | None = None
    ) -> tuple[tuple[ProceduralBlock, ...], tuple[Skill, ...]]:
        catalog, selected_revision = self._catalog(revision)
        blocks = tuple(self._load_entry(catalog, selected_revision, name) for name in names)
        return blocks, self._skills_of(catalog)

    async def load(self, name: str) -> ProceduralBlock:
        blocks, _ = await asyncio.to_thread(self._load_snapshot, (name,))
        return blocks[0]

    def _read_resource(self, name: str, relative_path: str | Path) -> str:
        relative = Path(relative_path)
        windows_relative = PureWindowsPath(str(relative_path))
        if (
            relative.is_absolute()
            or windows_relative.is_absolute()
            or windows_relative.drive
            or ".." in relative.parts
            or ".." in windows_relative.parts
            or not str(relative_path)
        ):
            raise ProceduralError(f"invalid skill resource path: {relative_path}")
        catalog, revision = self._catalog()
        entry = catalog.get(name)
        if entry is None:
            raise ProceduralError(f"unknown skill: {name}")
        if entry.repository_package is not None:
            assert self._repository is not None and revision is not None
            try:
                resource_path = _repository_path(relative, label="skill resource path")
            except ValueError as exc:
                raise ProceduralError(f"invalid skill resource path: {relative_path}") from exc
            text = self._repository.read(
                f"{entry.repository_package}/{resource_path}", revision=revision
            )
            if text is None:
                raise ProceduralError(f"skill resource is not a file: {relative_path}")
            if len(text.encode("utf-8")) > self._RESOURCE_SIZE_LIMIT:
                raise ProceduralError(
                    f"skill resource exceeds {self._RESOURCE_SIZE_LIMIT} byte limit: "
                    f"{relative_path}"
                )
            return text
        root = entry.skill.package_root
        if root is None:
            raise ProceduralError(f"skill has no registered package root: {name}")
        resource = checked_path(root / relative, root, label="skill resource")
        try:
            if not resource.is_file():
                raise ProceduralError(f"skill resource is not a file: {relative_path}")
            content = resource.read_bytes()
            if len(content) > self._RESOURCE_SIZE_LIMIT:
                raise ProceduralError(
                    f"skill resource exceeds {self._RESOURCE_SIZE_LIMIT} byte limit: "
                    f"{relative_path}"
                )
            return content.decode("utf-8")
        except UnicodeError as exc:
            raise ProceduralError(
                f"skill resource is not valid UTF-8 text: {relative_path}"
            ) from exc
        except OSError as exc:
            raise ProceduralError(f"could not read skill resource {relative_path}: {exc}") from exc

    async def read_resource(self, name: str, relative_path: str | Path) -> str:
        return await asyncio.to_thread(self._read_resource, name, relative_path)
