"""执行规则（rules/*.md）：调用方强制的约束，可按工作区 / 路径子树生效。

和 `UserProfile` 的区别：规则**不可被用户请求覆盖**，且支持三级匹配
（工作区 → 路径前缀 → 无限制）。见 [[cognition/procedural/sources]] 的决策 1。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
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
from sec.exceptions.errors import ProceduralError
from sec.storage.repo_store import RepoStore


class ExecutionRules(RepositoryResolver):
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
