---
tags: [runtime, design, checkpoint, decided-not-to-implement]
所属模块: —（决定不做，代码未建）
status: rejected; decided not to implement (see architecture §2.7)
---

# Checkpoint（目标契约）

> ❌ **已决定不实现**（理由见 [[Sec-Gofer-Agent架构]] §2.7「不迁移决策」）。
> 本文只保留设计讨论，**不会被实现**；不要据此以为 SDK 有这些能力。

> **目标接口，尚未实现。** 当前 Session 快照与失败续跑不等同于此处的可恢复执行快照；当前行为见 [[runtime/runner]]、[[session/session]]。
>
> 以下代码片段仅用于解释目标类型边界；不可直接运行，也不代表当前 SDK 导出。

## 职责 / 不负责

Checkpoint 是有版本的 run 快照，指明安全继续执行的持久化位置。它包含 run/state/manifest 版本引用、durable history position、已激活技能精确版本、action refs、预算/重试计数和必要的公开控制数据。不保存 provider/tool functions、连接、协程、隐藏模型推理或未审计的临时 Python 对象。

## 类型契约

```python
from dataclasses import dataclass

@dataclass(frozen=True, slots=True)
class Checkpoint:
    checkpoint_id: str
    run_id: str
    created_by_attempt_id: str
    schema_version: int
    state_revision: int
    manifest_digest: str
    history_position: str
    activated_skills: tuple["PinnedResource", ...]
    action_ids: tuple[str, ...]
    budget: "BudgetState"
```

`history_position` 必须对应已持久化的 Session 树/事件位置；快照版本单调增加。Resume 以 checkpoint 为控制位置，以 Session 读取完整历史，不复制 message bodies。

## 创建、恢复与一致性

Loop 先持久化所有引用对象，再创建 checkpoint，最后 CAS 推进 RunState 指针。恢复时 Runner 取得 lease/fence → 校验 schema、manifest digest、history position 和 action 状态 → 重建运行依赖 → 交给 loop。任何缺项或引用不一致都停机报错，不靠“尽量恢复”猜测。

## 错误与可测验收

- 指向未落盘消息的位置不能创建 checkpoint。
- checkpoint 指向不存在 action 或不同 manifest 时恢复拒绝。
- 在状态指针推进前崩溃，可恢复到前一完整 checkpoint；推进后崩溃可读取新快照。
- JSON roundtrip 不包含 callable/client；所有 tuple 字段保持顺序和唯一性要求。
- checkpoint schema 升级有显式迁移测试；未知新版本拒绝读入。

## 相关

- [[runtime/state]]
- [[runtime/manifest]]
- [[runtime/actions]]
- [[runtime/runner]]
- [[session/session]]
