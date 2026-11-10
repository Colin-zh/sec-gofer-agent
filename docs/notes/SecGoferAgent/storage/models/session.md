---
tags: [storage, design, orm, target, decided-not-to-implement]
所属模块: —（决定不做，代码未建）
status: rejected; decided not to implement (see architecture §2.7)
---

# Session ORM 模型（目标）

> ❌ **已决定不实现**（理由见 [[Sec-Gofer-Agent架构]] §2.7「不迁移决策」）。
> 本文只保留设计讨论，**不会被实现**；不要据此以为 SDK 有这些能力。

> **目标拆分，尚未实现；下列代码是示意，不可直接运行。** 当前 SessionRow / MessageRow 定义仍在 `src/sec/storage/models.py`。本设计保留既有消息树与 `SessionStore` 合约，不将 Run 控制塞回 Session。

## 目标模型契约

```python
from sqlalchemy import Float, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from sec.storage.models import Base


class SessionRow(Base):
    __tablename__ = "sessions"

    id: Mapped[str] = mapped_column(String(255), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(100), index=True, default="local")
    version: Mapped[int] = mapped_column(Integer, default=0)
    active_leaf_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(50), default="idle")
    tokens_input: Mapped[int] = mapped_column(Integer, default=0)
    tokens_output: Mapped[int] = mapped_column(Integer, default=0)
    tokens_reasoning: Mapped[int] = mapped_column(Integer, default=0)
    tokens_cache_read: Mapped[int] = mapped_column(Integer, default=0)
    tokens_cache_write: Mapped[int] = mapped_column(Integer, default=0)
    cost: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[float] = mapped_column(Float, default=0.0)
    updated_at: Mapped[float] = mapped_column(Float, default=0.0)
    pending_approval: Mapped[str] = mapped_column(Text, default="[]")


class MessageRow(Base):
    __tablename__ = "messages"

    id: Mapped[str] = mapped_column(String(255), primary_key=True)
    session_id: Mapped[str] = mapped_column(String(255), index=True)
    parent_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    first_kept_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    role: Mapped[str] = mapped_column(String(50))
    content: Mapped[str] = mapped_column(Text)
    timestamp: Mapped[float] = mapped_column(Float, index=True)
```

这段目标代码展示的是拆分后映射的字段契约：仍由 `Base` 统一注册；字段含义和 Store 写入规则不因文件拆分而变。`content` 继续存 `message_to_dict` JSON，保留消息块、stop reason 与 `metadata`，所以 turn 标记仍可稀疏地随原消息持久化，不引入必填 turn 表或密集序号。

## 职责与不变量

- `SessionRow.version` 支持 `SessionStore` 的乐观并发；`active_leaf_id` 标识原始消息树当前分支。
- `MessageRow.parent_id` 和 `first_kept_id` 支持 append-only 消息树及压缩摘要的保留起点，不应改写旧消息来做分支。
- usage 汇总仍是 Session 级读优化；消息 usage 有缺失时汇总只表示已报告字段，不能当作账单完整性的证明。
- `pending_approval` 是现有实现兼容数据，不代表目标动作执行状态。工具动作进度转由 [[storage/models/run]] 管理。
- 当前 `user_id` 是归属字段/应用传入值，不构成用户表、身份认证或平台授权实现。

## 依赖、一致性与失败

模型依赖 [[storage/models/模型总览]] 的共享 `Base`，由 `SessionStore` 读写。SQL 写入需在同一事务中校验预期版本、插入节点、更新 active leaf 与 usage；CAS 冲突抛 `VersionConflictError`。数据库不保证应用外键/父节点语义时，Store 仍须验证输入引用。

同一个 `Database` 的 Session 更新与记忆维护目前可由调用方共享 SQLAlchemy `AsyncSession`，事实写入与 Session 来源维护在同一事务提交或回滚；此协作不能扩展解释成 Run、Checkpoint、外部工具副作用都同一原子事务。详见 [[storage/存储总览]]。

## 当前源码映射

`src/sec/storage/models.py` 已有上述两张表；`src/sec/storage/session_store.py` 的 `SessionEntry`/`SessionSnapshot` 保留消息内容、版本、状态、active leaf、审批、usage 与 `user_id`。Turn 起点/结束及整理标记放在 `MessageRow.content` 中的稀疏 metadata；schema 未新增 turn 表。

## 验证要求

1. 序列化再恢复后，消息 metadata、工具内容及 stop reason 完整保留。
2. `parent_id` 分支和 `active_leaf_id` 经过 append/fork/load 后一致；冲突版本不能覆盖新状态。
3. 老消息没有 `sec.turn` metadata 时仍可读取完整历史；不把缺失标记补成假 turn。
4. Session 与记忆事实维护共享一个 Database transaction 时，两侧同提交、同回滚；内存 Session 明确拒绝 SQL transaction。
5. `pending_approval` JSON 解码损坏、节点引用无效等错误显式报出，不伪装空队列或成功恢复。

## 相关

- [[storage/session_store]]
- [[session/session]]
- [[session/turns]]
- [[storage/models/run]]
- [[storage/models/模型总览]]
