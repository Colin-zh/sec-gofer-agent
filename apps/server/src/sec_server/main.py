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

from sec import Agent, Event, SessionStore
from sec.guardrails import Guardrails
from sec.storage import create_store
from sec_server.agent_registry import AgentRegistry
from sec_server.api import agents as agents_api
from sec_server.api import (
    approval_rules,
    feedback,
    knowledge,
    knowledge_preview,
    memory,
    scores,
    sessions,
    users,
)
from sec_server.api import commands as commands_api
from sec_server.api import guardrails as guardrails_api
from sec_server.api import manual as manual_api
from sec_server.api import tools as tools_api
from sec_server.api import traces as traces_api
from sec_server.approvals import ApprovalRuleStore, RememberedApprovalPolicy
from sec_server.config import ServerSettings
from sec_server.guardrails_store import GuardrailStore
from sec_server.mcp_manager import McpManager
from sec_server.procedural_manager import ProceduralManager
from sec_server.runs import RunManager
from sec_server.trace_store import TraceStore
from sec_server.ws import router as ws_router

logger = logging.getLogger(__name__)


def _agent_factory(registry: AgentRegistry):  # noqa: ANN202
    """按 id + 用户从「builtin + 每用户目录」取 `Agent`，找不到回退到通用 agent。"""

    def factory(agent_id: str, user_id: str) -> Agent:
        return registry.agent_for(user_id, agent_id)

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
    """app 级的 provider（给 `Cognition` 用）—— **带 `model_call` 上报**。

    记忆维护 / 知识入库这些**辅助调用**用的是这个 provider，不是 run 内那个。
    不挂 hook 的话它们完全不出现在 trace / 用量里（实测：`memory.extract`
    一次都看不到）。bus 用 contextvar 取当前 run 的（`bind_bus` 在 runner 里设），
    没有 run 时就只记账不发事件 —— app 级调用本来也不属于某个 run。
    """
    try:
        from sec.observability.tracing import current_bus
        from sec.runtime.hooks import ModelCallEvent
        from sec.runtime.runner import _build_provider as build

        async def _on_call(record: Any) -> None:
            bus = current_bus()
            if bus is None:
                return
            await bus.dispatch(
                ModelCallEvent(
                    kind=record.kind,
                    provider=record.provider,
                    model=record.model,
                    usage=record.usage,
                    latency_ms=record.latency_ms,
                    input=getattr(record, "input", "") or "",
                    output=getattr(record, "output", "") or "",
                ),
            )

        return build(settings, on_call=_on_call)
    except Exception:  # noqa: BLE001
        return None


async def _ensure_pgvector(database: Any) -> None:
    """PostgreSQL 上确保 `vector` 扩展存在（幂等；SQLite 会抛错被调用方吞掉）。"""
    from sqlalchemy import text

    async with database.session() as session:
        await session.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await session.commit()


