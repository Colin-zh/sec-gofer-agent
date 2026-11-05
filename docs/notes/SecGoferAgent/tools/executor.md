---
tags: [tools, design, executor]
所属模块: src/sec/tools/executor.py
---

# 工具执行器

> 对应源码：`src/sec/tools/executor.py`。

## 职责（先看这个）

**一个工具「怎么执行」由执行器决定**，`Tool` 只持有 `executor` 引用。

| 执行器 | 在哪执行 | 用途 |
| --- | --- | --- |
| `LocalExecutor` | 同进程（async 直接 await / sync 跑 `to_thread`） | 默认，99% 的工具 |
| `IsolatedExecutor` | 独立子进程 | 可 `terminate()` 硬停、崩溃隔离 |

```python
# 默认
@tool(read_only=True)
def read_file(path: str) -> str:
    ...

# 子进程
@tool(read_only=False, isolated=True)
def run_script(code: str) -> str:
    ...
```

## 核心抽象（重点代码 + 说明）

### ToolContext（运行时上下文）

```python
@dataclass(frozen=True, slots=True)
class ToolContext:
    session: Any = None          # 预留字段（当前 loop 从未填充，两种执行器都是 None）
    progress: Any = None          # 进度回调
    cancel: Any = None            # threading.Event（协作式取消）
    tool_use_id: str | None = None
    bus: Any = None               # EventBus（span 打点）
```

**工具内部不写在签名里**，而是用 `current_tool_context()` 取（contextvar 注入）：

```python
from sec.tools import current_tool_context

@tool(read_only=False)
def import_rows(rows: list[dict]) -> str:
    ctx = current_tool_context()
    for i, row in enumerate(rows, 1):
        if ctx and ctx.cancel and ctx.cancel.is_set():
            return f"stopped at {i}"
        insert(row)
    return "done"
```

同步工具也能取：`LocalExecutor` 在 `to_thread` 前用 `copy_context()` 传播。

### LocalExecutor

```python
class LocalExecutor:
    async def run(self, arguments, context) -> ToolResultContent:
        token = _CURRENT_CONTEXT.set(context)
        try:
            if inspect.iscoroutinefunction(self._function):
                result = await self._function(**arguments)      # 同事件循环
            else:
                ctx = contextvars.copy_context()
                result = await asyncio.to_thread(                 # 线程池
                    ctx.run, functools.partial(self._function, **arguments))
        except Exception as exc:
            return ToolResultContent(..., content=str(exc), is_error=True)
        finally:
            _CURRENT_CONTEXT.reset(token)
        return _pack_result(result, context.tool_use_id or "")
```

### IsolatedExecutor

**让一个工具在独立子进程执行**，从而可以 `terminate()` 硬停、崩溃隔离。

```python
@tool(read_only=False, isolated=True)      # ← 一个开关
def run_script(code: str) -> str:
    """执行用户/LLM 生成的代码。"""
    with span("exec_script"):               # 仍然能打点（事件桥）
        return exec(code)
```

| 能力 | 普通工具 | `isolated=True` |
| --- | --- | --- |
| 硬停（死循环也能停） | ❌ | ✅ `terminate()` |
| 崩溃隔离（segfault/OOM） | ❌ | ✅ |
| `span()` 打点 | ✅ | ✅（事件桥回传） |
| `current_tool_context().cancel` | ✅ | ✅（`mp.Event`） |
| `current_tool_context().progress` | ✅ | ✅（queue 回传） |
| `current_tool_context().session` | `None`（预留） | `None`（预留） |
| 函数必须顶层（可 pickle） | ❌ 任意 | ✅ **必须** |
| 启动开销 | ~0 | **92ms ~ 1.6s**（取决于主模块 import，见下） |

## 核心抽象（重点代码 + 说明）

```python
class IsolatedExecutor:
    """子进程执行器：可 terminate，事件回传父进程。"""

    def __init__(self, function: Callable[..., Any], *, timeout: float | None = None):
        self._function = function          # 必须是顶层可 pickle 函数
        self._timeout = timeout

    async def run(self, arguments: dict, context: ToolContext) -> ToolResultContent:
        mc = mp.get_context("spawn")       # macOS/Windows 必须 spawn
        queue, cancel = mc.Queue(), mc.Event()
        proc = mc.Process(
            target=_child_entry,
            args=(queue, cancel, self._function.__module__,
                  self._function.__qualname__, arguments),
        )
        proc.start()
        consumer = asyncio.create_task(_consume(queue, context.bus))
        try:
            return await _wait(proc, queue, context, cancel, self._timeout)
        finally:
            consumer.cancel()
            if proc.is_alive():
                proc.terminate()
                proc.join(timeout=2)
```

### 执行流程

