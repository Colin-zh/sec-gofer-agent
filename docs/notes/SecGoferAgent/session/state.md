---
tags: [session, design, state]
所属模块: src/sec/session/state.py
---

# 状态机设计

> 对应源码：`src/sec/session/state.py`

## 职责（先看这个）

**state = 一次 run 的「生命周期状态机」**（run 级），对齐 [[runner]] 层，不纠缠 [[loop]] 内部。

```python
session.status == SessionStatus.RUNNING        # run 执行中
await session.transition(SessionStatus.DONE)   # run 完成（非法迁移报错）
```

## 核心抽象（重点代码 + 说明）

### 1. SessionStatus 枚举

```python
class SessionStatus(StrEnum):
    IDLE = "idle"                    # 初始，run 未开始
    RUNNING = "running"              # run 执行中
    WAITING_INPUT = "waiting_input"  # 审批挂起（policy ask）
    DONE = "done"                    # run 正常结束
    FAILED = "failed"                # run 异常
    CANCELLED = "cancelled"          # 外部取消
```

### 2. 迁移表（显式声明合法迁移）

```python
_ALLOWED: dict[SessionStatus, set[SessionStatus]] = {
    IDLE:          {RUNNING, CANCELLED},
    RUNNING:       {DONE, FAILED, CANCELLED, WAITING_INPUT},
    WAITING_INPUT: {RUNNING, CANCELLED},
    DONE:          {RUNNING},            # 续跑（新一轮）
    FAILED:        {RUNNING},            # 重试
    CANCELLED:     {RUNNING},            # 重新开始
}

def transition(self, target: SessionStatus) -> None:
    if target not in _ALLOWED[self.status]:
        raise ValueError(f"非法迁移: {self.status} -> {target}")
```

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

### 决策 1：状态机是 run 级，不匹配 loop 的 turn/step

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

## 相关

- [[session]]（Session.status 用本状态机）
- [[runner]]（run 生命周期驱动状态迁移）
- [[loop]]（RUNNING 内部，turn/step 事件不改变状态）
- [[state]]（状态机，FAILED 标记崩溃，恢复 = 重新调模型）
- [[policy]]（审批挂起 → WAITING_INPUT）
- [[会话总览]]
- [[会话总览]]