def _default_bus_setup(
    rules: ApprovalRuleStore,
    guardrails: Any = None,
    provider: Any = None,
    metrics: Any = None,
):  # noqa: ANN202
    """默认挂护栏：写操作要审批，但**已记住的规则直接放行**。

    另外把**用户配置的 validator** 一起装进去（`GuardrailStore.build()`）。
    **每次建 bus 重新装配** —— 用户改完参数，下一个 run 就生效，不用重启。

    测试可以用 `bus_setup=` 覆盖（比如换成 `Guardrails()` 裸跑）。
    """

    def setup(bus, user_id: str) -> None:  # noqa: ANN001
        policy = RememberedApprovalPolicy(rules=rules, user_id=user_id)
        if guardrails is not None:
            # 护栏触发计数（`GET /api/guardrails` 的 `triggers` 字段）
            bus.on(
                Event.GUARDRAIL_TRIGGERED,
                lambda event, _ctx=None: guardrails.count_trigger(
                    getattr(event, "validator", ""),
                    getattr(event, "action", ""),
                    getattr(event, "instance_id", ""),
                ),
            )
        guard = (
            # ⚠️ 这里**不能**传 `_BusBoundProvider`：它替换 inner 的 `_on_call`
            # 期间如果 provider 被并发复用（app 级共享），会互相覆盖 →
            # run 直接不执行（实测：messages=0、trace 全空）。绑 bus 的方案要
            # 改成 provider 级的 `on_call` 广播，不能靠临时替换实例属性。
            guardrails.build(
                provider=provider,
                policy=policy,
                user_id=user_id,
            )
            if guardrails is not None
            else Guardrails(policy=policy)
        )
        # `_default_bus_setup(...)` 的形参名就是 `metrics`（闭包可见）
        if metrics is not None:
            from sec.observability import attach as _attach_obs

            # 只要 metrics：trace 由 server 自己的 `TraceStore` 落库，
            # `tracing=None` 避免同一批事件被两个 recorder 各记一遍。
            _attach_obs(bus, metrics=metrics, tracing=None, otel=False)
        guard.register(bus)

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
        # ⚠️ 内存库 = 重启即全部丢失，**不报错**。没人爱踩到这个，所以启动就喊一声。
        # 容器里永远是 `database`（compose 给了默认 URL + `SEC_STORAGE_BACKEND`），
        # 这条基本只会出现在「宿主机直跑且忘了配 SEC_DATABASE_URL」时。
        if getattr(app.state.store, "backend", None) == "in_memory":
            logger.warning(
                "存储后端 = in_memory：**重启后会话 / 记忆 / 知识全部丢失**。"
                "要持久化请在 .env 里配 SEC_DATABASE_URL（或设 SEC_STORAGE_BACKEND=database）。"
            )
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
        # 护栏配置：内存索引 + 落库（`bus_setup` 是同步回调，只能查内存）
        app.state.guardrails = GuardrailStore(app.state.store.database)
        await app.state.guardrails.load()
        # harness 目录：builtin + 每用户（{user_id}/）；坏 yaml 不阻止启动
        app.state.agents = AgentRegistry(
            resolved.workspace,
            settings=resolved.sdk,  # `ref: agent:` 装配要它（SDK 的 Settings）
            provider=provider,  # 注入的子 run provider（测试用）；None = 按 settings 自建
            default_id=resolved.default_agent_id,
        )
        # MCP 连接池：连接是显式动作（不自动连，坏 server 会拖慢启动）
        app.state.mcp = McpManager()
        # trace 落库：内存缓冲 + run 结束时 flush（span 在热路径上，不能每条 INSERT）
        app.state.trace_store = TraceStore(app.state.store.database)
        await app.state.trace_store.ensure_tables()
        # 记忆 / 知识库：需要 embedding（没配就让端点返回 503，不假装空）
        # 测试可注入（假 embedder）；生产按 settings 自建，建不出来就是 None
        # 模型 provider 只建一次：cognition（整理记忆要用）和 procedural
        # （维护器要 LLM）共享它。**`Cognition` 不持有 provider** —— 之前从它身上
        # `getattr(cog, "_provider")` 拿，永远是 None → 程序记忆静默关掉。
        # **指标 registry**：SDK 的 14 个指标（llm.calls / llm.tokens /
        # message.ttft_ms / message.ttfr_ms / tool.calls / retrieval.* /
        # context.* / loop.turns …）之前一个都没采 —— server 只挂了 TraceStore，
        # 没调 SDK 的 `attach(bus)`。这里建一次，每个 session 的 bus 都挂上。
        from sec.observability.metrics import MetricsRegistry

        app.state.metrics = MetricsRegistry()
        model_provider = provider or _build_provider(resolved.sdk)
        # **必须回写到 app.state**：下面 `_default_bus_setup` 和 `RunManager` 都从这里
        # 取，之前一直传的是入参 `provider`（测试注入 / 生产两者必有一个是 None）→
        # LLM 式护栏拿到 None → `_judge_risk` 直接返回「未配置 provider，跳过」。
        app.state.provider = model_provider
        app.state.cognition = cognition or await _build_cognition(
            resolved, app.state.store, model_provider
        )
        # 程序记忆：per-user 的 git 仓库 + 维护器（没有 provider 时为 None）
        app.state.procedural = ProceduralManager(resolved.workspace, model_provider)
        app.state.runs = RunManager(
            store=app.state.store,
            settings=resolved.sdk,
            agent_factory=agent_factory or _agent_factory(app.state.agents),
            timeout_s=resolved.run_timeout_s,
            provider=model_provider,
            bus_setup=bus_setup
            or _default_bus_setup(
                app.state.approval_rules,
                app.state.guardrails,
                model_provider,
                app.state.metrics,
            ),
            trace_store=app.state.trace_store,
            cognition=app.state.cognition,
            agents=app.state.agents,
            memory_every=resolved.memory_maintenance_every,
            memory_batch=resolved.memory_maintenance_batch,
            procedural=app.state.procedural,
            procedural_every=resolved.procedural_maintenance_every,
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
    app.include_router(manual_api.router, prefix="/api")
    app.include_router(memory.router, prefix="/api")
    app.include_router(knowledge.router, prefix="/api")
    app.include_router(knowledge_preview.router, prefix="/api")
    app.include_router(users.router, prefix="/api")
    app.include_router(guardrails_api.router, prefix="/api")
    app.include_router(traces_api.router, prefix="/api")
    app.include_router(sessions.router, prefix="/api")
    app.include_router(approval_rules.router, prefix="/api")
    app.include_router(scores.router, prefix="/api")
    app.include_router(feedback.router, prefix="/api")
    app.include_router(ws_router)

    # **挂在 `/api/` 下**：8080 是 nginx，非 `/api/*` 会被 SPA 的
    # `try_files $uri /index.html` 兜底成 HTML（实测）。
    @app.get("/api/metrics", include_in_schema=False)
    async def metrics_text() -> Any:
        """Prometheus 文本格式（14 个指标，见 `sec.observability.metrics`）。"""
        from fastapi.responses import PlainTextResponse

        registry = getattr(app.state, "metrics", None)
        if registry is None:
            return PlainTextResponse("# metrics 未启用\n", status_code=503)
        return PlainTextResponse(registry.render_text(), media_type="text/plain; version=0.0.4")

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        """健康检查 + 关键运行时事实。

        `storage` / `memory` 不是装饰：前端能据此提示「你现在用的是内存库，
        重启会丢」，而不是等用户发现历史消失。
        """
        state = app.state
        store = state.store
        cognition = getattr(state, "cognition", None)
        return {
            "status": "ok",
            "storage": str(getattr(store, "backend", "unknown")),
            "memory": "on" if cognition is not None and cognition.memory is not None else "off",
            "knowledge": (
                "on" if cognition is not None and cognition.knowledge is not None else "off"
            ),
            "agents": str(len(getattr(getattr(state, "agents", None), "registry", {}))),
        }

    return app


app = create_app()
