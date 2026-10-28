---
tags: [storage, design, checkpoint]
所属模块: src/sec/storage/checkpoint_store.py
---

# 检查点存储设计

> 对应源码：`src/sec/storage/checkpoint_store.py`

## 职责（先看这个）

**checkpoint_store = 任务的「存档点」**：保存执行状态快照，失败后从中间状态恢复（断点续跑），而不是从头再来。

```python
store = CheckpointStore(db)
await store.save(session_id="s1", state={"step": 3, "done": [...]})
state = await store.load("s1")   # 恢复 → 从 step 3 继续
```

## 核心抽象（重点代码 + 说明）

```python
class CheckpointStore:
    def __init__(self, db: Database): ...

    async def save(self, session_id: str, state: dict[str, Any]) -> None: ...
    async def load(self, session_id: str) -> dict[str, Any] | None: ...
    async def clear(self, session_id: str) -> None: ...
```

- **快照内容**：执行状态（`state` 状态 + 已执行步骤 + 工作记忆）
- **写入时机**：每步执行后（由 [[loop]] 触发，P2 后期）
- **清理**：完成或过期后 `clear`，控制存储膨胀

## 关键决策

### 决策：快照存 JSON 序列化的状态字典，而非结构化字段

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. JSON 状态字典 | state 存 JSON 字符串 | 灵活，状态结构变化不改表 | 难精细查询 | 中 |
| B. 结构化字段 | 每个状态字段一列 | 可精细查询 | 状态变化要改表 | 低 |

**选择 A**。执行状态（步骤、中间结论）结构多变，JSON 序列化灵活，与 [[models]] 的消息序列化思路一致。

## 参考分析（开源框架）

| 框架 | 检查点 | 借鉴点 |
| --- | --- | --- |
| **LangGraph** | checkpoint 机制（断点续跑） | 状态快照 + 恢复 |

本设计借鉴 LangGraph 的 checkpoint 思路，用 JSON 序列化状态快照。

## 相关

- [[engine]] / [[models]]（依赖）
- [[state]]（状态机，快照内容）
- [[loop]]（每步后写检查点，P2 后期）
- [[通用Agent SDK架构]]
- [[项目目录结构]]
