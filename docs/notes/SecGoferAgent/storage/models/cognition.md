---
tags: [storage, design, orm, target, decided-not-to-implement]
所属模块: —（决定不做，代码未建）
status: rejected; decided not to implement (see architecture §2.7)
---

# Cognition ORM 模型（目标）

> ❌ **已决定不实现**（理由见 [[Sec-Gofer-Agent架构]] §2.7「不迁移决策」）。
> 本文只保留设计讨论，**不会被实现**；不要据此以为 SDK 有这些能力。

> **目标文件拆分，尚未实现；下列代码是示意，不可直接运行。** 当前三类认知存储模型定义在 `src/sec/storage/models.py`。本页只定义现有持久化映射的迁移边界，不重复 Cognition composition、Memory 或 Knowledge 的领域契约。

## 目标模型

```python
from sqlalchemy import Float, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from sec.storage.models import Base


class SemanticRow(Base):
    __tablename__ = "semantic_memories"

    id: Mapped[str] = mapped_column(String(255), primary_key=True)
    content: Mapped[str] = mapped_column(Text)
    embedding: Mapped[str] = mapped_column(_embedding_column())
    type: Mapped[str] = mapped_column(String(50), index=True)
    scope: Mapped[str] = mapped_column(String(50), index=True)
    source: Mapped[str | None] = mapped_column(String(50), nullable=True)
    expires_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    subject: Mapped[str | None] = mapped_column(String(255), nullable=True)
    confidence: Mapped[str] = mapped_column(String(20), default="high")
    event_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    supersedes: Mapped[str] = mapped_column(Text, default="[]")
    updated_at: Mapped[float] = mapped_column(Float, index=True)


class EpisodicRow(Base):
    __tablename__ = "episodic_memories"
    __table_args__ = (
        UniqueConstraint(
            "scope", "session_id", "entry_id", "kind", "chunk_index",
            name="uq_episodic_source",
        ),
    )

    id: Mapped[str] = mapped_column(String(255), primary_key=True)
    content: Mapped[str] = mapped_column(Text)
    embedding: Mapped[str] = mapped_column(_embedding_column())
    type: Mapped[str] = mapped_column(String(50), index=True)
    scope: Mapped[str] = mapped_column(String(50), index=True)
    source: Mapped[str | None] = mapped_column(String(50), nullable=True)
    expires_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    session_id: Mapped[str] = mapped_column(String(255), index=True)
    entry_id: Mapped[str] = mapped_column(String(255))
    kind: Mapped[str] = mapped_column(String(50), index=True)
    chunk_index: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[float] = mapped_column(Float, index=True)


class KnowledgeRow(Base):
    __tablename__ = "knowledge"

    id: Mapped[str] = mapped_column(String(255), primary_key=True)
    content: Mapped[str] = mapped_column(Text)
    embedding: Mapped[str] = mapped_column(_embedding_column())
    document_id: Mapped[str] = mapped_column(String(255), index=True)
    document_version: Mapped[str] = mapped_column(String(50), default="v1")
    corpus: Mapped[str] = mapped_column(String(100), index=True, default="default")
    locator: Mapped[str] = mapped_column(String(255), default="")
    authority: Mapped[str] = mapped_column(String(50), default="project_policy")
    content_hash: Mapped[str] = mapped_column(String(64), index=True)
    type: Mapped[str] = mapped_column(String(50), index=True)
    scope: Mapped[str] = mapped_column(String(50), index=True)
    expires_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    updated_at: Mapped[float] = mapped_column(Float, index=True)
```

> 代码展示当前各类字段语义如何归入单一目标模块；示意代码不可直接运行，需导入并复用当前 `src/sec/storage/models.py` 的 `_embedding_column()` 后端 helper（SQLite JSON 文本 / PostgreSQL pgvector variant）。

## 责任与依赖

- Semantic / Episodic 映射承载目标 Memory 的动态事实和来源经历；Memory 子包职责唯一来源见 [[cognition/memory/记忆总览]]。
- 旧 `KnowledgeRow` 是当前 ORM 映射的组成部分。Knowledge 的领域模型、ACL、不可变版本和 publication 契约唯一来源见 [[cognition/knowledge/models]] 与 [[cognition/knowledge/publication]]；本页不把这些概念复制成新 storage 语义。
- 本模块只包含 ORM 映射。检索原语由目标 storage/retrieval adapters 承接；领域写入、来源进度与发布语义归各自子包。当前 VectorStoreBacked 是迁移中的过渡基类，详见 [[cognition/store]]；目标不新增通用 MemoryStore。
- `EpisodicRow` 的来源唯一性粒度包含 scope、session、entry、kind 与 chunk index。该约束不去重相同文本的不同来源。
- 技能及程序记忆正文仍由对应来源管理，不新增技能内容 ORM 表。Knowledge 的索引可见性/发布一致性需由 ingestion/publication 流程负责；单张 ORM 表本身不实现原子发布。

## 一致性、错误与恢复

动态事实、Episodic 索引和 Session 来源进度的事务契约由 [[cognition/memory/maintenance]] 定义；本 ORM 映射不另立维护策略。embedding/LLM 在事务外准备、同 Database 事务提交/回滚的当前验证边界见 [[storage/存储总览]]。

本页保留的唯一约束支持 episodic 来源重放，不表示同文本去重。向量适配和索引故障的恢复由各自 Store/领域协调器负责；Knowledge 发布不由本页 ORM 声称原子。

## 当前实现映射

`src/sec/storage/models.py` 已含 SemanticRow、EpisodicRow、KnowledgeRow；Episodic 当前唯一约束为 `(scope, session_id, entry_id, kind, chunk_index)`。`_embedding_column()` 为 SQLite/PostgreSQL 选择类型。此处只把目标文件归属拆分，不更改已有三表字段或后端支持状态。

## 验证要求

1. 子模块拆分前后同一 `Base.metadata` 包含三张既有 cognition 表且字段/约束兼容。
2. SQLite/PostgreSQL embedding 列类型选择和过滤查询分别按已支持能力验证；真实后端未测时不得宣称通过。
3. 相同 episodic 来源重放不增加行，不同来源即使文本相同也保留。
4. 同一 Database 事务中事实写入和 Session consolidated metadata 一起 commit/rollback。
5. 索引更新中断可重建或显式失败；不能把半成品宣称为可见的完整发布。

## 相关

- [[storage/vector_store]]
- [[storage/keyword_store]]
- [[storage/models/session]]
- [[storage/models/模型总览]]
- [[cognition/store]]（当前过渡基类）
- [[cognition/memory/记忆总览]]（目标动态 Memory）
- [[cognition/knowledge/models]]（目标 Knowledge 领域模型）
- [[cognition/knowledge/publication]]
