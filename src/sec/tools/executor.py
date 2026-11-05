"""工具执行器：本地执行 / 子进程执行（isolated）+ 运行时上下文。

一个工具「怎么执行」由执行器决定，`Tool` 只持有 `executor` 引用：

- `LocalExecutor`：同进程（async 直接 await，sync 跑线程池）
- `IsolatedExecutor`：子进程（可 terminate 硬停、崩溃隔离，事件桥回传 span）

见 docs/notes/SecGoferAgent/tools/executor.md。
"""

from __future__ import annotations

import asyncio
import contextvars
import functools
import inspect
import multiprocessing as mp
import pickle
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any, Protocol

from sec.messages.content import ToolResultContent


@dataclass(frozen=True, slots=True)
class ToolContext:
    """执行器运行时上下文（最小必要注入）。

    工具内部通过 `current_tool_context()` 获取，不需要写在函数签名里。
    """

    session: Any = None
    progress: Any = None  # ProgressSink（可选）
    cancel: Any = None  # threading.Event（协作式取消）
    tool_use_id: str | None = None
    bus: Any = None  # EventBus（span 打点）


_CURRENT_CONTEXT: contextvars.ContextVar[ToolContext | None] = contextvars.ContextVar(
    "sec_tool_context", default=None
)


def current_tool_context() -> ToolContext | None:
    """当前工具执行的上下文（不在工具内时为 None）。

    同步/异步工具都可调用：`to_thread` 已用 `copy_context` 传播。
    """
    return _CURRENT_CONTEXT.get()


class ToolExecutor(Protocol):
    """工具执行器协议：统一入口。"""

    async def run(
        self,
        arguments: dict[str, Any],
        context: ToolContext,
    ) -> ToolResultContent: ...


class LocalExecutor:
    """本地函数执行器（同步函数跑线程，异步函数直接 await）。"""

    def __init__(self, function: Callable[..., Any]) -> None:
        self._function = function

    async def run(
        self,
        arguments: dict[str, Any],
        context: ToolContext,
    ) -> ToolResultContent:
        token = _CURRENT_CONTEXT.set(context)
        try:
            if inspect.iscoroutinefunction(self._function):
                result = await self._function(**arguments)
            else:
                # 传播 contextvar（bus / tool context）到线程池
                ctx = contextvars.copy_context()
                result = await asyncio.to_thread(
                    ctx.run, functools.partial(self._function, **arguments)
                )
        except Exception as exc:
            return ToolResultContent(
                tool_use_id=context.tool_use_id or "",
                content=str(exc),
                is_error=True,
            )
        finally:
            _CURRENT_CONTEXT.reset(token)
        return _pack_result(result, context.tool_use_id or "")


def _pack_result(result: Any, tool_use_id: str) -> ToolResultContent:
    """把函数返回值包装为 ToolResultContent。"""
    if isinstance(result, ToolResultContent):
        if result.tool_use_id:
            return result
        return replace(result, tool_use_id=tool_use_id)
    return ToolResultContent(
        tool_use_id=tool_use_id,
        content=str(result),
        is_error=False,
    )


# ---------------------------------------------------------------------------
# 子进程执行（isolated=True）
# ---------------------------------------------------------------------------

_log = None  # 延迟初始化（避免 import 期依赖 observability）
_CANCEL_GRACE_SECONDS = 0.1
_POLL_SECONDS = 0.02


def _get_log() -> Any:
    global _log
    if _log is None:
        from sec.utils.logging import get_logger

        _log = get_logger(__name__)
    return _log


class _ChildProxyContext:
    """子进程里的 ToolContext 代理：cancel/progress 可用，session 为 None。"""

    def __init__(self, cancel: Any, queue: Any, tool_use_id: str | None) -> None:
        self.session = None
        self.cancel = cancel
        self.tool_use_id = tool_use_id
        self.bus = _QueueBus(queue)

    def progress(self, data: Any) -> None:  # noqa: ANN401 — 任意进度数据
        self.bus._queue.put(("progress", data))  # noqa: SLF001


class _QueueBus:
    """子进程侧的 bus 代理：dispatch/emit 变成 queue.put。"""

    def __init__(self, queue: Any) -> None:
        self._queue = queue

    def emit(self, event: Any) -> None:  # noqa: ANN401 — 事件对象
        """同步路径（子进程里的 with span(...)）。"""
        self._queue.put(("event", event))

    async def dispatch(self, event: Any) -> None:  # noqa: ANN401
        self.emit(event)


