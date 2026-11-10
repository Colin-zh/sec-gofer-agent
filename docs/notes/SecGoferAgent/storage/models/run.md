---
tags: [storage, design, orm, target, decided-not-to-implement]
所属模块: —（决定不做，代码未建）
status: rejected; decided not to implement (see architecture §2.7)
---

# Run、动作与检查点 ORM 模型（目标）

> ❌ **已决定不实现**（理由见 [[Sec-Gofer-Agent架构]] §2.7「不迁移决策」）。
> 本文只保留设计讨论，**不会被实现**；不要据此以为 SDK 有这些能力。

> **目标模型，尚未实现；下列代码是示意，不可直接运行。** 当前 ORM 没有 Run、attempt、动作或 Checkpoint 表。Runtime 状态与 ActionRecord 语义分别见 [[runtime/state]]、[[runtime/actions]]，本页只定义其持久化映射。

## 目标映射代码

```python
from datetime import datetime

from sqlalchemy import DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from sec.storage.models import Base


class RunRow(Base):
    __tablename__ = "runs"

    id: Mapped[str] = mapped_column(String(255), primary_key=True)
    session_id: Mapped[str] = mapped_column(String(255), index=True)
    manifest_json: Mapped[str] = mapped_column(Text)
    state_json: Mapped[str] = mapped_column(Text)
    state_revision: Mapped[int] = mapped_column(Integer, default=0)
    lease_owner: Mapped[str | None] = mapped_column(String(255), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    fencing_token: Mapped[int] = mapped_column(Integer, default=0)


class ExecutionAttemptRow(Base):
    __tablename__ = "run_attempts"
    __table_args__ = (
        UniqueConstraint("run_id", "ordinal", name="uq_run_attempt_ordinal"),
    )

    id: Mapped[str] = mapped_column(String(255), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(255), index=True)
    ordinal: Mapped[int] = mapped_column(Integer)
    resumed_from_checkpoint_id: Mapped[str | None] = mapped_column(
        String(255), nullable=True
    )
    started_at: Mapped[datetime] = mapped_column(DateTime)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    outcome: Mapped[str | None] = mapped_column(String(32), nullable=True)


class ActionRow(Base):
    __tablename__ = "run_actions"
    __table_args__ = (
        UniqueConstraint("run_id", "idempotency_key", name="uq_run_action_key"),
    )

    id: Mapped[str] = mapped_column(String(255), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(255), index=True)
    execution_attempt_id: Mapped[str] = mapped_column(String(255), index=True)
    tool_use_id: Mapped[str] = mapped_column(String(255))
    tool_revision: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(32), index=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(255), nullable=True)
    request_json: Mapped[str] = mapped_column(Text)
    result_ref: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    fence: Mapped[int] = mapped_column(Integer, default=0)


class CheckpointRow(Base):
    __tablename__ = "run_checkpoints"

    id: Mapped[str] = mapped_column(String(255), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(255), index=True)
    state_revision: Mapped[int] = mapped_column(Integer)
    execution_attempt_id: Mapped[str] = mapped_column(String(255), index=True)
    history_cursor_json: Mapped[str] = mapped_column(Text)
    manifest_digest: Mapped[str] = mapped_column(String(128))
    state_json: Mapped[str] = mapped_column(Text)
    fencing_token: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime)
```

示例是目标表映射草图，不是当前可导入实现。通过 [[storage/models/模型总览]] 的统一 `Base` 注册。`RunRow.id` 是 resume 前后不变的 durable identity；每次运行/恢复创建新的 `ExecutionAttemptRow`。`ActionRow.status`、idempotency 和合法迁移必须遵循 [[runtime/actions]]，不由本 ORM 文件另定策略。目标的 `RunState` phase/revision 以 [[runtime/state]] 为唯一来源。需要数据库级外键或后端特定索引时，在实现和迁移中显式确认；不能从字段名推断已经存在的参照约束。

## 字段语义

- `RunRow.id` 在 resume 时保持不变；RunState 快照和 revision 在该 identity 下更新。CAS 使用 Runtime 定义的 revision。
- `manifest_json` 保存解析完成后的精确资源版本、配置摘要和授权快照引用，不能只保存可变名称。
- `lease_owner` / `lease_expires_at` 与单调 `fencing_token` 保护 Worker 接管。时间戳租约处理时钟误差；最终写入必须比较 token，而非只看 owner。
- `ExecutionAttemptRow` 记录每次初始执行/resume 的身份、序号、来源 checkpoint 和结果；attempt 历史不覆盖 durable Run。
- `ActionRow` 持久化 Runtime ActionRecord 字段，不存秘密凭据；敏感参数应引用安全凭据 ID 或按策略脱敏。动作状态、idempotency 和未知结果策略见 [[runtime/actions]]。
- `CheckpointRow.state_revision`、`manifest_digest`、`history_cursor_json` 将可恢复位置关联到 Runtime 状态与 Session 原始历史；不复制消息正文。Checkpoint 的领域字段和恢复策略见 [[runtime/checkpoint]]。

## 事务、恢复与错误

同一数据库事务可原子完成单个 Store 操作内的 CAS 与记录写入；它不能原子化外部工具副作用，也不能默认把 Run、Session、Checkpoint 的多次独立写入合并成单次原子提交。进程在 `executing` 后崩溃时，应将结果按恢复策略标记未知并核对；不得因缺少成功记录而盲目再执行。

`RunStateConflictError`、`LeaseLostError`、幂等键冲突、不可解析的 manifest/action/checkpoint 数据须显式失败。检查点引用的 RunState revision 或历史游标不匹配时，恢复不能忽略错误继续。

不增加 SDK `users`、`projects`、平台资源发布或工作队列表。授权主体及其策略由 SDK 外部解析，运行时仍需验证授权快照是否可继续使用。

## 当前实现映射与验证

当前 `src/sec/storage/models.py` 只有 Session/Message 及 Semantic/Episodic/Knowledge 模型；`src/sec/storage/session_store.py` 的版本字段只控制 Session 写入，不提供 durable Run identity、执行 attempt、RunState CAS 或 lease/fencing。历史 `agent.runner.run()` 调用每次是入口执行；目标 resume 则保留 `run_id` 并产生新 attempt。

验证至少覆盖：同 Run 不同 attempt 且 ordinal 唯一、resume 保留 Run ID、旧 fencing token 被拒、RunState revision CAS 冲突、ActionRecord 约束遵循 Runtime owner 契约、Manifest/Session 游标错配恢复失败、executing 中断不自动重放，以及 ORM `Base.metadata` 能发现目标表。迁移到已有数据库时需要显式 schema migration；`create_all()` 不会替代 ALTER/约束迁移。

## 相关

- [[storage/run_store]]
- [[storage/checkpoint_store]]
- [[storage/models/session]]
- [[storage/models/模型总览]]
