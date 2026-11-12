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
from collections.abc import AsyncIterator
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sec_server.api import approval_rules, feedback, sessions
from sec_server.approvals import ApprovalRuleStore, RememberedApprovalPolicy
from sec_server.config import ServerSettings
from sec_server.runs import RunManager
from sec_server.ws import router as ws_router

from sec import Agent, SessionStore
from sec.guardrails import Guardrails
from sec.storage import create_store


def _default_agent_factory(settings: ServerSettings):  # noqa: ANN202
    """P0：内置一个通用 agent。

    P2 换成 `harness.load_all(settings.agents_dir)` 按 id 取；接口不变。
    """

    def factory(agent_id: str) -> Agent:
        return Agent(
            name=agent_id or settings.default_agent_id,
            instructions="你是乐于助人的助手。需要时使用工具，最后用一句话总结结论。",
        )

    return factory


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
        app.state.runs = RunManager(
            store=app.state.store,
            settings=resolved.sdk,
            agent_factory=agent_factory or _default_agent_factory(resolved),
            timeout_s=resolved.run_timeout_s,
            provider=provider,
            bus_setup=bus_setup or _default_bus_setup(app.state.approval_rules),
        )
        try:
            yield
        finally:
            # 先取消所有在跑的 run，再关 store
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
    app.include_router(sessions.router, prefix="/api")
    app.include_router(approval_rules.router, prefix="/api")
    app.include_router(feedback.router, prefix="/api")
    app.include_router(ws_router)

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()