def _child_entry(
    queue: Any,
    cancel: Any,
    module: str,
    qualname: str,
    arguments: dict[str, Any],
    tool_use_id: str | None,
) -> None:
    """子进程入口：import 函数 → 设置代理 context → 执行 → 回传结果。"""
    try:
        import importlib

        from sec.agent.hooks import bind_current_tool
        from sec.observability.tracing import bind_bus

        obj: Any = importlib.import_module(module)
        for part in qualname.split("."):
            obj = getattr(obj, part)
        function: Any = obj

        context = _ChildProxyContext(cancel, queue, tool_use_id)
        with bind_bus(context.bus):  # type: ignore[arg-type]
            token = _CURRENT_CONTEXT.set(context)  # type: ignore[arg-type]
            tool_token = bind_current_tool(tool_use_id) if tool_use_id else None
            try:
                if tool_token is not None:
                    tool_token.__enter__()
                result = function(**arguments)
            finally:
                if tool_token is not None:
                    tool_token.__exit__(None, None, None)
                _CURRENT_CONTEXT.reset(token)
        queue.put(("result", result))
    except BaseException as exc:  # noqa: BLE001 — 任何异常都要回传
        queue.put(("error", f"{type(exc).__name__}: {exc}"))


class IsolatedExecutor:
    """子进程执行器：可 terminate，事件回传父进程。"""

    def __init__(self, function: Callable[..., Any], *, timeout: float | None = None):
        if not _is_picklable(function):
            raise ValueError(
                f"isolated tool {function.__name__!r} must be a module-level function "
                "(closures and lambdas cannot be sent to a subprocess)"
            )
        self._function = function
        self._timeout = timeout

    async def run(
        self,
        arguments: dict[str, Any],
        context: ToolContext,
    ) -> ToolResultContent:
        ctx = mp.get_context("spawn")
        mp_queue: Any = ctx.Queue()
        cancel: Any = ctx.Event()
        proc = ctx.Process(
            target=_child_entry,
            args=(
                mp_queue,
                cancel,
                self._function.__module__,
                self._function.__qualname__,
                arguments,
                context.tool_use_id,
            ),
        )
        proc.start()

        # 单一消费者：反序列化后放进 asyncio.Queue，避免与 run() 抢 mp_queue
        events: asyncio.Queue[Any] = asyncio.Queue()
        pump = asyncio.create_task(_pump(mp_queue, events))
        started = time.monotonic()
        try:
            while True:
                # 父进程侧中断
                if context.cancel is not None and context.cancel.is_set():
                    cancel.set()  # ① 通知子进程（协作）
                    await asyncio.sleep(_CANCEL_GRACE_SECONDS)
                    if proc.is_alive():
                        proc.terminate()  # ② 硬停
                    proc.join(timeout=2)
                    await _drain_events(events, context.bus, 0.1)
                    return ToolResultContent(
                        tool_use_id=context.tool_use_id or "",
                        content="cancelled",
                        is_error=True,
                    )

                if self._timeout is not None and time.monotonic() - started > self._timeout:
                    proc.terminate()
                    proc.join(timeout=2)
                    await _drain_events(events, context.bus, 0.1)
                    return ToolResultContent(
                        tool_use_id=context.tool_use_id or "",
                        content=f"timeout after {self._timeout}s",
                        is_error=True,
                    )

                try:
                    kind, payload = await asyncio.wait_for(events.get(), timeout=0.05)
                except TimeoutError:
                    if not proc.is_alive():
                        await _drain_events(events, context.bus, 0.1)
                        return ToolResultContent(
                            tool_use_id=context.tool_use_id or "",
                            content=f"subprocess exited with code {proc.exitcode}",
                            is_error=True,
                        )
                    continue

                if kind == "event":
                    if context.bus is not None:
                        await context.bus.dispatch(payload)
                elif kind == "progress":
                    _get_log().debug("isolated progress", extra={"sec_fields": {"data": payload}})
                elif kind == "result":
                    # result 之后可能还有 span_end：给一点时间收尾
                    await _drain_events(events, context.bus, 0.05)
                    return _pack_result(payload, context.tool_use_id or "")
                elif kind == "error":
                    return ToolResultContent(
                        tool_use_id=context.tool_use_id or "",
                        content=str(payload),
                        is_error=True,
                    )
        finally:
            pump.cancel()
            if proc.is_alive():
                proc.terminate()
                proc.join(timeout=2)


async def _pump(mp_queue: Any, events: asyncio.Queue[Any]) -> None:
    """独占读取 mp_queue，转发到 asyncio.Queue（唯一消费者）。"""
    loop = asyncio.get_running_loop()
    while True:
        try:
            item = await loop.run_in_executor(None, mp_queue.get, True, 0.1)
        except BaseException:  # noqa: BLE001 — Empty / 取消
            if loop.is_closed():
                return
            await asyncio.sleep(0.01)
            continue
        await events.put(item)


async def _drain_events(events: asyncio.Queue[Any], bus: Any, seconds: float) -> None:
    """终止前尽量把剩余事件 dispatch 完（不丢 span）。"""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            kind, payload = events.get_nowait()
        except asyncio.QueueEmpty:
            await asyncio.sleep(0.01)
            continue
        if kind == "event" and bus is not None:
            try:
                await bus.dispatch(payload)
            except Exception:  # noqa: BLE001
                _get_log().debug("isolated span dispatch failed", exc_info=True)


def _is_picklable(function: Callable[..., Any]) -> bool:
    try:
        pickle.dumps(function)
    except Exception:  # noqa: BLE001
        return False
    return True
