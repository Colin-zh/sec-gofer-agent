"""Sources：用户偏好（USER.md）与执行规则（rules/*.md）的加载。

含仓库解析（固定仓库 vs 按 `user_id` 的 `repo_factory`）与 LRU 缓存。
"""

from __future__ import annotations

import asyncio
import threading
from collections import OrderedDict
from collections.abc import Callable, Sequence
from pathlib import Path

from sec.cognition.block import (
    ProceduralBlock,
    _read_block,
    _read_repository_block,
    _repository_path,
    validate_repository_scope,
)
from sec.cognition.procedural.selection import ProceduralContext
from sec.exceptions.errors import ProceduralError
from sec.storage.repo_store import RepoStore


class _RepositoryResolver:
    """仓库解析：`repository`（固定）与 `repo_factory`（按 `context.user_id`）二选一。

    - 固定：平台仓库（`PLATFORM_SCOPE`，全员共享）或单用户部署
    - 工厂：每用户一个仓库（`ScopedRepoStore`），构造时不知道用户，`load` 时解析
    """

    _repository: RepoStore | None
    _repo_factory: Callable[[str], RepoStore] | None

    def repository_for(self, context: ProceduralContext) -> RepoStore | None:
        """本次运行该用的仓库（工厂模式下按 `user_id` 解析）。"""
        if self._repo_factory is None:
            return self._repository
        user_id = context.user_id
        if user_id is None or not user_id.strip():
            raise ProceduralError("repo_factory requires a nonempty run user_id")
        return self._repo_factory(user_id)


def _source_repository(source: object, context: ProceduralContext) -> RepoStore | None:
    """解析任意 source 的仓库；不支持仓库的来源返回 None。

    `ProceduralSource` 是 Protocol，不能强加 `repository_for`（会破坏第三方实现），
    因此用鸭子类型探测。
    """
    resolver = getattr(source, "repository_for", None)
    if not callable(resolver):
        return None
    repository = resolver(context)
    return repository if isinstance(repository, RepoStore) else None


def _repository_revision(repository: RepoStore, context: ProceduralContext) -> str:
    revisions = dict(context._repository_revisions)
    revision = revisions.get(str(repository.path))
    if revision is None:
        raise ProceduralError("repository-backed context has no pinned revision")
    return revision


async def _load_revision(repository: RepoStore, context: ProceduralContext) -> str:
    if context._repository_revisions:
        return _repository_revision(repository, context)
    return await asyncio.to_thread(lambda: repository.revision)


def _safe_user_segment(user_id: str) -> str:
    """`user_id` 要拼进磁盘路径：拒绝分隔符 / `.` / `..` / 控制字符，防目录穿越。"""
    segment = user_id.strip()
    if (
        not segment
        or segment in {".", ".."}
        or "/" in segment
        or "\\" in segment
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in segment)
    ):
        raise ProceduralError(f"invalid user id for repository path: {user_id!r}")
    return segment


class ScopedRepoStore:
    """按 `user_id` 路由到独立用户仓库（LRU 缓存，避免每请求重建）。

    `RepoStore.__init__` 有开销（`os.walk` + git 命令 + snapshot），不能每请求构造；
    但用户多了以后永久缓存会涨，所以设上限。淘汰只丢**内存引用**——Git 文件仍在磁盘，
    下次用到重新构造（`_validate_repository` 会校验 `owner.json`）。

    Example:
        user_repos = ScopedRepoStore("/data/users", max_cached=128)
        store = ProceduralStore(
            sources=[UserProfile("profiles/USER.md", repo_factory=user_repos)],
            skills=SkillSource(repository=platform_repo),
        )
    """

    def __init__(self, base_path: str | Path, *, max_cached: int = 128) -> None:
        if max_cached < 1:
            raise ValueError("ScopedRepoStore max_cached must be positive")
        self._base = Path(base_path)
        self._max = max_cached
        self._cache: OrderedDict[str, RepoStore] = OrderedDict()
        self._lock = threading.Lock()

    def __call__(self, user_id: str) -> RepoStore:
        """可直接作为 `repo_factory` 传入。"""
        return self.for_user(user_id)

    def for_user(self, user_id: str) -> RepoStore:
        """取该用户的仓库（首次创建并 `initialize=True`，之后 LRU 命中）。"""
        segment = _safe_user_segment(user_id)
        with self._lock:
            cached = self._cache.get(segment)
            if cached is not None:
                self._cache.move_to_end(segment)  # LRU 刷新
                return cached
        # 锁外构造：`RepoStore.__init__` 要跑 os.walk + git 命令（慢），
        # 持锁构造会阻塞所有其他用户。
        repository = RepoStore(self._base / segment, scope=user_id, initialize=True)
        with self._lock:
            existing = self._cache.get(segment)
            if existing is not None:  # 双检：并发首访问时别人可能先建好
                return existing
            self._cache[segment] = repository
            if len(self._cache) > self._max:
                self._cache.popitem(last=False)  # 淘汰最久未用
            return repository

    @property
    def cached(self) -> int:
        """当前缓存条目数（测试/监控用）。"""
        with self._lock:
            return len(self._cache)


