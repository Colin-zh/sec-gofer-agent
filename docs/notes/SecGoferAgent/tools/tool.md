---
tags: [tools, design, core]
所属模块: src/sec/tools/tool.py
status: current implementation with target execution boundary
---

# 工具抽象设计

> 对应当前源码：`src/sec/tools/tool.py`。本页区分当前 `Tool` API 与尚未迁移的 Runtime 动作恢复契约；示例若标为目标即不可直接运行。

## 职责（先看这个）

**Tool = 模型可见规范 + 本地绑定执行器 + 策略 hints + exposure 元数据**。它回答模型可调用的名字/描述/参数形状，以及当前进程如何把已验证参数交给适配器；它不是 durable action，也不自行提供授权、审批、重试或恢复保证。

```python
@tool(read_only=True, idempotent=True)     # 声明工具注解
def get_weather(city: str) -> str:          # 类型注解自动生成 schema
    """查询城市天气。"""
    return f"{city} 23 度"
```

当前实现中，调用 `tool.run({"city": "北京"}, ctx)` 会先按 JSON Schema 校验参数，再委托 executor 并得到 `ToolResultContent`。审批、并行派发和动作持久化不由 `Tool.run()` 完成。

> **状态说明：** 本页前半段摘录当前实现；“目标 Run action 边界”明确标注为未实现设计。当前 `ToolSpec`、`Tool`、annotations、exposure 和 `@tool` 示例可对应源码，但不能由此推断新增 Runtime 的 action state 已实现。

## `@tool` 参数说明

`@tool` 有 **9 个参数**，按用途分四组。

```python
@tool(
    name=None,          # ── 标识
    description=None,
    read_only=False,    # ── 注解（给模型/审批/并行判断）
    destructive=True,
    idempotent=False,
    open_world=True,
    exposure="direct",  # ── 执行（给运行时）
    isolated=False,     # 当前：executor.py 选择子进程；目标文件拆分尚未迁移
    timeout=None,       # ← 超时秒数
)
def my_tool(arg: str) -> str: ...
```

### ① 标识类

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `name` | 函数名 | `Tool.from_callable()` 去除首尾空白并拒绝空名；provider 的名称约束应由 provider/调用边界校验。 |
| `description` | docstring | 模型理解用途的唯一依据。**写清楚「什么时候该用」比「怎么实现」重要** |

### ② 注解类（写进 `ToolAnnotations`）

| 参数 | 默认 | 影响 |
| --- | --- | --- |
| `read_only` | `False` | 给 loop/policy 的行为 hint；不能由声明本身证明函数无副作用或授权并行 |
| `destructive` | `True` | 给 guardrails 的审批 hint；审批执行由 guardrails/runtime 负责 |
| `idempotent` | `False` | 重试安全性 hint；不是执行器自动去重/重试或 exactly-once 保证 |
| `open_world` | `True` | 描述是否触达外部世界的 hint；不授予网络或其他访问权限 |

默认值采取保守声明。annotations 是工具作者提供的 metadata，调用策略仍需在 guardrails/runtime 中实施；不可把 hint 当成权限边界或安全证明。

### ③ 执行类

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `exposure` | `"direct"` | 暴露方式：`direct` / `model_only` / `codemode` / `deferred` / `hidden` |
| **`isolated`** | `False` | 当前 `from_callable()` 选择同文件的 `IsolatedExecutor`；独立子进程可被 terminate，但不回滚副作用，也不是权限沙箱。目标拆分见 [[tools/isolated]]。 |
| **`timeout`** | `None` | 当前传给 `IsolatedExecutor`；普通 executor 的等待超时由调用方控制。超时/终止不证明副作用未发生，见 [[tools/executor]]。 |

### ④ 能力类（不是参数，工具内部可用）

| API | 用途 | 需要什么 |
| --- | --- | --- |
| `span(name, **attrs)` | 打点（tracing 能看到） | 无（自动从 contextvar 取 bus） |
| `current_tool_context()` | 取 `cancel` / `progress` | 无（自动注入） |

