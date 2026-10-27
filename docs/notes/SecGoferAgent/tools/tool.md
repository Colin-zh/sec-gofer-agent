---
tags: [tools, design, core]
所属模块: src/sec/tools/tool.py
---

# 工具抽象设计

> 对应源码：`src/sec/tools/tool.py`

## 职责（先看这个）

**工具 = 给 Agent 的「可执行能力」**。一个工具回答两件事：**模型看到什么**（名字、描述、参数 schema），**本地怎么执行**（一个函数）。

```python
@tool(read_only=True, idempotent=True)     # 声明工具注解
def get_weather(city: str) -> str:          # 类型注解自动生成 schema
    """查询城市天气。"""
    return f"{city} 23 度"
```

Agent 调它时：`tool.run({"city": "北京"}, ctx)` → 得到 `ToolResultContent`（消息块）。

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

四个 hint 各司其职：loop 读 `read_only` 判并行，guardrails 读 `destructive` 判审批，budget 读 `idempotent` 判重试。

### 3. ToolExecutor：执行器协议（统一入口）

```python
class ToolExecutor(Protocol):
    async def run(self, arguments: dict, context: ToolContext) -> ToolResultContent: ...
```

三种执行形态同一协议：`LocalExecutor`（本地函数）、`McpExecutor`（P4 远程）、`SubagentExecutor`（P3 委派）。loop 只看到 `executor.run()`，不关心背后是哪种。

### 4. Tool：规范 + 执行器 + 注解

```python
@dataclass(frozen=True, slots=True)
class Tool:
    spec: ToolSpec
    executor: ToolExecutor
    annotations: ToolAnnotations = field(default_factory=ToolAnnotations)
    exposure: ToolExposure = "direct"    # P1 只 direct

    async def run(self, arguments, context) -> ToolResultContent:
        _validate_arguments(arguments, self.spec.parameters)  # JSON Schema 校验
        return await self.executor.run(arguments, context)
```

### 5. schema 自动生成

`@tool` 用 `inspect.signature` + `get_type_hints` 生成 JSON Schema：参数类型 → `properties`，无默认值 → `required`，描述缺省取函数 docstring。

**已知限制**：`Optional`/`Literal`/嵌套泛型暂不支持，复杂场景走 `from_mcp` 显式 schema。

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

本设计借鉴 LangChain 的装饰器、Anthropic 的 JSON Schema 规范，用 executor 抽象统一三种执行形态。

## 相关

- [[registry]]（工具的注册与查找）
- [[content]]（ToolUseContent / ToolResultContent）
- [[hooks]]（tool_call / tool_result 事件）
- [[policy]]（按 annotations 审批）
- [[通用Agent SDK架构]]
- [[项目目录结构]]
