---
tags: [apps, server, design, runtime]
所属模块: —（规划中，代码未建）
status: planned
---

# RunManager（后台 agent 任务）

> **⏸ 规划中。** 这是 server 的核心——没有它，HTTP 请求会被 agent 阻塞几分钟。

## 职责

管理「**进行中的 agent run**」：启动 / 取消 / 事件桥 / 收尾。

**为什么必须有**：`run_definition()` 是分钟级 async 任务，HTTP 请求不能等它。
所以 API 立即返回 `run_id`，真正的执行在后台 task 里。

## 契约

```python
@dataclass(frozen=True, slots=True)
class RunHandle:
    run_id: str
    session_id: str
    bus: EventBus          # 前端订阅的事件源


class RunManager:
    """一个 session 同时只允许一个 run（乐观锁之外的第二道保险）。"""

    async def start(
        self,
        *,
        session_id: str,
        task: str,
        definition: AgentDefinition,
        settings: Settings,
        user_id: str,
        resume: bool = False,      # True = 审批后继续 / 断点续跑
    ) -> RunHandle: ...

    async def cancel(self, run_id: str) -> None: ...
    async def wait(self, run_id: str) -> RunResult: ...
    def bus(self, run_id: str) -> EventBus | None: ...
    def active(self, session_id: str) -> RunHandle | None: ...
```

## 关键实现点

### ① 一个 session 同时只有一个 run

```python
_lock = asyncio.Lock()
_active: dict[str, RunHandle] = {}      # session_id -> handle

async def start(self, *, session_id: str, ...) -> RunHandle:
    async with self._lock:
        if session_id in self._active:
            raise ConflictError(f"session {session_id!r} is already running")
        handle = RunHandle(run_id=new_id(), session_id=session_id, bus=EventBus())
        self._active[session_id] = handle
        self._tasks[handle.run_id] = asyncio.create_task(self._drive(handle, ...))
        return handle
```

**为什么需要**：SDK 的 `run()` 对同一 session 并发会撞乐观锁（`store.append` 的
`expected_version`）。但报错发生在**中途**——已经花掉的 token 收不回。
所以要在**入口**拦住。

### ② 事件桥：`attach()` + WS

```python
async def _drive(self, handle, *, definition, task, settings, ...) -> None:
    attach(handle.bus)                    # metrics + tracing + otel，一条命令
    try:
        result = await run_definition(
            definition, task,
            settings=settings,
            resolver=DefaultToolResolver(),
            host=HostResources(...),
            store=self._store,
            bus=handle.bus,
            session_id=handle.session_id,
            user_id=handle.user_id,
        )
        await self._finalize(handle, result)
    except asyncio.CancelledError:
        await self._finalize(handle, cancelled=True)
        raise
    finally:
        self._active.pop(handle.session_id, None)
        self._tasks.pop(handle.run_id, None)
```

`attach()` 是 SDK 的一体化入口（metrics + tracing + OTel），server 不用分别挂。

### ③ 取消

```python
async def cancel(self, run_id: str) -> None:
    task = self._tasks.get(run_id)
    if task is None:
        return                          # 已经结束，幂等
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
```

SDK 对 `CancelledError` 的处理：给未完成的 tool_use 补 `cancelled` 结果 + session 转
`CANCELLED`（见 [[runtime/loop]]）。所以 server 只需要 `task.cancel()`。

### ④ 审批后继续

```python
async def resume_after_approval(self, *, session_id: str, task: str, ...) -> RunHandle:
    """approve/deny 之后必须重新 run()——SDK 的 approve 只写 tool_result。"""
    return await self.start(session_id=session_id, task=task, resume=True, ...)
```

判据在 SDK 侧（`session.status == RUNNING and _last_is_tool_result(session)`），
server 只要**再调一次 `run()`** 就会自动接上。

## 不做的

| 能力 | 理由 |
| --- | --- |
| 持久化 run 队列（Redis / DB） | 那是平台；SDK 明确不做（`runtime/state.py` rejected） |
| 进程重启后自动恢复 RUNNING | 会在重启后突然烧钱；改成前端提示「续跑」 |
| 多 worker 共享 run 状态 | 同上 |

## 相关

- [[SecGoferServer/服务总览]]（边界与决策）
- [[SecGoferServer/ws]]（消费 `handle.bus`）
- [[runtime/runner]]（`run()` 的 `resume_turn` 判据）
- [[runtime/loop]]（取消时的 `cancelled` tool_result）
