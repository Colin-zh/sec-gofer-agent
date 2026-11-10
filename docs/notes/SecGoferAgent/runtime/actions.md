---
tags: [runtime, design, actions, decided-not-to-implement]
所属模块: —（决定不做，代码未建）
status: rejected; decided not to implement (see architecture §2.7)
---

# ActionRecord 与恢复（目标契约）

> ❌ **已决定不实现**（理由见 [[Sec-Gofer-Agent架构]] §2.7「不迁移决策」）。
> 本文只保留设计讨论，**不会被实现**；不要据此以为 SDK 有这些能力。

> **目标接口，尚未实现。** 当前 loop 的 tool call/result 时序见 [[runtime/loop]]；本契约补足跨崩溃副作用语义。
>
> 以下代码片段仅用于解释目标类型边界；不可直接运行，也不代表当前 SDK 导出。

## 职责 / 不负责

ActionRecord 记录一个外部动作从准备到已知结果的持久生命周期。状态必须区分 `prepared`、`executing`、`succeeded`、`failed`、`outcome_unknown`。它不声称外部服务与本地数据库可以原子提交，也不承诺通用 exactly-once。

## 类型契约

```python
from dataclasses import dataclass
from typing import Literal

ActionStatus = Literal[
    "prepared", "executing", "succeeded", "failed", "outcome_unknown"
]

@dataclass(frozen=True, slots=True)
class ActionRecord:
    action_id: str
    run_id: str
    attempt_id: str
    tool_use_id: str
    tool_revision: str
    status: ActionStatus
    idempotency_key: str | None
    result_ref: str | None = None
    error_code: str | None = None
    fence: int = 0
```

参数/结果按数据最小化与审计策略外置或脱敏存储；record 保存稳定引用。每次状态迁移使用 CAS/fencing，`succeeded`/`failed` 是已知终态，不能从中回退至 executing。

## 执行与恢复顺序

先写 `prepared` → 写 `executing` 和当前 fence → 发起外部调用 → 收到结果并持久化 → 再向 RunState/checkpoint 推进。若调用后进程崩溃或超时，无法证明副作用未发生时必须标为 `outcome_unknown`。恢复只能：调用工具提供的可靠查询/对账接口；在明确幂等键契约下进行幂等确认；或等待人工决策。不得盲目重复非幂等调用。

Lease + fencing 防止旧 worker 写入新的本地结果；它本身不能撤销旧 worker 已发出的外部副作用。可确认的外部副作用在 resolver/assembly 阶段还需符合工具访问策略。

## 错误与可测验收

- 在调用前崩溃：action 仍为 `prepared`，恢复可在获授权后启动一次。
- 在请求发送后、回执持久化前崩溃：状态恢复为/保守标记 `outcome_unknown`，调用计数不增加。
- 幂等 key 相同的 retry 由外部工具契约验证为同一操作；没有幂等保证时执行器不重放。
- 旧 fence 的结果提交被拒绝；新 owner 将 action 留在未知状态并走核对。
- 错误分类保留可诊断 code，不把超时包装成确定失败。

## 相关

- [[runtime/loop]]
- [[runtime/state]]
- [[runtime/checkpoint]]
- [[runtime/manifest]]
- [[tools/executor]]
- [[runtime/loop]]（当前行为）