```
父进程（事件循环）                    子进程（spawn）
  │                                     │
  ├─ Process(target=_child_entry) ────→ import 函数
  │                                     ├─ 设置 _CURRENT_CONTEXT（代理）
  │                                     ├─ 执行工具函数
  │  queue ←───────── span 事件 ────────┤   span() → queue.put
  │  queue ←───────── progress ─────────┤   ctx.progress()
  │                                     │
  ├─ _consume: queue.get → bus.dispatch │   （父进程侧转发）
  │                                     │
  ├─ 中断 → cancel.set() ──────────────→ 工具在检查点退出
  ├─ 100ms 后仍活着 → terminate() ────→ ✂️ SIGTERM
  │                                     │
  └─ queue ←───────── result ──────────┘
```

### 通信协议（父 ↔ 子）

用 `multiprocessing.Queue`（同一台机器，无需 stdio）。

| 方向 | 消息 | 说明 |
| --- | --- | --- |
| 子 → 父 | `("event", SpanStartEvent)` | `span()` 产生 |
| 子 → 父 | `("event", SpanEndEvent)` | `span()` 结束时 |
| 子 → 父 | `("progress", str)` | `ctx.progress(...)` |
| 子 → 父 | `("result", ToolResultContent)` | 工具返回值 |
| 子 → 父 | `("error", str)` | 未捕获异常 |

**为什么不用 `ProcessPoolExecutor`**：实测它的 `future.cancel()` 返回 `True` 但**子进程仍在跑**，必须手动 `p.terminate()`。所以只用一个 `Process`。

## 关键决策（含方案对比）

### 决策 1：`multiprocessing.Process` 而非 `ProcessPoolExecutor`

| 方案 | 能硬停？ | 实测 |
| --- | --- | --- |
| `ProcessPoolExecutor` | ❌ | `cancel() -> True`，但子进程 `[True]`（仍存活） |
| **`multiprocessing.Process`** | ✅ | `terminate()` → 1.0ms 内 `exitcode=-15` |

进程池为「复用」优化，不为「取消」设计。硬停只能自己管进程。

### 决策 2：事件桥保 span，而不是「隔离工具不能打点」

| 方案 | span | 代价 |
| --- | --- | --- |
| 不支持 span | ❌ | 零，但可观测性断档 |
| **事件桥（queue 回传）** | ✅ | 每次 span 2 次跨进程写入（~50μs） |

选事件桥：**可观测性不能因为有隔离就断档**。代价可接受（工具本身就要 12ms 启动）。

### 决策 3：两段式中断（先协作，后强杀）

```python
cancel.set()            # ① 通知子进程（给它机会 flush 事件）
await asyncio.sleep(0.1)  # ② 100ms 宽限
if proc.is_alive():
    proc.terminate()      # ③ 硬停
```

只 `terminate()` 的问题：子进程 queue 里未 flush 的 span 事件会丢。先给 100ms 能保住大部分。

### 决策 4：`spawn` 而非 `fork`

| 平台 | fork | spawn |
| --- | --- | --- |
| Linux | ✅ 快（继承内存） | 慢（重新 import） |
| **macOS** | ⚠️ 不安全（Python 3.8+ 默认 spawn） | ✅ 默认 |
| Windows | ❌ 不支持 | ✅ |

统一用 `spawn`：**行为一致**比「快」重要。fork 会继承父进程的锁/连接，容易出诡异问题。

#### 启动成本实测（重要）

`spawn` 会**重新执行用户主模块**，所以成本 = 主模块的 import 成本：

| 用户脚本顶部 | spawn 子进程 |
| --- | --- |
| `import sec.tools.executor`（轻） | **92ms** |
| `from sec import run`（agent 脚本必然这样写） | **1123ms** |

**结论**：`isolated=True` 的真实启动成本是 **~1.1–1.6s**（不是 12ms），因为 agent 脚本必然要
`from sec import run` → 子进程重复加载 `runner → llm → anthropic SDK`。

**适用判断**：
- 工具本身跑 **> 10s** → 1.5s 启动可接受
- 工具跑 **< 1s** → 不值得（启动比执行还慢）

**为什么不优化**：
- 顶层 lazy import 已做（`import sec.tools.tool` 134ms），但用户主模块的 `from sec import run` 无法避免
- `fork` 能继承内存（~5ms），但 macOS 不可用、Linux 上不安全
- 常驻进程池能复用（后续 ~1ms），但 +150 行、状态泄漏风险、+100MB 内存（只在「高频调用」场景才值得）

### 决策 5：不做安全沙箱（bwrap/docker）

| 需求 | 谁解决 |
| --- | --- |
| 硬停 / 崩溃隔离 | **`multiprocessing`**（本模块） |
| 「工具读不到 `~/.ssh`」 | bwrap / docker（后置，平台受限） |

本模块只解决「执行隔离」，不解决「权限隔离」。需要安全沙箱时，另加 `sandbox=` 后端（复用同一套事件桥）。

