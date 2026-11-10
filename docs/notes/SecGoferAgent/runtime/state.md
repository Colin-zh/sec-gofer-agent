---
tags: [runtime, design, state, decided-not-to-implement]
所属模块: —（决定不做，代码未建）
status: rejected; decided not to implement (see architecture §2.7)
---

# RunState（目标契约）

> ❌ **已决定不实现**（理由见 [[Sec-Gofer-Agent架构]] §2.7「不迁移决策」）。
> 本文只保留设计讨论，**不会被实现**；不要据此以为 SDK 有这些能力。

> **目标接口，尚未实现。** Session 状态机和消息树属当前 Session 路径，见 [[session/state]]、[[session/session]]。
>
> 以下代码片段仅用于解释目标类型边界；不可直接运行，也不代表当前 SDK 导出。

## 职责 / 不负责

RunState 是**单次执行控制状态**：当前阶段/turn/step、活动 Agent、预算计数、checkpoint/action 引用、等待/取消等控制信息。它不存原始对话正文；Session 继续作为完整交互历史。两者需要通过 stable IDs 和位置引用关联，而非合并成一条“万能状态”。

## 类型契约

```python
from dataclasses import dataclass
from typing import Literal

RunPhase = Literal["created", "resolving", "running", "waiting",
                   "completed", "failed", "cancelled"]

@dataclass(frozen=True, slots=True)
class RunState:
    run_id: str
    active_attempt_id: str
    revision: int
    phase: RunPhase
    active_agent_id: str
    turn: int
    step: int
    budget: "BudgetState"
    checkpoint_id: str | None = None
    last_action_id: str | None = None
```

写入用 revision/CAS，迁移由唯一 transition policy 校验。记录每次有意义的状态推进，但大文本/工具参数放 Session 或 ActionRecord 的相应持久化对象。

## 调用流与一致性

Runner 创建稳定 run state，并在每次执行时设置新的 `active_attempt_id` → resolver/assembly/loop 在边界推进 phase 和 revision → loop 引用 checkpoint/action IDs → runner 写终态。跨 worker 更新必须带当前 lease fencing token。Session 的新消息先持久化成功，再推进引用它的历史位置；不能出现 state 指针领先于历史的窗口。

## 错误与恢复

非法 phase 迁移、revision 冲突、陈旧 fence 都是显式冲突错误。读到未知 schema/phase 不可默认成 `running`；需要版本迁移或停止恢复。RunState 丢失时不得只凭 Session 末条消息猜测工具是否执行。

## 可测验收

- 每个 phase 的合法迁移表都测试，任一未列出的跃迁拒绝。
- 两个并发更新同一 revision 时只允许一个 CAS 成功。
- Session 内容增长不会导致 RunState 负载按消息正文线性增长。
- 制造 Session 写入失败，state 的历史位置不前移。
- stale fencing token 更新任意状态字段均被拒绝。
- 同一 run 的恢复保留 run ID 并轮换 attempt ID；旧 attempt 记录可查且不能覆盖当前 attempt。

## 相关

- [[runtime/runner]]
- [[runtime/manifest]]
- [[runtime/checkpoint]]
- [[runtime/actions]]
- [[session/state]]
- [[session/会话总览]]
