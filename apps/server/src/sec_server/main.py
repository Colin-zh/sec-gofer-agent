"""FastAPI 应用装配。

启动顺序（lifespan）：
    ① Settings / SessionStore
    ② RunManager（依赖 store + settings + agent_factory）
    ③ CORS + 路由 + WS

关闭顺序相反：先 `RunManager` 的 task 全部取消，再关 store —— 否则取消时
`append` 会撞已关闭的连接。
"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import AsyncIterator
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from sec import Agent, SessionStore
from sec.guardrails import Guardrails
from sec.storage import create_store
from sec_server.agent_registry import AgentRegistry
from sec_server.api import agents as agents_api
from sec_server.api import approval_rules, feedback, knowledge, memory, sessions
from sec_server.api import commands as commands_api
from sec_server.api import tools as tools_api
from sec_server.api import traces as traces_api
from sec_server.approvals import ApprovalRuleStore, RememberedApprovalPolicy
from sec_server.config import ServerSettings
from sec_server.mcp_manager import McpManager
from sec_server.runs import RunManager
from sec_server.trace_store import TraceStore
from sec_server.ws import router as ws_router

logger = logging.getLogger(__name__)


def _agent_factory(registry: AgentRegistry):  # noqa: ANN202
    """按 id 从 harness 目录取 `Agent`，找不到回退到内置通用 agent。"""

    def factory(agent_id: str) -> Agent:
        return registry.agent_for(agent_id)

    return factory


async def _build_cognition(settings: ServerSettings, store: Any, provider: Any) -> Any:  # noqa: ANN401
    """建共享的 `Cognition`（记忆 + 知识库）。

    **embedding 是可选的**：没配 `EMBEDDING_*` 时返回 `None`，端点如实报 503。
    假装「有记忆但列表是空的」比报错更坑。
    """
    from sec.cognition.api import Cognition
    from sec.cognition.knowledge.api import Knowledge
    from sec.llm.embedding import OpenAICompatibleEmbedder
    from sec.storage.models import KnowledgeRow
    from sec.storage.vector_store import create_vector_store

    database = store.database
    if database is None:
        return None
    try:
        embedder = OpenAICompatibleEmbedder.from_settings(settings.sdk)
    except Exception:  # noqa: BLE001 — 没配 embedding 就关掉，不是启动失败
        return None
    model_provider = provider or _build_provider(settings.sdk)
    if model_provider is None:
        return None
    try:
        knowledge = Knowledge(create_vector_store(embedder, database, KnowledgeRow), database)
        return Cognition.build(embedder, database, model_provider, knowledge=knowledge)
    except Exception:  # noqa: BLE001
        logger.exception("Cognition 构造失败，记忆/知识端点将返回 503")
        return None


def _build_provider(settings: Any) -> Any:  # noqa: ANN401
    """复用 SDK 的 provider 构造（`runner._build_provider`）。"""
    try:
        from sec.runtime.runner import _build_provider as build

        return build(settings)
    except Exception:  # noqa: BLE001
        return None


async def _ensure_pgvector(database: Any) -> None:
    """PostgreSQL 上确保 `vector` 扩展存在（幂等；SQLite 会抛错被调用方吞掉）。"""
    from sqlalchemy import text

    async with database.session() as session:
        await session.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await session.commit()


def _default_bus_setup(rules: ApprovalRuleStore):  # noqa: ANN202
    """默认挂护栏：写操作要审批，但**已记住的规则直接放行**。

    测试可以用 `bus_setup=` 覆盖（比如换成 `Guardrails()` 裸跑）。
    """

    def setup(bus, user_id: str) -> None:  # noqa: ANN001
        policy = RememberedApprovalPolicy(rules=rules, user_id=user_id)
        Guardrails(policy=policy).register(bus)

    return setup


def create_app(
    *,
    settings: ServerSettings | None = None,
    store: SessionStore | None = None,
    agent_factory=None,  # noqa: ANN001
    provider=None,  # noqa: ANN001
    bus_setup=None,  # noqa: ANN001
    cognition=None,  # noqa: ANN001
) -> FastAPI:
    """工厂函数：测试可以注入 store / provider / agent_factory。"""
    resolved = settings or ServerSettings.from_env()

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.settings = resolved
        app.state.store = store or create_store(resolved.sdk)
        app.state.provider = provider
        # server 自己的表（`feedback` / `approval_rules`）不在 SDK 的惰性建表路径里，
        # 而 `approval_rules.load()` 是**只读**、不会触发建表 → 必须显式建一次。
        if app.state.store.database is not None:
            # `pgvector` 扩展要先于建表存在（`semantic_memories.vector` 用它）。
            # 卷已存在时 initdb 不会重跑，所以这里兜一次；SQLite 上忽略即可。
            with contextlib.suppress(Exception):
                await _ensure_pgvector(app.state.store.database)
            await app.state.store.database.create_tables()
        # 「批准并记住」的规则：内存索引 + 落库（`evaluate()` 同步，只能查内存）
        app.state.approval_rules = ApprovalRuleStore(app.state.store.database)
        await app.state.approval_rules.load()
        # harness 目录：坏 yaml 不阻止启动（`GET /agents` 会如实返回原因）
        app.state.agents = AgentRegistry(resolved.agents_dir, default_id=resolved.default_agent_id)
        # MCP 连接池：连接是显式动作（不自动连，坏 server 会拖慢启动）
        app.state.mcp = McpManager()
        # trace 落库：内存缓冲 + run 结束时 flush（span 在热路径上，不能每条 INSERT）
        app.state.trace_store = TraceStore(app.state.store.database)
        await app.state.trace_store.ensure_tables()
        # 记忆 / 知识库：需要 embedding（没配就让端点返回 503，不假装空）
        # 测试可注入（假 embedder）；生产按 settings 自建，建不出来就是 None
        app.state.cognition = cognition or await _build_cognition(
            resolved, app.state.store, provider
        )
        app.state.runs = RunManager(
            store=app.state.store,
            settings=resolved.sdk,
            agent_factory=agent_factory or _agent_factory(app.state.agents),
            timeout_s=resolved.run_timeout_s,
            provider=provider,
            bus_setup=bus_setup or _default_bus_setup(app.state.approval_rules),
            trace_store=app.state.trace_store,
            cognition=app.state.cognition,
            agents=app.state.agents,
        )
        try:
            yield
        finally:
            # 先关 MCP（stdio 子进程不关会变僵尸），再取消 run，最后关 store
            with contextlib.suppress(Exception):
                await app.state.mcp.aclose()
            runs: RunManager = app.state.runs
            for session_id in list(runs._slots):  # noqa: SLF001 — 关停路径，容忍碰私有
                handle = runs.active(session_id)
                if handle is not None:
                    with contextlib.suppress(Exception):
                        await runs.cancel(handle.run_id)
            database = app.state.store.database
            if database is not None:
                await database.close()

    app = FastAPI(title="sec-server", version="0.1.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(resolved.cors_origins),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(agents_api.router, prefix="/api")
    app.include_router(commands_api.router, prefix="/api")
    app.include_router(tools_api.router, prefix="/api")
    app.include_router(memory.router, prefix="/api")
    app.include_router(knowledge.router, prefix="/api")
    app.include_router(traces_api.router, prefix="/api")
    app.include_router(sessions.router, prefix="/api")
    app.include_router(approval_rules.router, prefix="/api")
    app.include_router(feedback.router, prefix="/api")
    app.include_router(ws_router)

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()