### 决策 6：函数必须顶层（pickle 限制）

```python
# ✅ 可以
@tool(isolated=True)
def run_script(code: str) -> str: ...

# ❌ 报错（闭包不可 pickle）
def make_tool(base: Path):
    @tool(isolated=True)
    def work(path: str) -> str:
        return (base / path).read_text()      # 捕获 base
    return work
```

`@tool` 装饰时校验：尝试 `pickle.dumps(function)`，失败则 `raise ValueError` 并提示「isolated 工具必须是模块级函数」。

## 能力限制（诚实清单）

| 限制 | 原因 | 缓解 |
| --- | --- | --- |
| 函数必须顶层 | pickle | 装饰时报错 |
| 参数/返回值必须 pickle | 跨进程传输 | 传输前校验 |
| `context.session` 恒为 `None` | 预留字段，loop 从未填充 | 工具应是纯函数（arguments → result） |
| 无共享内存/连接池 | 独立进程 | 每次重建（或接受慢） |
| 事件有 ~100ms 延迟 | queue 轮询 | 无所谓（trace 是事后分析） |
| 启动 1.1–1.6s（spawn 重 import 主模块） | 只给跑 > 10s 的工具开 |

## 何时使用

| 工具 | 加 `isolated=True`？ |
| --- | --- |
| 读文件 / grep / 查 DB | ❌ |
| 调内部 API（有 timeout） | ❌ |
| 跑 LLM 生成的代码 | ✅ **必须** |
| 跑用户上传的脚本 | ✅ **必须** |
| 可能死循环的计算 | ✅ 建议 |
| 依赖不稳定的 C 扩展 | ✅ 建议 |

**判据**：这个工具出错会不会**拖死整个 agent**？

## 参考分析（只引开源框架）

| 框架 | 做法 | 借鉴点 |
| --- | --- | --- |
| **E2B / Daytona** | 微虚拟机 / 容器沙箱，命令在沙箱内执行 | 硬停 + 安全隔离；工具调用 span 覆盖沙箱操作 |
| **Claude Code** | Bash 工具用 subprocess + timeout kill | 踩坑：杀了 shell 没杀进程组（issue #79902，grep 逃逸跑 11.5h） |
| **OpenAI Agents SDK** | `ToolTimeoutError`；`signal` 未传给工具（issue #1521） | 官方也没解决取消 |
| **LangGraph** | `interrupt()` 协作式 + checkpoint | 不硬停，靠工具主动退出 |
| **Pydantic AI + E2B** | 沙箱内执行，span 在工具调用 span 内 | 事件回传是可观测性关键 |

## 相关

- [[tool]]（`@tool` 参数说明、同步/异步、中断语义）
- [[registry]]（注册与查找）
- [[loop]]（中断收尾：补 tool_result）
- [[tracing]]（span 事件桥）
- [[工具总览]]（导航）

## 关键决策（含方案对比）

### 决策 1：两种执行器而不是一种

| 方案 | 问题 |
| --- | --- |
| 只 `LocalExecutor` | 同步工具无法硬停（Python 线程不可 kill） |
| 只 `IsolatedExecutor` | 每个工具 +1.4s 启动、闭包不可用、全局状态/连接池不共享 |
| **两个执行器 + `isolated` 开关** | ✅ 默认零开销；危险工具按需隔离 |

### 决策 2：`current_tool_context()` 而非签名注入

| 方案 | 问题 |
| --- | --- |
| 工具签名加 `context` 参数 | 每个工具都要写；schema 生成要排除；心智负担高 |
| **contextvar + `current_tool_context()`** | ✅ 简单工具完全无感；需要的工具主动取 |

与 `span()` 用同一套机制（`_CURRENT_BUS` / `_CURRENT_CONTEXT`）。

### 决策 3：`ToolContext` 与执行器同文件

`ToolContext` 是「执行器运行时上下文」——它描述的是**执行器需要知道的东西**（cancel/进度/bus），
放在 `executor.py` 而非 `tool.py`。`tool.py` 通过 re-export 提供向后兼容。

## 参考分析（只引开源框架）

| 框架 | 执行器设计 |
| --- | --- |
| **MCP** | client/server 分离，stdio 或 SSE 传输 |
| **OpenAI Agents SDK** | 单一 in-process 执行；`signal` 未接（issue #1521） |
| **Claude Code** | Bash 用 subprocess + timeout kill（进程组管理踩坑） |
| **E2B / Daytona** | 外部沙箱（微虚拟机/容器） |

## 相关

- [[tool]]（`@tool` 参数、同步/异步、中断语义）
- [[registry]]（注册与查找）
- [[loop]]（中断收尾：补 tool_result）
- [[tracing]]（span 事件桥）
- [[工具总览]]（导航）
