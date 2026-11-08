"""工具执行器**契约**与运行时上下文。

- 契约：`ToolExecutor`（Protocol）
- 上下文：`ToolContext` / `current_tool_context()`
- 实现：`sec.tools.local.LocalExecutor`（同进程）/ `sec.tools.isolated.IsolatedExecutor`（子进程）

一个工具「怎么执行」由执行器决定，`Tool` 只持有 `executor` 引用：

| 实现 | 何时用 | 代价 |
| --- | --- | --- |
| `LocalExecutor` | 99% 的工具 | 0 启动开销 |
| `IsolatedExecutor` | 跑 >10s / 不可信代码 / 需要硬停 | spawn 重新 import 主模块（92ms–1.6s） |

**为什么拆三个文件**：两个实现的依赖与失败模式完全不同——本地只要事件循环，
子进程要 `multiprocessing` + 事件桥 + 硬终止。合在一起会让只读工具也拖进
`multiprocessing` 的导入成本。

见 docs/notes/SecGoferAgent/tools/executor.md。
"""

from __future__ import annotations

import contextvars
import pickle
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any, Protocol

from sec.messages.content import ToolResultContent

_CURRENT_CONTEXT: contextvars.ContextVar[ToolContext | None] = contextvars.ContextVar(
    "sec_tool_context", default=None
)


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


_log: Any = None


def _get_log() -> Any:
    global _log
    if _log is None:
        from sec.utils.logging import get_logger

        _log = get_logger(__name__)
    return _log


def _is_picklable(function: Callable[..., Any]) -> bool:
    try:
        pickle.dumps(function)
    except Exception:  # noqa: BLE001
        return False
    return True


# ---- 实现再导出（向后兼容：`from sec.tools.executor import LocalExecutor` 仍可用）----
from sec.tools.isolated import IsolatedExecutor  # noqa: E402
from sec.tools.local import LocalExecutor  # noqa: E402

__all__ = [
    "ToolContext",
    "current_tool_context",
    "ToolExecutor",
    "LocalExecutor",
    "IsolatedExecutor",
]
