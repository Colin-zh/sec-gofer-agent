---
tags: [tools, design, executor]
所属模块: src/sec/tools/executor.py
---

# 执行器契约（executor）

> 对应源码：`src/sec/tools/executor.py`（111 行）
>
> 只保留**契约与共用件**；两个实现已独立成文：

| 实现 | 文件 | 何时用 | 代价 |
| --- | --- | --- | --- |
| [[local]] | `tools/local.py`（49 行） | 99% 的工具 | 0 启动开销 |
| [[isolated]] | `tools/isolated.py`（219 行） | 跑 >10s / 不可信代码 / 需要硬停 | spawn 重新 import 主模块（92ms–1.6s） |

## 职责

一个工具「怎么执行」由执行器决定，`Tool` 只持有 `executor` 引用：

```python
@dataclass(frozen=True, slots=True)
class Tool:
    spec: ToolSpec            # 给模型看的说明书
    executor: ToolExecutor    # 真正执行的东西
    annotations: ToolAnnotations
```

## 本文件保留什么

| 对象 | 用途 |
| --- | --- |
| `ToolExecutor` | Protocol：`async def run(arguments, context) -> ToolResultContent` |
| `ToolContext` | 运行时上下文：`tool_use_id` / `cancel` / `bus` |
| `current_tool_context()` | 工具内取上下文（contextvar 注入，不写进函数签名） |
| `_pack_result` | 函数返回值 → `ToolResultContent` |
| `_get_log` / `_is_picklable` | 两个实现共用的小工具 |

**为什么拆三个文件**：本地执行只要事件循环，子进程执行要 `multiprocessing` + 事件桥 + 硬终止。
合在一起会让只读工具也拖进 `multiprocessing` 的导入成本。

## ToolContext

```python
@dataclass(frozen=True, slots=True)
class ToolContext:
    tool_use_id: str | None = None
    cancel: Any = None      # threading.Event（协作式取消）
    bus: Any = None         # EventBus（span 打点）
    session: Any = None     # 预留，当前恒 None
    progress: Any = None    # 预留，当前恒 None
```

工具内取值：

```python
from sec.tools import current_tool_context

@tool(read_only=True)
def check(path: str) -> str:
    ctx = current_tool_context()
    if ctx and ctx.cancel and ctx.cancel.is_set():
        return "cancelled"
    ...
```

**同步工具也能取**：`LocalExecutor` 在 `to_thread` 前用 `copy_context()` 传播 contextvar。

## 向后兼容

**导入路径**：`from sec.tools import LocalExecutor, IsolatedExecutor`（包级导出）。
`from sec.tools.executor import LocalExecutor` **已不再支持**——那会在
`executor.py` 末尾 import 实现模块，形成 `executor ↔ local/isolated` 的模块级环。

## 对应实现

> `src/sec/tools/executor.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 37 | `class ToolContext` | 执行器运行时上下文（最小必要注入）。 |
| 50 | `def current_tool_context` | 当前工具执行的上下文（不在工具内时为 None）。 |
| 58 | `class ToolExecutor` | 工具执行器协议：统一入口。 |

## 相关

- [[tool]]（工具定义与 `@tool`）
- [[local]] / [[isolated]]（两个实现）
- [[registry]]（注册表）
