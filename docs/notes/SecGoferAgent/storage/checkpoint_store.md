---
tags: [storage, design, target, decided-not-to-implement]
所属模块: —（决定不做，代码未建）
status: rejected; decided not to implement (see architecture §2.7)
---

# CheckpointStore 设计（目标）

> ❌ **已决定不实现**（理由见 [[Sec-Gofer-Agent架构]] §2.7「不迁移决策」）。
> 本文只保留设计讨论，**不会被实现**；不要据此以为 SDK 有这些能力。

> **目标接口，尚未实现；下列代码是示意，不可直接运行。** 当前会话树可保存消息并恢复历史，但不等于任意执行位置的检查点。新架构由 Runtime 协调检查点，Store 只提供持久化及并发保护。

## 职责

保存可恢复执行位置的快照，并明确引用其对应的 Run 版本和 Session 历史游标。检查点不序列化 Python 函数、活连接、线程/进程句柄、模型隐藏推理或无法重建的运行时对象。

```python
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol


@dataclass(frozen=True, slots=True)
class HistoryCursor:
    session_id: str
    branch_leaf_id: str | None
    session_version: int


@dataclass(frozen=True, slots=True)
class Checkpoint:
    id: str
    run_id: str
    state_revision: int
    execution_attempt_id: str
    history: HistoryCursor
    manifest_digest: str
    active_agent_id: str
    activated_skills: tuple[tuple[str, str], ...]
    action_ids: tuple[str, ...]
    budget_state: bytes
    created_at: datetime


class CheckpointStore(Protocol):
    async def load_latest(self, run_id: str) -> Checkpoint | None: ...
    async def save(
        self, checkpoint: Checkpoint, *, expected_latest_id: str | None,
        fencing_token: int,
    ) -> Checkpoint: ...
```

### 字段与约束

- `state_revision` 必须指向保存时观察到的 Runtime RunState revision；恢复时引用不成立即拒绝继续。`run_id` 在 resume 前后保持不变，`execution_attempt_id` 记录产生该检查点的执行尝试。
- `history` 是原始 Session 树上的游标，不复制或重写消息。分支叶节点及 Session 版本共同识别所见历史；仅有 ID 而未验证版本不够。
- `manifest_digest` 将检查点绑定到 [[storage/run_store]] 的解析资源版本。摘要不同意味着执行环境不一致。
- `active_agent_id`、激活技能精确版本、动作引用和预算数据仅保存可序列化控制状态。它们不替代具体动作记录，也不包含模型的隐藏思维过程。
- `expected_latest_id` 防止同一 Run 的检查点链被并发静默覆盖；`fencing_token` 拒绝已失去租约的 Worker。

## 一致性与恢复流程

Runtime 应先重新取得 [[storage/run_store]] 租约，再读取 durable Run、最新检查点、Manifest、Session 游标与动作记录，逐项验证 fencing token、RunState revision、Manifest 摘要及历史位置，最后重建运行对象。Resume 沿用同一 `run_id`，新建 attempt 并关联使用的 checkpoint；任一引用缺失或不一致，应显式中止恢复并报告原因。

检查点写入与 Run 状态更新、Session append 是不同存储写入，不能宣称天然原子。设计需容忍崩溃发生在这些写入之间：通过版本引用识别不完整组合，读取最近一个完全匹配的检查点，或将 Run 标记为需要核对；不得忽略不匹配继续执行。

已进入 `executing` 的外部动作不因存在较早 Checkpoint 就自动重放。按 [[storage/run_store]] 的动作状态规则区分成功、确定失败和 `outcome_unknown`。

## 依赖、失败与实现边界

- 依赖共享 `Database`、[[storage/models/run]]、[[storage/models/session]] 中的引用字段，以及 RunStore 提供的租约/版本事实。RunState 与 checkpoint 字段的唯一语义来源是 [[runtime/state]] 和 [[runtime/checkpoint]]。
- `CheckpointNotFound` 可作为正常的可选读取结果；陈旧版本、LeaseLost、历史游标不匹配和 Manifest 不匹配必须作为显式恢复错误。
- 写入应在单个数据库事务中完成本检查点记录及其本地 CAS；这不意味着 Run、Session 或外部副作用也在同一原子事务内。
- SDK ORM 不建立 `users`、`projects` 或平台发布表。授权仍由平台解析并传入运行时绑定，恢复时必须重新校验其是否仍有效。

## 与当前实现的关系

`Session.entries + parent_id + active_leaf_id` 和 `SessionStore.append(expected_version=...)` 保存的是原始对话树。当前 `Session.status` 和消息树并不记录活动 Agent、动作状态、资源版本或完整运行预算，不能声称支持任意 step 恢复。目标 Checkpoint 是 Runtime 控制状态的独立快照。

## 验证要求

1. 保存后可读取完全相同的 RunState revision、历史游标和 Manifest 摘要。
2. 旧 `expected_latest_id`、旧 fencing token 或已过期租约不能覆盖最新检查点。
3. RunState revision、Session 版本/分支叶节点或 Manifest 摘要不匹配时，恢复明确失败。
4. 模拟 Run 更新与 checkpoint 保存之间崩溃，恢复选择一致版本或拒绝继续，不拼接不兼容状态。
5. Checkpoint 不含不可序列化运行时对象；损坏的序列化数据返回明确错误，不静默回退到默认状态。
6. 对处于 `executing` 的动作恢复时，不因 checkpoint 较旧而再次调用工具。

## 相关

- [[storage/run_store]]
- [[storage/models/run]]
- [[storage/models/session]]
- [[session/turns]]
- [[runtime/运行总览]]
