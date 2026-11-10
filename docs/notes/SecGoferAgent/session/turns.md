---
tags: [session, design, target, decided-not-to-implement]
所属模块: —（决定不做，代码未建）
status: rejected; decided not to implement (see architecture §2.7)
---

# Turn 边界设计（目标）

> ❌ **已决定不实现**（理由见 [[Sec-Gofer-Agent架构]] §2.7「不迁移决策」）。
> 本文只保留设计讨论，**不会被实现**；不要据此以为 SDK 有这些能力。

> **目标模块，尚未实现；下列代码是示意，不可直接运行。** 当前相关逻辑在 `src/sec/session/session.py`，turn 标记稀疏地存于 message metadata。迁移必须保留现有来源契约，不能新增必须为每条消息生成的 turn 记录。

## 职责与边界

`turns.py` 从当前分支的原始 `SessionEntry` 序列识别任务 turn 起点、正常完成边界、待完成任务及尚未整理的完整 turn。它只解释框架保留的 metadata，不负责运行控制、模型步骤或 Run 状态。

| 概念 | 存放位置 | 含义 |
| --- | --- | --- |
| 原始消息及分支 | Session 树 / Message JSON | 对话事实来源 |
| Turn 起止标记 | 有标记消息的 `metadata["sec.turn"]` | 稀疏来源边界 |
| Run phase / 当前 Agent / action | RunState / RunStore | 单次执行控制 |
| 可恢复执行位置 | Checkpoint + Session cursor | 运行恢复 |

## 现有来源格式

新任务起点附在真实任务输入 UserMessage 上：

```python
message = replace(
    Message.user(text),
    metadata={"sec.turn": {"start": True}},
)
```

成功结束的标记附在最终 AssistantMessage 上：

```python
metadata = {
    "sec.turn": {
        "start_entry_id": start_entry_id,
        "consolidated": False,  # 可选；若存在必须严格为 bool
        "scope": "user-scope",  # 可选；若存在必须为非空字符串
    }
}
```

`start_entry_id` 必须指向当前路径上尚未完成的任务起点；只有 assistant 正常停止、没有待执行 tool uses 的边界才算完整。标记可不存在：旧消息和 steering 消息不会因此变成非法，也不需要伪造空 turn。`consolidated` / `scope` 是来源维护状态，不是 turn 表字段。

## 目标类型化接口

```python
from dataclasses import dataclass
from typing import Protocol

from sec.storage.session_store import SessionEntry


@dataclass(frozen=True, slots=True)
class Turn:
    start: SessionEntry
    entries: tuple[SessionEntry, ...]
    end: SessionEntry


class TurnIndex(Protocol):
    def complete(self, path: tuple[SessionEntry, ...]) -> tuple[Turn, ...]: ...
    def pending_start(
        self, path: tuple[SessionEntry, ...]
    ) -> SessionEntry | None: ...
    def unconsolidated(
        self, path: tuple[SessionEntry, ...], *, scope: str
    ) -> tuple[Turn, ...]: ...
```

这是目标纯读取接口；`Session` 可保留既有方法作为兼容门面，委托给该模块。维护写入/事务的唯一契约归 [[cognition/memory/maintenance]]；Session 侧只有在其持久化成功后才同步替换内存节点，避免 SQL 失败污染当前对象。此页不重述学习候选、事实冲突或 Knowledge 发布策略。

## 依赖与错误

- 依赖 `SessionEntry`、消息类型以及 `Session.collect(stop_at_first_kept=False)` 提供的当前分支原始路径；不依赖 SQLAlchemy、RunStore 或 LLM。
- 非法结构化 `sec.turn` 值、结束标记指错任务、跨 scope 来源冲突均显式抛 `ValueError` 或专用领域错误。
- 缺少 `sec.turn` 是兼容的稀疏情形，不自动补写；普通对话、system、summary 节点不被误识别为任务起止。
- `unconsolidated(scope=...)` 校验 scope 非空，并拒绝将已绑定另一用户 scope 的来源重复整理。

## 与现有源码映射

现有 `Session.start_turn()` 写 `{"start": True}`；`_turn_path()` 校验起点和结束 metadata、返回完整来源节点；`complete_turns()`、`pending_turn_start()`、`unconsolidated_turns(scope)` 提供上层读取。SessionStore 序列化完整 message JSON，因此 metadata 仍随原消息持久化；模型层没有 `turns` 表。

拆出模块时保留这些方法的返回类型、校验和错误行为，除非另有显式兼容迁移。它们只判断历史 turn 完成度，不代表恢复执行在任意工具调用点安全。

## 验证要求

1. 无 `sec.turn` 的历史可遍历且不产生虚构任务边界。
2. 一个有效 User start 与正常 final Assistant end 组成一个 turn，原节点 ID / 消息序列保留。
3. 错误 start 类型、重复/未知 start ID、工具调用结束消息和非 bool consolidated 都被拒绝。
4. 新 start 可覆盖尚未完成任务的待处理起点，但不能让结束标记跨到前一个任务。
5. 切换 active branch 后只按当前分支计算 turn；压缩摘要不删除原始链也不伪造结束标记。
6. SessionStore 序列化/恢复后 turn metadata 一致；DB 更新失败不会先修改共享内存节点。

## 相关

- [[session/session]]
- [[session/state]]
- [[storage/models/session]]
- [[storage/checkpoint_store]]
- [[cognition/记忆总览]]
