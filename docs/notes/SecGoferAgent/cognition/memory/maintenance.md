---
tags: [cognition, memory, design, maintenance]
所属模块: src/sec/cognition/memory/maintenance.py
status: implemented
---

# 记忆维护契约（maintenance）

> 对应源码：`src/sec/cognition/memory/maintenance.py`（45 行）
>
> **只有数据契约**：维护的**执行**在 [[cognition/memory/api]] 的 `Memory.maintain()`。

## 三个类型 + 一个常量

```python
_MAX_EPISODE_CHARS = 8000   # 超长消息分段阈值（约 4000 token，对齐 embedding 输入上限）

@dataclass(frozen=True, slots=True)
class MaintenanceTurnResult:
    """单个完整 turn 已提交的索引和整理明细。"""
    start_entry_id: str
    end_entry_id: str
    indexed: int                # 索引了几条消息
    consolidation: ConsolidationResult

@dataclass(frozen=True, slots=True)
class MaintenanceResult:
    """本次维护的来源范围、已提交结果与显式失败信息。"""
    session_id: str
    scope: str
    turns: tuple[MaintenanceTurnResult, ...] = ()
    status: Literal["ok", "failed"] = "ok"
    failed_entry_id: str | None = None
    stage: str | None = None          # source / prepare / commit / keyword
    error: str | None = None

class MemoryMaintenanceError(SecError):
    """维护中止；result 保留此前成功提交的 turn，cause 保留原异常。"""
    def __init__(self, result: MaintenanceResult) -> None: ...
```

## 为什么需要「部分成功」的结果

维护是**逐 turn 提交**的：

```
turn1 ✓ 提交（索引 + 整理 + 进度标记，同一事务）
turn2 ✓ 提交
turn3 ✗ 失败 → 抛 MemoryMaintenanceError，但 result.turns 里有 turn1/turn2
```

**`result.turns` 保留已成功的部分**，调用方可以：

| 选择 | 行为 |
| --- | --- |
| 重试 | `maintain()` 会跳过已标记的 turn（进度已落盘） |
| 放弃 | 已成功的部分有效，不需要回滚 |

**为什么不用「全有或全无」**：一次维护可能处理 10 个 turn，第 9 个失败就丢弃前 8 个
的成果，重试成本高（重复 LLM 抽取）。

## `stage` 字段 —— 失败在哪一步

| stage | 含义 |
| --- | --- |
| `source` | 取未整理的 turn 时失败（session 树问题） |
| `prepare` | 事务外准备（embedding / LLM 抽取）失败 |
| `commit` | 事务内写入失败（冲突/DB 错误） |
| `keyword` | 向量成功但 BM25 同步失败（`KeywordSyncError`） |

**为什么记录 stage**：运维排查时「失败在 prepare 还是 commit」决定重试策略——
prepare 失败可重试，commit 失败可能要人工介入（版本冲突）。

## `_MAX_EPISODE_CHARS = 8000`

超长消息在索引前**分段**（`split_text`）。

| 值 | 依据 |
| --- | --- |
| 8000 字符 | ≈ 4000 token，对齐多数 embedding 模型的输入上限（8192 token） |

**不截断而是分段**：截断会丢信息；分段后每段独立索引，检索能命中任意片段。

## 与 `Memory.maintain` 的分工

```python
注意：maintain() 是 Memory 的方法，定义在 api.py（不在本模块）
# 本模块只有数据契约
class Memory:
    async def maintain(self, session, store, *, scope: str) -> MaintenanceResult:
    turns = session.unconsolidated_turns(scope)       # 取未整理的完整 turn
    for turn in turns:
        records, prepared = await self._prepare_turn(...)   # 事务外
        completed.append(await self._commit_turn(...))      # 事务内
    return MaintenanceResult(session.id, scope, tuple(completed))
```

**本模块只定义返回值**，不参与执行。

## 为什么单独一个文件

原来这 45 行在 `cognition/api.py`（365 行）里。拆出来后：

| | 拆前 | 拆后 |
| --- | --- | --- |
| `api.py` | 355 行（门面 + 契约混在一起） | 338 行（只有 `Memory`） |
| 契约可独立引用 | ❌ 要 import 门面 | ✅ `from ...memory.maintenance import MaintenanceResult` |

## 对应实现

> `src/sec/cognition/memory/maintenance.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 18 | `class MaintenanceTurnResult` | 单个完整 turn 已提交的索引和整理明细。 |
| 28 | `class MaintenanceResult` | 本次维护的来源范围、已提交结果与显式失败信息。 |
| 40 | `class MemoryMaintenanceError` | 维护中止；result 保留此前成功提交的 turn，cause 保留原异常。 |

## 相关

- [[cognition/memory/api]]（`Memory.maintain` 执行）
- [[cognition/memory/consolidation]]（`ConsolidationResult`）
- [[session]]（`unconsolidated_turns`）