```python
from sec import span
from sec.tools import current_tool_context

@tool(read_only=False)
def import_rows(rows: list[dict]) -> str:
    ctx = current_tool_context()
    for i, row in enumerate(rows, 1):
        if ctx.cancel.is_set():                     # ← 取消
            return f"stopped at {i}"
        with span("insert_row", index=i):           # ← 打点
            insert(row)
    return "done"
```

## 同步 vs 异步工具

**同一套 `@tool` 语法**，只有「内部怎么执行」不同。

```python
# 同步：阻塞库（requests / open / sqlite3）
@tool(read_only=True)
def read_file(path: str) -> str:
    with span("read_source"):                       # ← with（同步）
        return open(path).read()

# 异步：异步库（httpx / aiofiles / asyncpg）
@tool(read_only=True)
async def fetch(url: str) -> str:
    async with span("http_get"):                    # ← async with（异步）
        return (await client.get(url)).text
```

| | `def`（同步） | `async def`（异步） |
| --- | --- | --- |
| 执行位置 | 线程池（`asyncio.to_thread`） | 事件循环 |
| span 语法 | `with span(...)` | `async with span(...)` |
| 能否响应 `task.cancel()` | ❌ 同步线程不能被杀死 | ✅ 在协作的 await 点传播取消 |
| 协作式取消（`ctx.cancel`） | ✅ | ✅ |
| 并发上限 | 线程池（`min(32, cpu+4)`） | 无 |
| 阻塞事件循环 | ✅ 不会 | ⚠️ 内部同步阻塞会 |
| ⚠️ 陷阱 | — | `async def` 里写同步阻塞 → **卡死所有人** |

**选型标准**：看**库**是同步还是异步，不看要不要打点。

## 中断语义（重要）

当前 executor 的中断行为：

| 工具类型 | 中断后 | 说明 |
| --- | --- | --- |
| 普通同步 `def` | ⚠️ 仅协作式：需检查 `ctx.cancel`；取消等待不会停止运行中线程 | 阻塞中的线程可能继续工作 |
| 普通 `async def` | ⚠️ 等待取消可传播至 await；函数需遵守协程取消 | 同步阻塞段仍会卡住事件循环 |
| `isolated=True` | 可 terminate 子进程 | 进程停止不代表外部副作用回滚或安全重放 |

**当前能力限制**：Python 同步线程没有安全的强制 kill；隔离子进程可终止，但其外部副作用仍需单独核对：
- OpenAI Agents SDK：`signal` 从未传给工具（issue #1521）
- Claude Code：只对 `bash` 用 subprocess
- LangGraph：`interrupt()` 协作式
- E2B：微虚拟机沙箱

## 核心抽象（重点代码 + 说明）

### 1. ToolSpec：模型看到的「规范」

```python
@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: str              # 工具名
    description: str       # 描述（模型理解用途）
    parameters: dict       # JSON Schema（参数约束）
```

**规范与执行分离**：模型只看到 `ToolSpec`（发到 API），执行逻辑（函数）在本地绑定，互不泄漏。

### 2. ToolAnnotations：工具注解（MCP 标准 hint）

```python
@dataclass(frozen=True, slots=True)
class ToolAnnotations:
    read_only: bool = False    # 只读 → 可并行、免审批
    destructive: bool = True   # 破坏性 → 需审批
    idempotent: bool = False   # 幂等 → 可安全重试
    open_world: bool = True    # 触达外部 → 需谨慎
```

四个 hint 描述工具特征，loop/guardrails/runtime 可据其做策略选择；最终决策和持久化重试合同由策略与 Runtime 持有。尤其 `idempotent=True` 不会自动去重动作或让外部副作用 exactly-once。

### 3. ToolExecutor：执行器协议（统一入口）

```python
class ToolExecutor(Protocol):
    async def run(self, arguments: dict, context: ToolContext) -> ToolResultContent: ...
```

四种执行形态同一协议：`LocalExecutor`（本地函数）、`IsolatedExecutor`（子进程）、`McpExecutor`（P4 远程）、`SubagentExecutor`（P3 委派）。详见 [[executor]]。loop 只看到 `executor.run()`，不关心背后是哪种。

