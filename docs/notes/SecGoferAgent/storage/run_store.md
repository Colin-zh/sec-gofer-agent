---
tags: [storage, design, target, decided-not-to-implement]
所属模块: —（决定不做，代码未建）
status: rejected; decided not to implement (see architecture §2.7)
---

# RunStore 设计（目标）

> ❌ **已决定不实现**（理由见 [[Sec-Gofer-Agent架构]] §2.7「不迁移决策」）。
> 本文只保留设计讨论，**不会被实现**；不要据此以为 SDK 有这些能力。

> **目标接口，尚未实现；下列代码是示意，不可直接运行。** 当前源码只有 `SessionStore`；本设计是已确认 SDK 架构的后续契约，不表示已有运行记录表或恢复能力。现状见 [[session_store]] 与 [[state]]、[[runtime/runner]]。

## 职责

`RunStore` 持久化一个跨恢复延续的 durable Run identity，并保存其 Runtime `RunState`、解析后的 `RunManifest`、执行 attempt 历史及动作记录。它不存原始对话树，也不把“重新调用模型”伪装成完整恢复。

| 数据 | 归属 |
| --- | --- |
| 原始消息、分支、active leaf | [[session_store]] |
| durable Run identity、Runtime 状态/manifest/attempt/action 的持久化 | 本模块 |
| 可恢复位置、历史游标及对应 RunState revision | [[storage/checkpoint_store]] |
| 租户身份、项目、HTTP 任务/调度 | 平台；不建 SDK ORM 表 |

## 目标接口（类型化契约）

运行状态、manifest 和 action 的领域类型分别由 [[runtime/state]]、[[runtime/manifest]]、[[runtime/actions]] 定义；本模块负责存取这些类型，不另造第二套状态枚举或对象。执行恢复/checkpoint 协调由 [[runtime/checkpoint]] 所有。下列代码只展示存储边界，**示意，不可直接运行**；具体 SQLAlchemy 映射由 [[storage/models/run]] 定义。

```python
from typing import Literal, Protocol


class RunStore(Protocol):
    async def create_run(self, run_id: str, *, session_id: str) -> None: ...
    async def load_state(self, run_id: str) -> "RunState | None": ...
    async def save_state(
        self, state: "RunState", *, expected_revision: int, fencing_token: int
    ) -> "RunState": ...
    async def start_attempt(
        self, run_id: str, *, attempt_id: str, resumed_from: str | None,
        fencing_token: int,
    ) -> "ExecutionAttempt": ...
    async def finish_attempt(
        self, attempt_id: str, *, outcome: Literal["completed", "failed", "cancelled"],
        fencing_token: int,
    ) -> "ExecutionAttempt": ...
    async def claim(
        self, run_id: str, *, worker_id: str, lease_seconds: float
    ) -> "RunLease": ...
    async def renew_lease(
        self, run_id: str, *, lease: "RunLease", lease_seconds: float
    ) -> "RunLease": ...
    async def prepare_action(
        self, run_id: str, *, fencing_token: int, action: "ActionRecord"
    ) -> "ActionRecord": ...
    async def transition_action(
        self, action: "ActionRecord", *, fencing_token: int
    ) -> "ActionRecord": ...
```

### 契约说明

- `run_id` 标识一个持久任务，从最初执行到所有 resume 始终不变。Session 可跨多个 durable Run；每次新的用户任务可建立新 Run。
- 每次开始或恢复执行都创建新的 `ExecutionAttempt`。Resume 沿用原 `run_id` 和 RunState/checkpoint 历史，追加 attempt，不覆盖既有 attempt；attempt ID 不等于 run ID。
- `RunState.revision` 是状态 CAS 版本。状态值与迁移策略只由 Runtime 定义；每次更新使用预期 revision 和当前 fencing token。
- `claim` 获取与 durable Run 关联的租约并返回单调递增的 fencing token。所有之后的写入都带 token；已被接管的旧 Worker 即使仍在运行，也不能提交状态。
- 长任务通过 `renew_lease` 续租；只能由同一有效 token 续租。续租失败即失去所有权，Worker 必须停止提交并进入恢复/核对流程。
- `RunManifest` 精确记录资源版本与配置；其字段/解析契约由 Runtime 所有。恢复必须按原 manifest 验证资源可用性和授权，不能默默换成“当前最新”版本。
- ActionRecord 的字段、合法状态迁移及恢复政策由 [[runtime/actions]] 所有。Store 提供 fenced/CAS 持久化、幂等键约束和 attempt 引用，不复制另一份 action policy。
- Store 负责持久化和并发校验，不负责调用外部工具、解释权限或推断未观察到的副作用结果。

## Run、attempt 与历史行为

旧 `agent.runner.run()` 每次入口调用都新执行一轮并复用可选 Session；那是当前实现的历史语义，不是目标 durable Run 语义。目标 `run_id` 表示持久任务身份，resume 继续该身份但创建新 attempt；如果用户要求从头开始一个新任务，应显式创建新 Run，而非把 resume 当成重跑。

数据库租约和 CAS 只约束 SDK 数据库写入，**不能 fencing 外部服务副作用**。Worker 在网络请求发出后、结果持久化前崩溃时，结果可能未知；不承诺恰好执行一次，也不允许盲目重放非幂等动作。

## 依赖、错误与事务

- 依赖共享的 `Database`、`storage.models`，以及 Runtime 定义的 RunState/Manifest/Action 类型；不依赖应用服务器、HTTP、租户表或任务队列。
- `RunNotFoundError`、`RunStateConflictError`、`LeaseLostError`、`AttemptConflictError`、`ActionConflictError` 应显式暴露；数据库错误不能改写成成功结果。
- 持久化操作用数据库事务保护其自身的 Run/动作记录与版本 CAS。调用外部工具期间不持有数据库事务。
- 创建 Run、更新 manifest、写 checkpoint 与追加 Session 消息不是天然原子操作。需要跨实体一致性时，应使用可恢复的分步协议及关联版本，不能宣称多次写入原子。

## 与源码的映射

当前 `SessionStore` 管理会话版本、树节点、状态字符串、审批队列和 usage 汇总；`SessionStatus` 也带 `running/done/failed`。当前 `agent.runner.run()` 的每次调用是一次入口执行，没有可跨恢复沿用的 durable Run ID，也没有 attempt 表。此为历史实现语义。目标 RunStore 保持 Run identity 并区分每次执行 attempt；不把旧 `Session.status` 当作新 RunState。

## 验证要求

1. 同一 durable `run_id` resume 后仍相同，且每次 resume 追加不同 attempt ID；旧 attempt 记录完整保留。
2. 新用户任务创建新 Run identity；历史兼容入口行为继续明确标记为当前实现，而非目标设计。
3. 过期 Worker 使用旧 fencing token 写 state、attempt 或 action 时被拒绝。
4. 并发 RunState CAS 只有一个写入者成功，失败者得到明确 revision 冲突。
5. ActionRecord 状态/副作用恢复满足 [[runtime/actions]] 契约，Store 不另定义重试策略。
6. Manifest 的版本摘要恢复时不匹配，显式失败而非静默解析到新资源。

## 相关

- [[storage/models/run]]
- [[storage/checkpoint_store]]
- [[runtime/actions]]
- [[runtime/plan]]（Plan 数据归 Runtime；不在 Storage 重定义）
- [[session/会话总览]]
- [[runtime/运行总览]]
- [[storage/存储总览]]
