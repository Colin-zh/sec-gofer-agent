"""Cognition 门面：事实记忆 + 知识 + 程序记忆的统一入口。

三个组件平级、互不依赖，只有这一层知道怎么把它们组合起来：

```
cognition/
├── api.py          ← 本文件：组合 + 跨源融合检索（唯一知道三者关系的地方）
├── memory/         ← 事实记忆（semantic + episodic）：写、冲突、维护
├── knowledge/      ← 外部语料：摄入、版本、归档
└── procedural/     ← 程序记忆：技能 / 用户画像 / 执行规则
```

对应 CoALA 的记忆划分：Working（在 `runtime/context.py`）、Episodic / Semantic
（`memory/`）、Procedural（`procedural/`）、External knowledge（`knowledge/`）。
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from sec.cognition.evidence import (
    DEFAULT_SOURCE_WEIGHTS,
    EvidenceBundle,
    rerank_by_source,
    to_bundle,
)
from sec.cognition.knowledge import Knowledge
from sec.cognition.memory.api import MaintenanceResult, Memory
from sec.cognition.memory.consolidation import ConsolidationResult
from sec.cognition.procedural import (
    Procedural,
    ProceduralContext,
    ProceduralSnapshot,
    ProceduralStore,
    SkillSource,
)
from sec.llm.base import ModelProvider
from sec.llm.embedding import Embedder
from sec.messages.message import AnyMessage
from sec.retrieval import Retriever, SearchFilters
from sec.session.session import Session
from sec.storage.engine import Database
from sec.storage.session_store import SessionStore


class Cognition:
    """认知门面：把「事实记忆 + 知识 + 程序记忆」当一个整体用。

    Usage:
        cognition = Cognition.build(
            embedder, db, provider,
            knowledge=Knowledge(create_vector_store(embedder, db, KnowledgeRow), db),
            skills=SkillSource(directories=[Path("./skills")]),
        )
        bundle = await cognition.retrieve("发布前要做什么", scopes=("alice",))
        await cognition.remember([Message.user("我喜欢简洁")], scope="alice")
        snapshot = await cognition.procedural.load(ProceduralContext())
    """

    def __init__(
        self,
        *,
        memory: Memory | None = None,
        knowledge: Knowledge | None = None,
        procedural: Procedural | ProceduralStore | None = None,
        source_weights: dict[str, float] | None = None,
    ) -> None:
        """三源任意组合；**`procedural` 与检索正交**。

        | memory | knowledge | `can_retrieve` | 能力 |
        | --- | --- | --- | --- |
        | ✅ | ✅ | `True` | 事实记忆 + 知识库（完整） |
        | ✅ | ❌ | `True` | 只有事实记忆 |
        | ❌ | ✅ | `True` | 只有知识库（无门控，`use_gate` 被忽略） |
        | ❌ | ❌ | `False` | 不检索；若同时传了 `procedural` 就是纯技能场景 |

        `procedural` 不在表里，因为它**不影响 `can_retrieve`**——它不参与检索，
        只决定每 turn 往 system prompt 注入什么。所以上表四行都可以再叠加 procedural。

        `Cognition()`（三个都不传）也是合法的：`can_retrieve=False`、`procedural=None`，
        此时 `retrieve()` 恒返回 `empty`，`remember()` / `clear()` / `maintain()` 抛错。
        """
        self._memory = memory
        self._knowledge = knowledge
        # 两者都接受：`Procedural` 只管加载，`ProceduralStore` 额外带维护器。
        # 不在这里转换——runner 需要原对象的 `.maintainer`。
        self._procedural = procedural
        sources: list[Any] = [*(memory.sources if memory is not None else ())]
        if knowledge is not None:
            sources.append(knowledge)
        # BM25 索引只用一个实例：优先 memory 的（它和 semantic/episodic 共用），
        # 否则用 knowledge 自建的。两者操作的是同一张 keyword_fts 表。
        if memory is not None:
            keyword_index: Any = memory.keyword_index
        elif knowledge is not None:
            keyword_index = knowledge.keyword_index
        else:
            keyword_index = None
        # 三源共用同一个 BM25 实例：写入（ingest）与检索（Retriever）看到同一份状态
        if memory is not None and knowledge is not None:
            knowledge.attach_keyword_index(keyword_index)
        self._retriever = Retriever.hybrid(sources, keyword_index=keyword_index)
        self._source_weights = dict(DEFAULT_SOURCE_WEIGHTS)
        if source_weights:
            self._source_weights.update(source_weights)

    @classmethod
    def build(
        cls,
        embedder: Embedder,
        db: Database,
        provider: ModelProvider,
        *,
        backend: str | None = None,
        knowledge: Knowledge | None = None,
        procedural: Procedural | ProceduralStore | None = None,
        skills: str | Path | SkillSource | None = None,
        source_weights: dict[str, float] | None = None,
    ) -> Cognition:
        """便捷构造：内部建 `Memory`；给了 `skills` 就顺手建 `Procedural`。"""
        memory = Memory(embedder, db, provider, backend=backend)
        if procedural is None and skills is not None:
            procedural = Procedural(skills=as_skill_source(skills))
        return cls(
            memory=memory,
            knowledge=knowledge,
            procedural=procedural,
            source_weights=source_weights,
        )

    @classmethod
    def attach_procedural(
        cls,
        cognition: Cognition | None,
        procedural: Procedural | ProceduralStore | None,
    ) -> Cognition | None:
        """把 procedural 挂到 cognition 上（`Agent(skills=...)` 的合成点）。

        - 已有 procedural → 不改（显式优先）
        - cognition 为 None → 新建一个只有 procedural 的（纯技能场景）
        - 否则重建一个带 procedural 的（保留 memory / knowledge）
        """
        if procedural is None:
            return cognition
        if cognition is None:
            return cls(procedural=procedural)
        if cognition.procedural is not None:
            return cognition
        return cls(
            memory=cognition.memory,
            knowledge=cognition.knowledge,
            procedural=procedural,
            source_weights=dict(cognition._source_weights),
        )

    # ---- 子组件（只读） ----

    @property
    def can_retrieve(self) -> bool:
        """有没有可检索的源（memory / knowledge）。

        纯技能场景（`Cognition(procedural=...)`）为 `False`——这种实例只承载
        程序记忆（每 turn 全量注入 prompt），`retrieve()` 永远返回 `empty`。
        调用方据此决定要不要发检索轨迹事件，而不是靠「retrieve 返回空」去猜。
        """
        return bool(self._retriever.sources)

    @property
    def memory(self) -> Memory | None:
        return self._memory

    @property
    def knowledge(self) -> Knowledge | None:
        return self._knowledge

    @property
    def procedural(self) -> Procedural | ProceduralStore | None:
        """程序记忆门面（`load`；`ProceduralStore` 还带 `maintainer`）。"""
        return self._procedural

    @property
    def skills(self) -> SkillSource | None:
        """技能来源（`make_skill_tool` 需要它）。"""
        if self._procedural is None:
            return None
        if isinstance(self._procedural, Procedural):
            return self._procedural.skills
        return self._procedural.procedural.skills

    @property
    def database(self) -> Database | None:
        if self._memory is not None:
            return self._memory.database
        return getattr(self._knowledge, "_db", None)

    # ---- 读：门控 + 跨源融合 ----

    async def decide(self, query: str, *, context: Sequence[AnyMessage] = ()) -> Any:  # noqa: ANN401 — MemoryGateDecision | None
        """门控判断「要不要检索」。`None` = 没有可用的 gate（只有知识库）。

        **抽出来是为了让调用方先判再搜**：门控本身要调一次 LLM，
        如果和检索包在同一个 span 里，`retrieve` 的耗时就包含了判定时间，
        trace 上看起来像「先检索才发现不该检索」。
        """
        gate = self._memory.gate if self._memory is not None else None
        if gate is None:
            return None
        return await gate.decide(query, context=context)

    async def retrieve(
        self,
        query: str,
        top_k: int = 5,
        *,
        scopes: tuple[str, ...],
        corpora: tuple[str, ...] | None = None,
        use_gate: bool = True,
        context: Sequence[AnyMessage] = (),
    ) -> EvidenceBundle:
        """一次检索三源（事实记忆 + 情景片段 + 知识），融合后按来源加权。

        `scopes` 必填：多租户下 `None` 等价「查所有用户」，是最危险的默认值。

        `use_gate=False` 跳过门控直接检索——教程/测试要确定性，或调用方
        已经确定要查（比如用户点了「搜索历史」）。
        """
        _validate_filters(scopes, corpora)
        if not self._retriever.sources:
            return EvidenceBundle(status="empty")
        # 门控属于事实记忆；没有 memory 时（只有知识库/技能）直接查
        decision = await self.decide(query, context=context) if use_gate else None
        if decision is not None and not decision.retrieve:
            return EvidenceBundle(status="empty")
        search_query = decision.query if decision is not None else query
        filters = SearchFilters(scopes=scopes, corpora=corpora)
        # 有知识库时并入 `public`：BM25 是**跨源共享分支**（一张 keyword_fts 表
        # 一次查），不经过 Knowledge.keyword_search 的包装；不在这里并入，
        # scope=public 的知识在 BM25 路永远查不到（只能靠向量路，少一路分）。
        if self._knowledge is not None:
            filters = Knowledge.with_public(filters)
        # 候选翻倍：给来源加权留出重排空间（避免 top_k 截断后无法翻盘）
        hits = await self._retriever.retrieve(search_query, top_k=top_k * 2, filters=filters)
        if not hits:
            return EvidenceBundle(status="empty")
        return to_bundle(rerank_by_source(hits, self._source_weights)[:top_k])

    def _facts(self) -> Memory:
        """事实记忆（写/维护必须要有）。缺了直接报错，不静默 no-op。"""
        if self._memory is None:
            raise ValueError(
                "this Cognition has no memory component: construct it with "
                "Cognition(memory=Memory(...)) to use remember/clear/maintain"
            )
        return self._memory

    # ---- 写 / 维护：转发事实记忆 ----

    async def remember(self, messages: list[AnyMessage], *, scope: str) -> ConsolidationResult:
        """从对话提取事实写入（门控 + 冲突解决在 `Memory` 内部）。"""
        return await self._facts().remember(messages, scope=scope)

    async def clear(self, *, scopes: tuple[str, ...]) -> int:
        """清空指定 scope 的事实记忆（测试隔离 / 用户注销）。"""
        return await self._facts().clear(scopes=scopes)

    def validate_maintenance(self, store: SessionStore, scope: str) -> None:
        self._facts().validate_maintenance(store, scope)

    async def maintain(
        self,
        session: Session,
        store: SessionStore,
        *,
        scope: str,
        max_turns: int | None = None,
    ) -> MaintenanceResult:
        """从会话树提取事实 + 情景片段（逐 turn 原子提交）。

        `max_turns`：单次最多补几个 turn（积压时按批处理，见 `Memory.maintain`）。
        """
        return await self._facts().maintain(session, store, scope=scope, max_turns=max_turns)

    # ---- 程序记忆 ----

    async def load_procedural(self, context: ProceduralContext | None = None) -> ProceduralSnapshot:
        """加载本 turn 的行为资源（规则 + 偏好 + 选中技能正文 + 技能目录）。"""
        if self._procedural is None:
            return ProceduralSnapshot()
        return await self._procedural.load(context or ProceduralContext())


def as_skill_source(skills: str | Path | SkillSource) -> SkillSource:
    """把「目录路径」或 `SkillSource` 统一成 `SkillSource`。"""
    if isinstance(skills, SkillSource):
        return skills
    return SkillSource(directories=[Path(skills)])


def _validate_filters(scopes: tuple[str, ...], corpora: tuple[str, ...] | None) -> None:
    if not scopes:
        raise ValueError("memory scopes must not be empty")
    if any(not s.strip() for s in scopes):
        raise ValueError("memory scopes must be nonempty strings")
    if corpora is not None:
        if not corpora:
            raise ValueError("memory corpora must not be empty")
        if any(not c.strip() for c in corpora):
            raise ValueError("memory corpora must be nonempty strings")
