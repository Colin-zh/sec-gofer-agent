"""同进程执行器：99% 的工具用这个。

- `async def` → 直接在事件循环里 await
- `def` → `asyncio.to_thread` + `copy_context()`（把 contextvar 带进线程）
"""

from __future__ import annotations

import asyncio
import contextvars
import functools
import inspect
from collections.abc import Callable
from typing import Any

from sec.messages.content import ToolResultContent
from sec.tools.executor import _CURRENT_CONTEXT, ToolContext, _pack_result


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
            # **控制流信号不能被吞**：交接（HandoffSignal）/ 子 run 审批上抛
            # （ApprovalSignal）必须穿透到 `dispatch_tools`，否则 as_tool 命中 HITL
            # 会被当成「工具报错」返回空结果（实测）。
            from sec.runtime.signals import ApprovalSignal, HandoffSignal

            if isinstance(exc, (HandoffSignal, ApprovalSignal)):
                raise
            return ToolResultContent(
                tool_use_id=context.tool_use_id or "",
                content=str(exc),
                is_error=True,
            )
        finally:
            _CURRENT_CONTEXT.reset(token)
        return _pack_result(result, context.tool_use_id or "")
