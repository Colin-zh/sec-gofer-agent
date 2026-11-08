"""子进程执行器：用于「可能跑很久」或「不可信」的工具。

代价大（spawn 重新 import 主模块，实测 92ms–1.6s），只给 >10s 或需要硬停的工具用。

关键设计：
- 单一消费者（`_pump` → asyncio.Queue），避免与 `run()` 抢 `mp_queue`
- 两段式中断：`cancel.set()` 给 100ms flush → `terminate()`
- `_QueueBus` 把子进程里的 `span()` 事件回传到父进程
"""

from __future__ import annotations

import asyncio
import multiprocessing as mp
import time
from collections.abc import Callable
from typing import Any

from sec.messages.content import ToolResultContent
from sec.tools.executor import (
    _CURRENT_CONTEXT,
    ToolContext,
    _get_log,
    _is_picklable,
    _pack_result,
)

_CANCEL_GRACE_SECONDS = 0.1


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

        from sec.observability.tracing import bind_bus
        from sec.runtime.hooks import bind_current_tool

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
