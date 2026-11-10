---
tags: [tools, design, target]
所属模块: src/sec/tools/local.py
status: implemented
---

# LocalExecutor（同进程执行）

> ✅ 已实现：`src/sec/tools/local.py`（49 行）
> 契约与上下文见 [[executor]]；子进程实现见 [[isolated]]。

## 职责

在当前 Worker 内调用工具函数：协程函数在事件循环中 await，同步函数通过 `asyncio.to_thread` 执行，并通过 contextvars 注入 `ToolContext`。本地执行不是安全沙箱，也不是强制终止边界。

## 目标接口

```python
import asyncio
import contextvars
import functools
import inspect
from collections.abc import Callable
from typing import Any


class LocalExecutor:
    def __init__(self, function: Callable[..., Any]) -> None: ...

    async def run(
        self, arguments: dict[str, Any], context: ToolContext
    ) -> ToolResultContent:
        token = _CURRENT_CONTEXT.set(context)
        try:
            if inspect.iscoroutinefunction(self._function):
                result = await self._function(**arguments)
            else:
                copied = contextvars.copy_context()
                result = await asyncio.to_thread(
                    copied.run, functools.partial(self._function, **arguments)
                )
        finally:
            _CURRENT_CONTEXT.reset(token)
        return _pack_result(result, context.tool_use_id or "")
```

示例省略协议和已定义的错误包装细节：实际实现必须按公共 ToolExecutor 合约把可报告的工具异常转成标准工具错误结果，并避免吞掉 cancellation。`finally` 重置 contextvar，防止一次调用上下文泄漏到后续任务。

## 取消与超时限制

- 取消协程调用可停止等待并在协程遵守取消时终止其后续工作；不可假设协程忽略取消仍能被硬杀。
- `asyncio.to_thread` 的 await 被取消或超时，不会杀掉已经运行的 Python 线程。同步函数需主动检查 `ToolContext.cancel`，并在安全点退出。
- 超时是调用方停止等待/报告超时的边界，不是对同步函数“已停止”或“无副作用”的证明。若仍运行的线程可能写外部状态，动作结果应由 Run 恢复协议判断为未知，不能立即并行重放。
- 高风险、长时间、需强制进程终止的任务应使用 [[tools/isolated]]，但隔离也不等于权限沙箱。

## 依赖、错误与一致性

依赖 `ToolExecutor`、`ToolContext`、`ToolResultContent` 与通用结果包装逻辑。使用 `contextvars.copy_context()` 传播观测总线和调用上下文到同步线程。异常需保留可诊断信息并标记工具错误；取消不可被 `except Exception` 伪装成成功。

工具副作用不由本地 Executor 自动事务化。动作执行前后的 durable 状态由 [[storage/run_store]] 负责；本地 Executor 返回超时/取消不等于动作确定失败。

## 当前源码映射

`src/sec/tools/executor.py` 的 `LocalExecutor.run()` 已按协程直 await、同步函数 `to_thread` 实现 contextvar 传播，并将普通异常转成 `ToolResultContent(is_error=True)`。当前不提供硬超时取消承诺；文档拆分不得宣称线程可被停止。

## 验证要求

1. 同步/异步工具均收到正确 ToolContext，连续并发调用间不串上下文。
2. 普通异常返回错误结果；取消传播不变成成功文本。
3. 测试同步阻塞函数超时后线程仍可继续，以防误报“已硬取消”。
4. 带合作式 cancel 的同步工具能在检查点停止；不合作工具保持运行的事实可被上层识别。
5. ToolResultContent 中 tool_use_id 和已有错误/成功包装保持兼容。

## 对应实现

> `src/sec/tools/local.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 20 | `class LocalExecutor` | 本地函数执行器（同步函数跑线程，异步函数直接 await）。 |

## 相关

- [[tools/executor]]
- [[tools/isolated]]
- [[tools/tool]]
- [[storage/run_store]]
