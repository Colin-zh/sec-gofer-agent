---
tags: [tools, design, target]
所属模块: src/sec/tools/isolated.py
status: implemented
---

# IsolatedExecutor（子进程执行）

> ✅ 已实现：`src/sec/tools/isolated.py`（219 行）
> 契约与上下文见 [[executor]]；同进程实现见 [[local]]。
>
> **进程可终止 ≠ 副作用已回滚，也 ≠ 有文件系统/网络权限沙箱。**

## 职责与目标接口

将可 pickle 的模块级同步工具放入独立 spawn 子进程，隔离 Python 崩溃并支持显式进程生命周期管理；通过有限 IPC 回传结果、进度及观测事件。

```python
from collections.abc import Callable
from typing import Any


class IsolatedExecutor:
    def __init__(
        self, function: Callable[..., Any], *, timeout: float | None = None
    ) -> None: ...

    async def run(
        self, arguments: dict[str, Any], context: ToolContext
    ) -> ToolResultContent: ...

    async def close(self) -> None: ...
```

构造时校验模块级函数可导入、参数/结果可跨进程序列化，并拒绝闭包、lambda 等不可稳定定位的调用对象。`close()` 应等待/终止其拥有的子进程并清理 Queue/Event；调用一次必须可重复安全，关闭后的新执行显式报错。

## 生命周期与副作用边界

1. 运行时先在 RunStore 写入 `prepared`，即将派发前置 `executing`。
2. 父进程用 `spawn` 创建子进程，单一 IPC reader 分发 result/error/event/progress，避免多消费者争抢队列。
3. 用户取消或超时后先发协作取消信号，给予有限宽限；仍运行时按策略 terminate 并 join。
4. 如果没有收到明确结果，动作状态应进入 `outcome_unknown`，而不是把进程退出码当成“副作用肯定未发生”。
5. 只有在结果可验证、序列化成功且 Run fencing token 有效时，持久化结果和完成状态。

进程退出不回滚已写文件、已发 HTTP 请求或其他外部副作用。被 terminate 的工具可能已完成副作用但未发送结果；无论 `timeout` 还是进程崩溃都不能触发非幂等动作盲目重放。

## 依赖和错误

- 依赖通用 `ToolExecutor` / `ToolContext` / `ToolResultContent`、multiprocessing spawn 与受限 IPC 协议；结果/事件回传由父进程负责观测 dispatch。
- 显式错误包括不支持的 callable/参数序列化、子进程启动失败、工具异常、超时、取消、异常退出、IPC 损坏和清理失败。
- 子进程是执行隔离，不是权限隔离：它继承用户进程可访问的 OS 权限。文件/网络/凭据约束需要平台 sandbox/environment 层另行实施。
- 不在子进程间共享 SQLAlchemy session、打开连接或不可 pickle 的资源。工具应该通过安全、可重建的输入引用外部资源。

## 与当前源码映射

当前 `IsolatedExecutor` 在 `src/sec/tools/executor.py`：校验 callable 可 pickle，使用 `spawn`、multiprocessing Queue/Event、父进程 pump、协作取消后 terminate、join，并回传 span 事件。终止和超时返回错误 ToolResult；这不是对外部副作用结果确定性的保证。当前工具上下文中 isolated session 为 None。

目标拆分只把进程适配器移到 `isolated.py`，协议与公共导出由 `executor.py` / tools MOC 说明。不要把当前行为描述成已有可靠的 exactly-once 动作日志或资源权限隔离。

## 验证要求

1. spawn 成功回传正常值、工具异常和观测事件；父进程只运行一个队列消费者。
2. 闭包、lambda 与不可序列化输入在调用前显式失败。
3. 协作取消先通知子进程；超时确实收割子进程且不会遗留存活 Worker。
4. 用“副作用已发生、结果回传前子进程退出”的故障注入验证动作标记 `outcome_unknown`，不自动重调。
5. 进程终止后对本地文件/模拟远端副作用不宣称回滚；权限仍遵循运行用户边界。
6. repeated `close()` 不泄露进程、任务或 IPC 资源；退出码和队列错误可诊断。

## 对应实现

> `src/sec/tools/isolated.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 95 | `class IsolatedExecutor` | 子进程执行器：可 terminate，事件回传父进程。 |

## 相关

- [[tools/executor]]
- [[tools/local]]
- [[storage/run_store]]
- [[storage/models/run]]
