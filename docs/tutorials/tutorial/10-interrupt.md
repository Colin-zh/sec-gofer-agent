# 第 10 课：中断与恢复

> 📁 代码：`tutorial/10-interrupt.py`
> ⏱ 15 分钟

## 🎯 目标

用户点「停止」时，**不损坏会话**，并且能**接着跑**。

这件事看起来简单，但漏一步就会让下次请求失败 400。

---

## 🔀 存储后端：为什么这课用 `in_memory`

中断演示只需要「会话不坏 + 能续跑」，用内存后端就够：

```python
store = SessionStore("in_memory")
```

**想验证落库版本**，换成：

```python
db_url = settings.database_url or "sqlite+aiosqlite:///:memory:"
store = SessionStore("database", Database(db_url))
```

行为完全一致（中断语义在循环里，跟存储无关）。**但要注意**：这课在**线程里**
`run_sync`（模拟另一个调用方），每个线程一个新事件循环——数据库连接池跨循环
会重建，比内存慢很多，还容易把「中断时序」测成 flaky。

**所以这课刻意用内存**：把变量减到一个。

---

## 📝 代码

```python
import threading

cancel = threading.Event()

def run_in_thread():
    result = agent.run_sync(
        "用 slow_step 睡 30 秒",
        settings=settings,
        store=store,
        cancel=cancel,          # ← 中断标志
    )

thread = threading.Thread(target=run_in_thread)
thread.start()
time.sleep(3)
cancel.set()                    # ← 请求中断
thread.join()
```

实测：

```
① 3 秒到，发送中断信号
② 返回：cancelled=True
   session_id=01a1b96695c6...
③ session 状态：cancelled（应为 CANCELLED）

④ 续跑回答： 已睡 30 秒。
   消息数： 4
```

---

## 🔍 逐行讲

### 代码 1：`cancel` 是一个 `threading.Event`

```python
cancel = threading.Event()
agent.run_sync(..., cancel=cancel)
cancel.set()        # 请求中断
```

**为什么用 `threading.Event` 而不是 `asyncio.Event`**：
工具可能在**线程池**里跑（同步工具走 `to_thread`），`threading.Event` 跨线程安全。

### 代码 2：中断后必须做的 **5 件事**

| # | 保证 | 漏了会怎样 |
| --- | --- | --- |
| 1 | 未完成的 `tool_use` 补一条 `tool_result(cancelled)` | **下次请求 provider 返回 400** |
| 2 | `session.status = CANCELLED` | 无法续跑（状态机不认） |
| 3 | dispatch `tool_execution_end(is_error=True)` | tracing 的 tool span 永久悬空、metrics 不计数 |
| 4 | `result.cancelled = True` | 调用方分不清「正常结束」和「被中断」 |
| 5 | 已完成的消息保留落盘 | 无法续跑 |

**第 1 条是根因**：provider 下次请求会校验「每个 `tool_calls` 都有对应 `tool` 消息」。
`assistant(tool_use)` 有了但 `tool_result` 没有 → **400 Bad Request**，整条会话报废。

### 代码 3：两条中断路径都要处理

```python
# 路径 ①：协作式（cancel.is_set()）—— 在循环里检查
while steps < max_steps:
    if _cancelled():
        end_reason = "cancelled"
        # 给每个 pending tool_use 补一条 tool_result(cancelled)
        break

# 路径 ②：强制（asyncio.CancelledError）—— 在调用层捕获
try:
    await _dispatch_tools(...)
except asyncio.CancelledError:
    # 同样补 cancelled 结果，再抛
    raise
```

**为什么两条都要**：

| 路径 | 触发 |
| --- | --- |
| 协作式 | `cancel.set()`（用户点停止） |
| 强制 | `task.cancel()`（超时控制、服务关闭） |

`CancelledError` 是 `BaseException`（不是 `Exception`），**`except Exception` 抓不到**——
所以 `runner` 里单独捕：

