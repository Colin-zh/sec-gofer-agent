"""仓库解析与用户仓库路由（procedural 两个 source 的共享底座）。

`UserProfile` / `ExecutionRules` 都可能绑定 Git 仓库：
- 固定仓库：平台仓库（`PLATFORM_SCOPE`）或单用户部署
- 工厂：每用户一个仓库（`ScopedRepoStore`），构造时不知道用户，`load` 时解析
"""

from __future__ import annotations

import asyncio
import threading
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path

from sec.cognition.procedural.contract import ProceduralContext
from sec.exceptions.errors import ProceduralError
from sec.storage.repo_store import RepoStore


class RepositoryResolver:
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