### 4. Tool：规范 + 执行器 + 注解

```python
@dataclass(frozen=True, slots=True)
class Tool:
    spec: ToolSpec
    executor: ToolExecutor
    annotations: ToolAnnotations = field(default_factory=ToolAnnotations)
    exposure: ToolExposure = "direct"
    isolated: bool = False              # 当前用于记录 from_callable 的 executor 选择

    async def run(self, arguments, context) -> ToolResultContent:
        _validate_arguments(arguments, self.spec.parameters)  # JSON Schema 校验
        return await self.executor.run(arguments, context)
```

### 5. ToolExposure 与 schema 自动生成

```python
ToolExposure = Literal["direct", "model_only", "codemode", "deferred", "hidden"]
```

`exposure` 描述工具的暴露/呈现类别；它不会创建 executor、授权或执行生命周期。当前 `Tool.run()` 不依据 exposure 决定是否可调用；模型列表过滤与策略需由上层负责。

`@tool` 用 `inspect.signature` + `get_type_hints` 生成 JSON Schema：参数类型 → `properties`，无默认值 → `required`，描述缺省取函数 docstring。

**当前限制与错误**：

- `*args` / `**kwargs` 参数导致 `TypeError`。
- `_schema_for()` 支持基础类型、`list[T]` 和泛型 `dict`；不支持 `Union`、`Optional`、`Literal` 或任意嵌套对象，未支持类型抛 `TypeError`。
- `Tool.run()` 用 `jsonschema.validate()` 校验整个参数对象；缺少 required 字段、类型错误或多余字段是否拒绝，取决于当前生成的 schema（生成 schema 未声明 `additionalProperties: false`，故不应声称拒绝所有多余字段）。
- 显式 MCP schema 的 `from_mcp()` 当前抛 `NotImplementedError`；不可把它写成已支持的复杂类型逃生通道。

## 当前 API 关系与依赖

```text
Python callable
  └─ @tool / Tool.from_callable
       ├─ inspect.signature + get_type_hints → ToolSpec
       ├─ annotations + exposure → Tool metadata
       └─ LocalExecutor | IsolatedExecutor → ToolExecutor

Tool.run(arguments, context)
  ├─ JSON Schema validation
  └─ executor.run(arguments, context) → ToolResultContent
```

- `ToolSpec` 是模型/API 消费的声明，不含 Python callable 或权限凭据。
- `Tool.executor` 是当前进程内执行绑定，不应序列化进 Agent 声明、RunState 或 Checkpoint。
- `ToolContext` 将 `tool_use_id`、取消/进度与观测上下文传给 executor；它不代表稳定、持久的 session/run/action 状态。
- `Tool.from_mcp()` 和 `Tool.from_subagent()` 目前只是未实现入口并抛 `NotImplementedError`；MCP bridge 的独立路径应以 [[tools/mcp/mcp总览]] 为准。

## 目标 Run action 与适配器边界（未实现）

```python
# 目标示意，不可直接运行；ActionRecord 的类型/状态归 Runtime 所有。
async def dispatch_tool(
    tool: Tool,
    arguments: dict[str, Any],
    *,
    action: "ActionRecord",
    context: ToolContext,
) -> ToolResultContent:
    validated = validate_tool_arguments(arguments, tool.spec.parameters)
    await action_store.mark_executing(action)
    try:
        result = await tool.executor.run(validated, context)
    except Exception:
        # 只有能证明未发生副作用时才记确定失败；
        # 不确定情况由 Runtime 的恢复策略记 outcome_unknown。
        raise
    await action_store.persist_result(action, result)
    return result
```

该示例只解释责任顺序，不是本仓库可运行代码，也不是要求在 `Tool.run()` 内加入 durable state。[[runtime/actions]] 定义目标 ActionRecord 的字段、合法状态迁移和 reconcile 规则；[[storage/run_store]] / [[storage/models/run]] 定义持久化边界；本模块维持 `Tool` 与 `ToolExecutor` 的执行协议。

