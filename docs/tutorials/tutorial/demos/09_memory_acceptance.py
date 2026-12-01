"""真实记忆验收：自动维护、数据库重开、跨会话召回、用户隔离、失败重试。

运行：PYTHONPATH=src .venv/bin/python tutorial/demos/09_memory_acceptance.py
Settings.from_env() 加载聊天及 EMBEDDING_* 配置，会产生真实模型请求和费用。
仅发送合成内容，临时数据库在退出时清理；不使用固定或哈希向量。
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from tempfile import TemporaryDirectory

from sec import Settings, ToolRegistry, run
from sec.cognition import Cognition, Memory
from sec.exceptions.errors import EmbedderError
from sec.llm.anthropic_provider import AnthropicProvider
from sec.llm.base import ModelProvider
from sec.llm.embedding import Embedding, OpenAICompatibleEmbedder
from sec.llm.openai_provider import OpenAIProvider
from sec.runtime.hooks import Event, EventBus, HookContext, TurnEndEvent
from sec.session import Session
from sec.storage import Database, SessionStore

USER = "acceptance-alice"
OTHER_USER = "acceptance-bob"
SYSTEM = "你是助手。只基于用户陈述或记忆证据回答，未知则说不知道，不猜测。简短回答。"
FACT = "我最喜欢的饮料是无糖柚子茶。"
QUERY = "根据以前的对话，我最喜欢什么饮料？"


def check(condition: bool, description: str) -> None:
    if not condition:
        raise RuntimeError(f"验收失败：{description}")
    print(f"PASS: {description}", flush=True)


def build_provider(settings: Settings) -> ModelProvider:
    if settings.provider == "openai":
        if not settings.openai_api_key:
            raise ValueError("OPENAI_API_KEY is required")
        return OpenAIProvider(
            api_key=settings.openai_api_key,
            model=settings.openai_model,
            base_url=settings.openai_base_url,
            timeout=settings.timeout,
            max_output_tokens=settings.max_output_tokens,
            max_retries=settings.max_retries,
        )
    if settings.provider == "anthropic":
        if not settings.anthropic_api_key:
            raise ValueError("ANTHROPIC_API_KEY is required")
        return AnthropicProvider(
            api_key=settings.anthropic_api_key,
            model=settings.anthropic_model,
            timeout=settings.timeout,
            max_output_tokens=settings.max_output_tokens,
            max_retries=settings.max_retries,
        )
    raise ValueError(f"unsupported provider: {settings.provider}")


class FailOnceEmbedder:
    """仅在显式武装后故障一次；正常请求委托真实 embedder。"""

    def __init__(self, embedder: OpenAICompatibleEmbedder) -> None:
        self.embedder = embedder
        self.armed = False

    async def embed(self, texts: Sequence[str]) -> list[Embedding]:
        if self.armed:
            self.armed = False
            raise EmbedderError("acceptance: injected embedding failure")
        return await self.embedder.embed(texts)

    async def aclose(self) -> None:
        await self.embedder.aclose()


async def accept(settings: Settings, provider: ModelProvider, url: str) -> None:
    embedder = OpenAICompatibleEmbedder.from_settings(settings)
    db = Database(url)
    try:
        await db.create_tables()
        store = SessionStore("database", db)
        memory = Memory(embedder, db, provider)
        registry = ToolRegistry()
        first = await run(
            settings,
            registry,
            SYSTEM,
            FACT,
            provider=provider,
            store=store,
            cognition=Cognition(memory=memory),
            user_id=USER,
            memory_maintenance_threshold=2,
        )
        check(first.final is not None, "首轮真实回答正常结束")
        check(not first.memory_maintenance, "未达到 N=2 不自动整理")
        second = await run(
            settings,
            registry,
            SYSTEM,
            "谢谢。",
            provider=provider,
            store=store,
            session_id=first.session_id,
            cognition=Cognition(memory=memory),
            user_id=USER,
            memory_maintenance_threshold=2,
        )
        check(
            len(second.memory_maintenance) == 1
            and second.memory_maintenance[0].status == "ok"
            and len(second.memory_maintenance[0].turns) == 2,
            "达到 N=2，两个完整 turn 成功提交",
        )
        check(
            any(t.consolidation.extracted > 0 for t in second.memory_maintenance[0].turns),
            "真实模型提取出 Semantic 候选",
        )
    finally:
        await db.close()
        await embedder.aclose()

    # 重新构造数据库/向量客户端/Memory，避免只验证进程内对象缓存。
    embedder = OpenAICompatibleEmbedder.from_settings(settings)
    db = Database(url)
    try:
        store = SessionStore("database", db)
        memory = Memory(embedder, db, provider)
        evidence = await memory.retrieve(QUERY, scopes=(USER,))
        check(
            any("柚子茶" in h.entry.content for h in evidence.semantic_memories),
            "关闭重开后通过公共 retrieve 召回用户饮料偏好",
        )
        other = await memory.retrieve(QUERY, scopes=(OTHER_USER,))
        check(
            not other.semantic_memories and not other.episodic_records,
            "其他用户检索不到该记忆",
        )
        recalled = await run(
            settings,
            ToolRegistry(),
            SYSTEM,
            QUERY,
            provider=provider,
            store=store,
            cognition=Cognition(memory=memory),
            user_id=USER,
        )
        check(
            recalled.final is not None and "柚子茶" in recalled.final.text,
            "全新会话根据注入记忆回答",
        )

        failing_embedder = FailOnceEmbedder(embedder)
        retry_memory = Memory(failing_embedder, db, provider)
        failing_bus = EventBus()

        def arm_failure(event: TurnEndEvent, context: HookContext) -> None:
            failing_embedder.armed = True

        failing_bus.on(Event.TURN_END, arm_failure)
        failed = await run(
            settings,
            ToolRegistry(),
            SYSTEM,
            "我养了一只猫，名字叫雪球。",
            provider=provider,
            store=store,
            cognition=Cognition(memory=retry_memory),
            user_id=USER,
            memory_maintenance_threshold=1,
            bus=failing_bus,
        )
        check(
            failed.final is not None
            and len(failed.memory_maintenance) == 1
            and failed.memory_maintenance[0].status == "failed"
            and failed.memory_maintenance[0].stage == "prepare",
            "注入维护故障，回答正常返回且报告失败",
        )
        if failed.session_id is None:
            raise RuntimeError("run did not return a session id")
        snapshot = await store.load(failed.session_id)
        if snapshot is None:
            raise RuntimeError("persisted session is missing")
        check(snapshot.status == "done", "维护失败没有使 Agent FAILED")
        session = Session.from_snapshot(snapshot)
        check(len(session.unconsolidated_turns(USER)) == 1, "失败来源保留待处理进度")
        retried = await retry_memory.maintain(session, store, scope=USER)
        check(len(retried.turns) == 1, "显式维护成功重试失败来源")
        check(
            not (await retry_memory.maintain(session, store, scope=USER)).turns,
            "再次维护跳过已成功来源",
        )
    finally:
        await db.close()
        await embedder.aclose()


async def main() -> None:
    settings = Settings.from_env()
    provider = build_provider(settings)
    try:
        with TemporaryDirectory(prefix="sec-memory-acceptance-") as directory:
            await accept(settings, provider, f"sqlite+aiosqlite:///{directory}/memory.db")
    finally:
        await provider.aclose()


if __name__ == "__main__":
    asyncio.run(main())
