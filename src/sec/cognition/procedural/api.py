"""Procedural 门面：规则 / 偏好 / 技能的选择、加载与维护入口。"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import replace
from typing import TYPE_CHECKING

from sec.cognition.block import (
    ProceduralBlock,
)
from sec.cognition.procedural.contract import (
    ProceduralContext,
    ProceduralSnapshot,
    ProceduralSource,
)
from sec.cognition.procedural.maintenance import (
    ProceduralMaintainer,
    ProceduralMaintenanceResult,
    ProceduralTarget,
)
from sec.cognition.procedural.repository import _repository_revision, _source_repository
from sec.cognition.procedural.skills import Skill, SkillSource
from sec.exceptions.errors import ProceduralError
from sec.llm.base import ModelProvider
from sec.messages.message import Message
from sec.session.session import Session
from sec.storage.repo_store import RepoStore
from sec.storage.session_store import SessionStore

if TYPE_CHECKING:
    from sec.runtime.context import TokenEstimator


class Procedural:
    """行为资源门面；独立预算超限时报错，不截断规则或技能。

    Usage:
        procedural = Procedural(
            sources=[
                UserProfile("~/.sec-memory/USER.md", user_id="alice"),
                ExecutionRules("rules/exec.md", workspace=workspace),
            ],
            skills=SkillSource(repository=repo),
        )
        snapshot = await procedural.load(
            ProceduralContext(user_id="alice", workspace=workspace)
        )
        system_block = snapshot.render()   # 注入 system prompt 的文本
    """

    def __init__(
        self,
        sources: Sequence[ProceduralSource] = (),
        *,
        skills: SkillSource | None = None,
        token_budget: int = 4096,
        estimator: TokenEstimator | None = None,
    ) -> None:
        if token_budget < 1:
            raise ValueError("procedural token_budget must be positive")
        self._sources = tuple(sources)
        self._skills = skills
        self._budget = token_budget
        if estimator is None:
            # 延迟 import：`TokenEstimator` 的标准实现在 runtime（更上层）。
            # 模块级 import 会形成 cognition(L4) → runtime(L5) 的层级倒挂。
            from sec.runtime.context import CharCountEstimator

            estimator = CharCountEstimator()
        self._estimator = estimator
        assert self._estimator is not None

    @property
    def skills(self) -> SkillSource | None:
        """技能来源（供 `make_skill_tool` 构造按需加载工具；未配置时为 None）。"""
        return self._skills

    async def load(self, context: ProceduralContext) -> ProceduralSnapshot:
        if self._skills is not None:
            self._skills.validate_context(context)
        # 仓库 revision 在本 turn 内钉住（所有 source 看到同一快照，防并发发布撕裂）
        repositories: dict[str, RepoStore] = {}
        for source in self._sources:
            repository = _source_repository(source, context)
            if repository is not None:
                repositories[str(repository.path)] = repository
        if self._skills is not None and self._skills._repository is not None:
            repositories[str(self._skills._repository.path)] = self._skills._repository
        revisions: list[tuple[str, str]] = []
        for key, repository in repositories.items():
            revision = await asyncio.to_thread(lambda item=repository: item.revision)
            revisions.append((key, revision))
        pinned_context = replace(context, _repository_revisions=tuple(revisions))
        blocks: list[ProceduralBlock] = []
        # UserProfile、ExecutionRules 都通过这里加载
        for source in self._sources:
            blocks.extend(await source.load(pinned_context))
        if context.selected_skills and self._skills is None:
            raise ProceduralError("selected skills require a SkillSource")
        # SkillSource 单独处理技能选择；目录与正文共享同一 catalog/revision
        skills: tuple[Skill, ...] = ()
        if self._skills is not None:
            self._skills.validate_context(pinned_context)
            skill_revision = (
                _repository_revision(self._skills._repository, pinned_context)
                if self._skills._repository is not None
                else None
            )
            skill_blocks, skills = await asyncio.to_thread(
                self._skills._load_snapshot,
                tuple(dict.fromkeys(context.selected_skills)),
                skill_revision,
            )
            blocks.extend(skill_blocks)
        snapshot = ProceduralSnapshot(blocks=tuple(blocks), skills=skills)
        rendered = snapshot.render()
        if rendered:
            estimated = self._estimator.estimate_tokens([Message.system(rendered)])
            if estimated > self._budget:
                raise ProceduralError(
                    f"procedural context exceeds token budget: {estimated} > {self._budget}"
                )
        return snapshot


class ProceduralStore:
    """程序记忆统一门面（加载 + 维护），维护可选。

    Usage:
        store = ProceduralStore(
            sources=[UserProfile("profiles/USER.md", user_id="alice", repository=repo)],
            skills=SkillSource(repository=repo),
            repository=repo, provider=provider,             # 维护三件套（可选）
            targets=[ProceduralTarget("preferences", "user_preference", "profiles/USER.md")],
        )
        snapshot = await store.load(context)                  # 读：每次读最新
        result = await store.maintain(session, store_, context=context)  # 写

    动态加载：load/discover 每次读最新文件/仓库 HEAD，不缓存；用户手动增减技能或
    变更 USER.md 后，下一次 load 自动看到最新版本，无需重新声明实例。
    """

    def __init__(
        self,
        sources: Sequence[ProceduralSource] = (),
        *,
        skills: SkillSource | None = None,
        repository: RepoStore | None = None,
        provider: ModelProvider | None = None,
        targets: Sequence[ProceduralTarget] = (),
        maintainer: ProceduralMaintainer | None = None,
        token_budget: int = 4096,
        estimator: TokenEstimator | None = None,
    ) -> None:
        self._procedural = Procedural(
            sources, skills=skills, token_budget=token_budget, estimator=estimator
        )
        if maintainer is not None:
            self._maintainer = maintainer
        elif repository is not None or provider is not None or targets:
            if repository is None or provider is None or not targets:
                raise ValueError("procedural maintenance requires repository + provider + targets")
            self._maintainer = ProceduralMaintainer(repository, provider, targets, skills=skills)
        else:
            self._maintainer = None

    async def load(self, context: ProceduralContext) -> ProceduralSnapshot:
        """加载（读）：每次读最新文件/仓库 HEAD，不缓存。"""
        return await self._procedural.load(context)

    @property
    def procedural(self) -> Procedural:
        """底层加载门面（供 runner 每 turn 加载）。"""
        return self._procedural

    @property
    def maintainer(self) -> ProceduralMaintainer | None:
        """底层维护器（维护可选时为 None）。"""
        return self._maintainer

    async def maintain(
        self,
        session: Session,
        store: SessionStore,
        *,
        context: ProceduralContext,
    ) -> ProceduralMaintenanceResult:
        """维护（写）：提取变更 → 校验 → Git 发布 → 进度确认。"""
        if self._maintainer is None:
            raise ProceduralError("procedural maintenance requires repository + provider + targets")
        return await self._maintainer.maintain(session, store, context=context)