```python
try:
    ...
except asyncio.CancelledError:
    session.transition(SessionStatus.CANCELLED)
    await store.update_status(session.id, str(session.status))
    raise
```

### 代码 4：`CANCELLED` 是独立状态，不是 `FAILED`

| 状态 | 含义 |
| --- | --- |
| `FAILED` | 出错了 |
| `CANCELLED` | 用户主动停 |
| `WAITING_INPUT` | 等审批 |

**为什么要区分**：`CANCELLED` 的会话可以**无条件续跑**；`FAILED` 要先看错误原因。

### 代码 5：续跑条件

```python
# runner 内部判断，调用方不用管
resume_turn = (
    session.status in (SessionStatus.FAILED, SessionStatus.CANCELLED)
    and session.pending_turn_start() is not None
) or (
    session.status == SessionStatus.RUNNING
    and session.pending_turn_start() is not None
    and _last_is_tool_result(session)     # 审批恢复
)
```

**三种续跑场景**：

| 状态 | 场景 |
| --- | --- |
| `FAILED` | 上次出错 |
| `CANCELLED` | 上次被中断 |
| `RUNNING` + 末尾是 `tool_result` | 审批后继续 |

### 代码 6：工具侧的行为差异

| 工具 | 中断延迟 | 机制 |
| --- | --- | --- |
| 普通 `def` / `async def` | 取决于检查点 | `ctx.cancel.is_set()` **协作式** |
| `isolated=True`（子进程） | ~1ms | `terminate()` **硬停** |

**同步工具无法被强行中断**——线程不可 kill。要硬停就用 `isolated=True`。

```python
@tool(isolated=True, timeout=30)
def run_untrusted_code(code: str) -> str:
    ...
```

**代价**：`isolated=True` 每次 spawn 子进程（实测 92ms–1.6s），只给 >10s 的工具用。

---

## ✋ 练习

### 练习 1：验证「中断后能续跑」（3 分钟）

跑一遍，确认 `cancelled=True` 后，用同一个 `session_id` 再跑一次。

**观察**：第二次正常执行（看消息数增加）。

### 练习 2：故意不补 `tool_result` 会怎样（思考题）

如果中断时没补 `tool_result`，下次请求会：

```
openai.BadRequestError: 400 - Messages with role 'tool' must be a response to a
preceding message with 'tool_calls'
```

**这就是为什么框架要帮你补。**

### 练习 3：用 `isolated=True` 硬停（5 分钟）

```python
@tool(read_only=True, isolated=True, timeout=5)
def slow_isolated(seconds: float) -> str:
    """子进程里的慢任务。"""
    import time
    time.sleep(seconds)
    return f"slept {seconds}"
```

**注意**：`isolated=True` 的工具必须是**模块级函数**（闭包无法 pickle）。

---

## ⚠️ 常见坑

### 坑 1：`CancelledError` 被吞掉

**症状**：中断后 `session.status` 还是 `RUNNING`。

**原因**：用了 `except Exception`（`CancelledError` 是 `BaseException`，抓不到）。

### 坑 2：`isolated=True` 的闭包报错

```
ValueError: isolated tool 'xxx' must be a module-level function
(closures and lambdas cannot be sent to a subprocess)
```

**解决**：把工具函数挪到模块级（不能捕获外部变量）。

### 坑 3：中断后 `metrics` 里工具计数不对

**原因**：漏了 `tool_execution_end(is_error=True)`。

**当前已处理**：中断路径会 dispatch 这个事件。

---

## 📌 小结

1. **中断必须补 `tool_result(cancelled)`**——否则下次请求 400
2. **`CANCELLED` ≠ `FAILED`**——`CancelledError` 是 `BaseException`，要单独捕
3. **同步工具只能协作式中断**；硬停要 `isolated=True`（有 spawn 代价）

---

## 下一课

第 11 课：**观测与成本**——知道钱花在哪，才能优化。
