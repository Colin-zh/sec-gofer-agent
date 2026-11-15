"""运行中的用户消息投递箱（steering / follow-up 两条通道）。

## 职责

`run()` 跑起来之后，用户还想说话。两种语义：

| 通道 | 语义 | 模型什么时候看到 |
| --- | --- | --- |
| `steer()` | **引导**：插进当前 turn | 下一次内层迭代（最多等一个工具步骤） |
| `follow_up()` | **追加**：当前 turn 结束后开新 turn | 下一轮外层循环 |

## 关键决策

### ① 非阻塞：「没消息」用 `StopAsyncIteration` 表达

`_drain()` 的契约是「取一条，没有就返回 None」。如果用 `await queue.get()`，
队列空时会**永久阻塞** —— run 再也结束不了（实测：`follow_up` 后整个 run 卡死）。

所以 `__anext__` 用 `get_nowait()`，空了抛 `StopAsyncIteration`。
loop 每轮都会重新 `_drain`，所以下次 push 照样能取到。

### ② 两条队列而不是一条

一条队列的话，语义退化成「到达时机决定一切」：用户在工具执行到一半时点「追加」，
实际却插进了当前 turn。desktop 也是两条（`control.steering` / `control.follow_ups`）。

## 用法

```python
mailbox = Mailbox()
task = asyncio.create_task(
    agent.run("开始", ..., mailbox=mailbox)          # 或
)
mailbox.steer("顺便看下日志")       # 插进当前 turn
mailbox.follow_up("再做一件事")     # 排队，当前 turn 结束后
```
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

__all__ = ["Mailbox"]


class _Channel:
    """单条通道：把 `asyncio.Queue` 包成「非阻塞、空了就结束」的 `AsyncIterator`。"""

    __slots__ = ("_queue",)

    def __init__(self, queue: asyncio.Queue[str]) -> None:
        self._queue = queue

    def __aiter__(self) -> AsyncIterator[str]:
        return self

    async def __anext__(self) -> str:
        # 关键：**不 await**。空队列 = 这一轮没有新消息（`_drain` 会返回 None），
        # 不是「永远等下去」。用 `await get()` 会让 run 卡在这里结束不了。
        try:
            return self._queue.get_nowait()
        except asyncio.QueueEmpty:
            raise StopAsyncIteration from None


class Mailbox:
    """一次 run 的用户消息投递箱。`Agent.run(mailbox=...)` 之前创建。"""

    __slots__ = ("_follow_ups", "_steering")

    def __init__(self) -> None:
        self._steering: asyncio.Queue[str] = asyncio.Queue()
        self._follow_ups: asyncio.Queue[str] = asyncio.Queue()

    # ── 投递（同步、不阻塞：WS 处理器和 REST 端点都能直接调）──

    def steer(self, text: str) -> None:
        """插进当前 turn（模型下一次迭代就能看到）。"""
        if text.strip():
            self._steering.put_nowait(text)

    def follow_up(self, text: str) -> None:
        """排队：当前 turn 结束后开一个新 turn。"""
        if text.strip():
            self._follow_ups.put_nowait(text)

    # ── 供 `run_loop` 消费 ──

    @property
    def steering_stream(self) -> AsyncIterator[str]:
        return _Channel(self._steering)

    @property
    def follow_up_stream(self) -> AsyncIterator[str]:
        return _Channel(self._follow_ups)

    # ── 查询（server 用它判断「还有没有排队的」）──

    def pending_steering(self) -> int:
        return self._steering.qsize()

    def pending_follow_ups(self) -> int:
        return self._follow_ups.qsize()

    def pending_steering_texts(self) -> list[str]:
        """排队中的 steer 文本（按提交顺序，**非破坏性**，供 server 汇报给前端）。"""
        return list(getattr(self._steering, "_queue", ()))

    def pending_follow_up_texts(self) -> list[str]:
        """排队中的 followup 文本（按提交顺序，**非破坏性**）。"""
        return list(getattr(self._follow_ups, "_queue", ()))

    def clear(self) -> None:
        """run 结束 / 被取消时清空（否则下一轮 run 会看到上一轮的残留）。"""
        for queue in (self._steering, self._follow_ups):
            while not queue.empty():
                queue.get_nowait()