class UserProfile(_RepositoryResolver):
    """显式配置 USER.md 路径；可绑定用户，避免跨用户加载。

    With ``repository``, ``path`` is repository-relative (for example
    ``profiles/USER.md``) and only published content is read. A run whose
    ``user_id`` differs from ``repository.scope`` raises ``ProceduralError``; an
    unpublished profile loads nothing. Missing ordinary disk files remain errors.
    """

    def __init__(
        self,
        path: str | Path,
        *,
        user_id: str | None = None,
        repository: RepoStore | None = None,
        repo_factory: Callable[[str], RepoStore] | None = None,
    ) -> None:
        if repository is not None and repo_factory is not None:
            raise ValueError("user profile takes either repository or repo_factory, not both")
        self._repository = repository
        self._repo_factory = repo_factory
        self._relative = ""
        if repository is not None or repo_factory is not None:
            self._relative = _repository_path(path, label="user profile path")
            if user_id is not None and repository is not None and user_id != repository.scope:
                raise ValueError("user profile user_id must match repository scope")
            if repository is not None:
                user_id = repository.scope
            self._path: Path | None = (
                Path(repository.path) / self._relative if repository is not None else None
            )
        else:
            self._path = Path(path).resolve()
        self._user_id = user_id

    async def load(self, context: ProceduralContext) -> tuple[ProceduralBlock, ...]:
        repository = self.repository_for(context)
        validate_repository_scope(repository, context)
        if self._user_id is not None and context.user_id != self._user_id:
            return ()
        if repository is not None:
            return await _read_repository_block(
                repository,
                self._relative,
                "User preferences",
                "user_preference",
                revision=await _load_revision(repository, context),
            )
        assert self._path is not None
        return await _read_block(self._path, "User preferences", "user_preference")


class ExecutionRules(_RepositoryResolver):
    """调用方配置的可信规则；可限制工作区和相关路径子树。

    With ``repository``, ``path`` is repository-relative (for example
    ``rules/<id>.md``) and only published content is read. A run whose ``user_id``
    differs from ``repository.scope`` raises ``ProceduralError`` before workspace
    filtering or reading; an unpublished rule file loads nothing. Missing ordinary
    disk files remain errors.
    """

    def __init__(
        self,
        path: str | Path,
        *,
        workspace: str | Path | None = None,
        applies_to: Sequence[str | Path] = (),
        repository: RepoStore | None = None,
        repo_factory: Callable[[str], RepoStore] | None = None,
    ) -> None:
        if repository is not None and repo_factory is not None:
            raise ValueError("execution rules take either repository or repo_factory, not both")
        self._repository = repository
        self._repo_factory = repo_factory
        self._relative = ""
        if repository is not None or repo_factory is not None:
            self._relative = _repository_path(path, label="execution rules path")
            self._path: Path | None = (
                Path(repository.path) / self._relative if repository is not None else None
            )
        else:
            self._path = Path(path).resolve()
        self._workspace = Path(workspace).resolve() if workspace is not None else None
        if applies_to and self._workspace is None:
            raise ValueError("path-scoped execution rules require a workspace")
        self._applies_to: tuple[Path, ...] = ()
        if self._workspace is not None:
            prefixes = tuple((self._workspace / p).resolve() for p in applies_to)
            if any(not p.is_relative_to(self._workspace) for p in prefixes):
                raise ValueError("execution rule paths must stay within their workspace")
            self._applies_to = prefixes

    def applies(self, context: ProceduralContext) -> bool:
        """Return whether this rule is selected for the run, without reading it.

        Raises ``ProceduralError`` for a repository scope mismatch or when a
        workspace-scoped rule receives no run workspace.
        """
        validate_repository_scope(self.repository_for(context), context)
        if self._workspace is None:
            return True
        if context.workspace is None:
            raise ProceduralError("workspace-scoped execution rules require a run workspace")
        workspace = context.workspace.resolve()
        if not workspace.is_relative_to(self._workspace):
            return False
        if not self._applies_to:
            return True
        paths = tuple((workspace / p).resolve() for p in context.related_paths)
        return any(p.is_relative_to(root) for p in paths for root in self._applies_to)

    async def load(self, context: ProceduralContext) -> tuple[ProceduralBlock, ...]:
        if not self.applies(context):
            return ()
        repository = self.repository_for(context)
        if repository is not None:
            return await _read_repository_block(
                repository,
                self._relative,
                "Execution rules",
                "execution_rule",
                revision=await _load_revision(repository, context),
            )
        assert self._path is not None
        return await _read_block(self._path, "Execution rules", "execution_rule")
