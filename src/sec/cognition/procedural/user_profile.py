"""用户偏好（USER.md）：每次运行注入 system prompt 的默认值。

`UserProfile` 是「单文件 source」：整篇读进上下文，受 `user_id` 约束。
和 `ExecutionRules` 的区别：偏好是**可覆盖的默认值**，规则是**必须遵守的**。
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from sec.cognition.block import (
    ProceduralBlock,
    _read_block,
    _read_repository_block,
    _repository_path,
    validate_repository_scope,
)
from sec.cognition.procedural.contract import ProceduralContext
from sec.cognition.procedural.repository import RepositoryResolver, _load_revision
from sec.storage.repo_store import RepoStore


class UserProfile(RepositoryResolver):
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
