"""在同步上下文里跑 coroutine：**常驻 loop**，不用 `asyncio.run()`。

为什么不能用 `asyncio.run()`：它每次新建并**关闭**事件循环。而用户手建的异步
HTTP 客户端（`JevClient` / `OpenAIProvider` 里的 httpx 连接池）绑在 loop 上，
loop 一关，之后 `aclose()` 或解释器退出时 GC 就会抛：

    RuntimeError: Event loop is closed

IPython / Jupyter 里必现——单元格 ① 建 `JevClient`、单元格 ② 调 `evaluate()`，
`evaluate` 内部 `asyncio.run` 结束后 loop 关闭，用户的对象还活着。

所以这里给一个**常驻 loop**：建一次、不关、后续复用（deepeval 的
`get_or_create_event_loop()` 是同款做法）。代价是 loop 泄漏一个，进程退出时
由解释器回收——比「第二次调用炸掉」划算得多。

异步上下文（Jupyter 的 `await`、FastAPI 端点）不受影响：那里本来就有运行中的
loop，`has_running_loop()` 为真，调用方应该直接 `await`。
"""

from __future__ import annotations

import asyncio
import typing as t

__all__ = ["has_running_loop", "run_sync", "current_loop", "shutdown_loop"]

_LOOP: asyncio.AbstractEventLoop | None = None


def has_running_loop() -> bool:
    """当前线程是否已有运行中的事件循环（异步上下文里为真）。"""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


def current_loop() -> asyncio.AbstractEventLoop:
    """取常驻 loop（必要时创建并设为当前线程的 loop）。"""
    global _LOOP
    if _LOOP is None or _LOOP.is_closed():
        _LOOP = asyncio.new_event_loop()
        asyncio.set_event_loop(_LOOP)
    return _LOOP


def run_sync(coro: t.Coroutine[t.Any, t.Any, t.Any]) -> t.Any:
    """在常驻 loop 上跑完 `coro` 并返回结果。

    **只能在没有运行中 loop 的地方调用**（同步脚本 / IPython 同步单元格）。
    异步上下文里请直接 `await`——这里会抛明确错误，而不是让 asyncio 抛它自己
    的隐晦报错。
    """
    if has_running_loop():
        coro.close()  # 别留下 "coroutine was never awaited" 的噪音
        raise RuntimeError("当前已在事件循环里，请改用 `await`（同步版只能在同步上下文调用）")
    return current_loop().run_until_complete(coro)


def shutdown_loop() -> None:
    """关掉常驻 loop（测试用；生产进程退出时由解释器回收）。"""
    global _LOOP
    if _LOOP is not None and not _LOOP.is_closed():
        try:
            _LOOP.run_until_complete(_LOOP.shutdown_asyncgens())
        finally:
            _LOOP.close()
    _LOOP = None