目标运行时应在派发前先持久化 `prepared`，执行前记录 `executing`，收到并持久化结果后推进 action 状态。若 executor 超时、被取消、子进程被杀或回执丢失，无法证明副作用未发生时应按 Runtime 契约核对，进入 `outcome_unknown`；不可由 annotations 或 Tool 自行盲目重放。Store CAS/fencing 防止旧 Worker 提交记录，但不能撤销已发出的外部副作用。

目标适配器路径为 [[tools/local]] 与 [[tools/isolated]]，当前都仍定义在 `src/sec/tools/executor.py`。未来拆分不改变 `ToolSpec`/`ToolAnnotations` 的公共语义；暴露和包级导出由 [[tools/工具总览]] 说明。`isolated=True` 仅选择执行隔离，不授予 sandbox、文件或网络权限。

## 关键决策

### 决策 1：executor 抽象，而非 handler 函数

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. `handler: Callable` | 工具绑定本地函数 | 最简单 | 隐含「工具=本地函数」，MCP/子 agent 需 facade 硬塞 | 低 |
| B. `executor: ToolExecutor` | 统一执行器协议 | 本地/远程/委派统一入口 | 多一层抽象 | 高 |

**选择 B**。MCP 是远程调用、子 agent 是委派，都不是本地函数。

### 决策 2：结果复用 ToolResultContent

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. 独立 ToolResult | 执行层独立结果类型 | 执行层不依赖消息层 | 与消息块字段重复 | 低 |
| B. 复用 ToolResultContent | 执行结果就是消息块 | 单一结果概念 | tool_use_id 经 context 传入 | 高 |

**选择 B**。工具结果唯一归宿是消息块，消除双结果类型。

### 决策 3：参数统一 JSON Schema

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. signature + dict 双轨 | 本地用签名，远程用 dict | 本地函数自然 | 两套校验路径 | 低 |
| B. 统一 JSON Schema | 所有工具走同一 schema | 单一校验 | 自动生成能力受限 | 高 |

**选择 B**。

### 决策 4：注解用 annotations（4 hint），而非零散字段

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. 零散字段 | retry_safe / safe_parallel / risk 各一字段 | 直接 | 每个关注点一个字段，膨胀 | 低 |
| B. annotations | 4 个 MCP 标准 hint | 统一，业界标准 | hint 语义需理解 | 高 |

**选择 B**。

## 参考分析（开源框架）

| 框架 | 工具机制 | 借鉴点 |
| --- | --- | --- |
| **LangChain** | `@tool` 装饰器 + `BaseTool` 抽象 | 装饰器从函数生成工具 |
| **OpenAI Agents SDK** | `@function_tool` + Pydantic 参数 | 类型安全的参数 schema |
| **Anthropic Claude** | tool use 的 `input_schema` | 工具规范的 JSON Schema |

当前实现以 callable 装饰器与 JSON Schema 连接本地函数执行；远程/委派 factory 尚未实现。目标执行适配器与可恢复 action 状态分层，不把未实现形态描述成已有支持。

## 对应实现

> `src/sec/tools/tool.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 37 | `class ToolSpec` | 模型可见的工具规范（name / description / JSON Schema）。 |
| 46 | `class ToolAnnotations` | 工具注解（MCP 标准 hint，供 loop / guardrails 决策）。 |
| 59 | `class Tool` | 工具：规范 + 执行器 + 注解 + 暴露方式。 |
| 226 | `def tool` | 将 Python 函数封装为工具（装饰器，支持带/不带参数）。 |

## 相关

- [[executor]]（执行器：本地 / 子进程）
- [[tools/local]]（目标：本地执行适配器）
- [[tools/isolated]]（目标：隔离执行适配器）
- [[runtime/actions]]（目标：durable 动作状态与恢复策略）
- [[storage/run_store]]（目标：Run/action 持久化接口）
- [[registry]]（工具的注册与查找）
- [[content]]（ToolUseContent / ToolResultContent）
- [[hooks]]（tool_call / tool_result 事件）
- [[policy]]（按 annotations 审批）
- [[工具总览]]
- [[工具总览]]
