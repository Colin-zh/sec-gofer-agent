"""ORM 模型定义。

定义 sessions / messages 两张关系表 + 三张向量表（语义/情景/知识）的 ORM 映射：
会话元信息、消息历史（树 + JSON）、长期记忆（向量 + 过滤字段 + metadata）。
"""

from __future__ import annotations

from pgvector.sqlalchemy import Vector as PgVector
from sqlalchemy import Boolean, Float, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def _embedding_column():
    """embedding 列：SQLite=Text(JSON)，Postgres=pgvector.Vector。

    with_variant 静态声明，无维度（维度由 embedding 模型决定）。
    """
    return Text().with_variant(PgVector(), "postgresql")


class Base(DeclarativeBase):
    """所有 ORM 模型的基类。"""


class SessionRow(Base):
    """会话元信息。"""

    __tablename__ = "sessions"

    id: Mapped[str] = mapped_column(String(255), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(100), index=True, default="local")  # 归属
    version: Mapped[int] = mapped_column(Integer, default=0)  # 乐观锁版本号
    active_leaf_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    name: Mapped[str] = mapped_column(String(200), default="")  # 用户可见名（空 = 用 id 前缀）
    status: Mapped[str] = mapped_column(String(50), default="idle")
    tokens_input: Mapped[int] = mapped_column(Integer, default=0)
    tokens_output: Mapped[int] = mapped_column(Integer, default=0)
    tokens_reasoning: Mapped[int] = mapped_column(Integer, default=0)
    tokens_cache_read: Mapped[int] = mapped_column(Integer, default=0)
    tokens_cache_write: Mapped[int] = mapped_column(Integer, default=0)
    cost: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[float] = mapped_column(Float, default=0.0)
    updated_at: Mapped[float] = mapped_column(Float, default=0.0)
    pending_approval: Mapped[str] = mapped_column(Text, default="[]")  # JSON 序列化的待审批队列
    # ── 会话级配置（对话时生效，不是 agent 声明的一部分）──
    agent_id: Mapped[str] = mapped_column(String(64), default="")  # 空 = 服务端 default
    memory_enabled: Mapped[bool] = mapped_column(Boolean, default=True)  # 长期记忆开关
    #: 用户**额外**追加的语料库（JSON 数组）。agent 在 `KnowledgeBinding` 里
    #: 配的是它的能力边界，会话只能在这个基础上**增加**，不能删减。
    knowledge_corpora: Mapped[str] = mapped_column(Text, default="[]")
    #: 子 run 归属：`as_tool` 委派出的子会话在这里指向父会话（NULL = 普通对话）。
    #: 会话列表默认不列子 run（它们是委派的内部实现，不是用户的对话）。
    parent_session_id: Mapped[str | None] = mapped_column(
        String(255), nullable=True, index=True, default=None
    )


class MessageRow(Base):
    """消息历史。"""

    __tablename__ = "messages"

    id: Mapped[str] = mapped_column(String(255), primary_key=True)
    session_id: Mapped[str] = mapped_column(String(255), index=True)
    parent_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    first_kept_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    role: Mapped[str] = mapped_column(String(50))
    content: Mapped[str] = mapped_column(Text)  # JSON 序列化的消息
    timestamp: Mapped[float] = mapped_column(Float, index=True)


class SemanticRow(Base):
    """语义记忆（L3）：事实/偏好等。"""

    __tablename__ = "semantic_memories"

    id: Mapped[str] = mapped_column(String(255), primary_key=True)
    content: Mapped[str] = mapped_column(Text)  # 内容（事实/偏好文本）
    embedding: Mapped[str] = mapped_column(_embedding_column())
    type: Mapped[str] = mapped_column(String(50), index=True)  # 过滤：7 种 type
    scope: Mapped[str] = mapped_column(String(50), index=True, default="default")  # 过滤：多租户
    source: Mapped[str | None] = mapped_column(
        String(50), nullable=True, index=True
    )  # 过滤：user/assistant（可空，knowledge 无此列）
    expires_at: Mapped[float | None] = mapped_column(Float, nullable=True)  # 过滤：过期
    subject: Mapped[str | None] = mapped_column(String(255), nullable=True)  # 关于谁
    confidence: Mapped[str] = mapped_column(String(20), default="high")  # 置信度
    event_id: Mapped[str | None] = mapped_column(
        String(255), nullable=True
    )  # 来源事件 ID（证据绑定）
    supersedes: Mapped[str] = mapped_column(Text, default="[]")  # JSON 序列化的取代 ID 列表
    updated_at: Mapped[float] = mapped_column(Float, index=True)  # 更新时间（首次即创建）


class EpisodicRow(Base):
    """情景记忆（L2）：消息索引。"""

    __tablename__ = "episodic_memories"
    __table_args__ = (
        UniqueConstraint(
            "scope", "session_id", "entry_id", "kind", "chunk_index", name="uq_episodic_source"
        ),
    )

    id: Mapped[str] = mapped_column(String(255), primary_key=True)
    content: Mapped[str] = mapped_column(Text)  # 可检索文本
    embedding: Mapped[str] = mapped_column(_embedding_column())
    type: Mapped[str] = mapped_column(String(50), index=True)  # 固定 "episode"
    scope: Mapped[str] = mapped_column(String(50), index=True, default="default")
    source: Mapped[str | None] = mapped_column(
        String(50), nullable=True, index=True
    )  # 来源：user/assistant/tool（可空）
    expires_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    session_id: Mapped[str] = mapped_column(String(255), index=True)  # 来源会话
    entry_id: Mapped[str] = mapped_column(String(255))  # 来源树节点
    kind: Mapped[str] = mapped_column(
        String(50), index=True
    )  # 事件类型：message/tool_call/tool_result
    chunk_index: Mapped[int] = mapped_column(Integer, default=0)  # 超长消息分段顺序
    updated_at: Mapped[float] = mapped_column(Float, index=True)


class KnowledgeRow(Base):
    """知识库（静态）：预灌入的 FAQ/文档。"""

    __tablename__ = "knowledge"

    id: Mapped[str] = mapped_column(String(255), primary_key=True)  # chunk_id
    content: Mapped[str] = mapped_column(Text)
    embedding: Mapped[str] = mapped_column(_embedding_column())
    type: Mapped[str] = mapped_column(String(50), index=True)  # 固定 "knowledge"
    scope: Mapped[str] = mapped_column(String(50), index=True, default="default")
    expires_at: Mapped[float | None] = mapped_column(Float, nullable=True)  # = valid_until
    document_id: Mapped[str] = mapped_column(String(255), index=True)  # 所属文档
    document_version: Mapped[str] = mapped_column(String(50), default="v1")  # 版本
    corpus: Mapped[str] = mapped_column(String(100), index=True, default="default")  # 语料
    locator: Mapped[str] = mapped_column(String(255), default="")  # 定位
    authority: Mapped[str] = mapped_column(String(50), default="project_policy")  # 权威性
    content_hash: Mapped[str] = mapped_column(String(64), index=True)  # 内容哈希（幂等）
    updated_at: Mapped[float] = mapped_column(Float, index=True)
