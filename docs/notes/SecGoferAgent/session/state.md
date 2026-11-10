---
tags: [session, design, state]
所属模块: src/sec/session/state.py
status: current implementation; target Runtime migration pending
---

# Session 状态兼容设计

> 对应源码：`src/sec/session/state.py`

## 职责（先看这个）

**当前源码**：`SessionStatus` 和 `can_transition()` 保存在 session 包中，状态值覆盖一次入口执行生命周期。此表是历史实现行为，不定义目标 durable Run。目标 Run 跨 resume 保留 identity，每次执行生成独立 attempt；控制状态由 Runtime `RunState` 管理，迁移尚未实现，见 [[runtime/state]] 与 [[runtime/运行总览]]。

当前 `Session` 持有 `status: SessionStatus`；源码提供 `can_transition(source, target)` 合法性判断。不要把这段状态表或 Runtime 目标 RunState API 当作持久 Run/attempt 存储。

## 核心抽象（重点代码 + 说明）

### 1. SessionStatus 枚举

```python
# 当前实现摘录
class SessionStatus(StrEnum):
    IDLE = "idle"                    # 初始，run 未开始
    RUNNING = "running"              # run 执行中
    WAITING_INPUT = "waiting_input"  # 审批挂起（policy ask）
    DONE = "done"                    # run 正常结束
    FAILED = "failed"                # run 异常
    CANCELLED = "cancelled"          # 外部取消
```

### 2. 迁移表与源码校验函数

```python
# 当前实现摘录：源码的 helper 是 can_transition，不是 Session.transition()
_ALLOWED: dict[SessionStatus, frozenset[SessionStatus]] = {
    SessionStatus.IDLE: frozenset({SessionStatus.RUNNING, SessionStatus.CANCELLED}),
    SessionStatus.RUNNING: frozenset({
        SessionStatus.DONE,
        SessionStatus.FAILED,
        SessionStatus.CANCELLED,
        SessionStatus.WAITING_INPUT,
    }),
    SessionStatus.WAITING_INPUT: frozenset({
        SessionStatus.RUNNING,
        SessionStatus.CANCELLED,
    }),
    SessionStatus.DONE: frozenset({SessionStatus.RUNNING}),
    SessionStatus.FAILED: frozenset({SessionStatus.RUNNING}),
    SessionStatus.CANCELLED: frozenset({SessionStatus.RUNNING}),
}

def can_transition(source: SessionStatus, target: SessionStatus) -> bool:
    return target in _ALLOWED.get(source, frozenset())
```

`can_transition()` 仅判断迁移合法性；状态更新由调用方完成。当前源码没有文档中曾写过的 `Session.transition()` 方法。

### 3. PendingApproval（待审批工具调用）

```python
@dataclass(frozen=True, slots=True)
class PendingApproval:
    tool_use_id: str                          # 工具调用 ID
    name: str                                 # 工具名
    arguments: dict[str, Any]                 # 原调用参数
    suggestion: dict[str, Any] | None = None  # 模型建议的替代参数（approve 可采纳）
```

`WAITING_INPUT` 状态的配套数据结构：policy `ask` 挂起时，把待审批的工具调用入队（`Session.pending_approval`）+ 落盘（`SessionRow.pending_approval` JSON）。

| 阶段 | 动作 | 位置 |
| --- | --- | --- |
| 入队 | `ask` 时构造 + 追加到 `session.pending_approval` | [[api]] 的 `_suspend` |
| 落盘/恢复 | JSON 序列化到 `SessionRow.pending_approval` | [[session_store]] |
| 出队 | `approve()/deny()` 按 `tool_use_id` 找到并移除 | [[runner]] |
| 采纳建议 | `approve(..., arguments=suggestion)` 按修改后参数执行 | [[runner]] |

只存「重放工具调用」所需最小信息（ID + 名字 + 参数 + 建议）；`approve` 时从 registry 重新查工具注解，避免冗余。`frozen + slots` 保证审批内容不可变、不篡改。

## 关键决策

### 当前实现决策：状态机覆盖 run 级，不匹配 loop 的 turn/step

双层 [[loop]]（外层 turn + 内层 step）在 `RUNNING` 内部推进，turn/step 是**事件**（turn_start/turn_end），不是状态。状态只在 run 级变化：

| 状态 | 对应位置 |
| --- | --- |
| IDLE → RUNNING | runner 开始 run（调用 run_loop 前） |
| RUNNING | run_loop 整个执行期（外层+内层） |
| RUNNING → DONE | run_loop 正常返回（外层 break） |
| RUNNING → FAILED | run_loop 抛异常 |
| RUNNING → CANCELLED | 外部取消 |
| RUNNING ⇄ WAITING_INPUT | 审批挂起（policy ask，非 loop 内） |
| DONE → RUNNING | 续跑（新一轮 run，会话可多次运行） |
| FAILED → RUNNING | 重试 |

### 决策 2：显式迁移表，拒绝非法跳转

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 自由赋值 | 状态随便改 | 简单 | 非法状态、脏数据 |
| B. 迁移表 | 显式声明合法迁移 | 非法跳转被拒 | 维护迁移表 |

**选择 B**。状态是断点续跑的关键，非法迁移会导致恢复错误。

> 注：DONE/FAILED/CANCELLED 不是「永久终态」——会话可多次 run，结束后可回到 RUNNING 续跑/重试。

## 参考分析（开源框架）

| 框架 | 状态机 | 借鉴点 |
| --- | --- | --- |
| **LangGraph** | 图状态机 | 状态 + 迁移 |
| **状态机模式**（通用） | 显式迁移表 | 合法迁移声明 |

本设计用枚举 + 迁移表，足够 run 生命周期（不引入状态机框架）。

## 目标迁移边界

「跑到哪」由 session 树隐含（每条消息 append 落盘），**没有**独立的 `RunState`；同一 Run 恢复时保留 identity，并新建 attempt。RunStore 负责状态持久化与 fencing。Session 继续保存原始消息树和历史分支。当前 `SessionStatus` 只作为迁移前兼容字段，不是 durable action log，也不提供 lease/CAS 的 Run 恢复保证。非法旧状态仍应显式报错，不可静默映射为目标状态。

## 对应实现

> `src/sec/session/state.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 14 | `class PendingApproval` | 待审批的工具调用（policy ask 挂起时入队）。 |
| 23 | `class SessionStatus` | 会话状态（run 级）。 |
| 51 | `def can_transition` | 判断 source -> target 是否合法。 |

## 相关

- [[session]]（Session.status 用本状态机）
- [[runner]]（run 生命周期驱动状态迁移）
- [[loop]]（RUNNING 内部，turn/step 事件不改变状态）
- [[state]]（状态机，FAILED 标记崩溃，恢复 = 重新调模型）
- [[policy]]（审批挂起 → WAITING_INPUT）
- [[会话总览]]
- [[storage/run_store]]
- [[storage/checkpoint_store]]
- [[runtime/运行总览]]
- [[会话总览]]
