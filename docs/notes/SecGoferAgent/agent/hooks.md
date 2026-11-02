---
tags: [agent, design, hooks]
所属模块: src/sec/agent/hooks.py
---

# Hook 设计（统一事件系统）

> 对应源码：`src/sec/agent/hooks.py`

## 职责（先看这个）

**hook = 在 Agent 运行的关键节点「挂一段你自己的逻辑」**。比如「每次调用工具前做个审批」「每次模型输出后记个日志」。

最小示例，10 秒看懂：

```python
@bus.on(Event.TOOL_CALL)          # 订阅「工具调用」事件
def approve(event, ctx):
    if event.name == "bash":       # 危险工具要审批
        return Block(reason="需人工确认")   # 拦截
```

就这么简单：**`on` 订阅，`dispatch` 广播，handler 收事件、返回决策**。

## 核心抽象（重点代码 + 说明）

### 1. 事件对象：`type` + 数据

事件对象回答「**发生了什么**」（`type` 字段，固定）和「**这件事的细节**」（数据字段）：

```python
@dataclass(frozen=True, slots=True)
class ToolCallEvent:
    type: Literal["tool_call"] = field(default="tool_call", init=False)  # 名，固定
    tool_use_id: str      # 数据：哪个调用
    name: str             # 数据：工具名
    arguments: dict       # 数据：参数
    timestamp: float = field(default_factory=time.time)  # 时间戳（tracing 算耗时）
```

`type` 用 `Literal` 固定，和 [[message]] 的 `role` 一个思路——**类型层面杜绝「名和数据错配」**。

每个事件对象带 `timestamp`（自动填充）——为将来 tracing 算「耗时」预留（如 `ToolExecutionEnd.timestamp - ToolExecutionStart.timestamp`）。现在不加，将来加可观测性就要改所有事件结构。

### 2. Event 门面：统一入口

`Event` 门面统一管理「事件名常量」和「工厂方法」，类似 `Message.system`：

```python
Event.TOOL_CALL                                    # 常量 "tool_call"（订阅用）
Event.tool_call(tool_use_id=..., name=..., ...)     # 工厂 → ToolCallEvent（派发用）
```

**21 个事件** = 11 个通知型（只读）+ 10 个干预型（handler 能返回决策）。

压缩相关三个事件（对齐 pi 的 compaction 事件生命周期）：

| 事件 | 类型 | 能力 |
| --- | --- | --- |
| `session_before_compact` | 干预型 | 可 Block 取消 / 自定义摘要 |
| `session_after_compact` | 通知型 | 携带压缩前/后 token 数（可观测） |
| `session_compact_failed` | 通知型 | 携带失败原因（telemetry 配对） |

### 3. EventBus：on 订阅 / dispatch 派发

```python
class EventBus:
    def on(self, event_name, handler): ...      # 订阅：外部注册 handler
    async def dispatch(self, event): ...        # 派发：从 event.type 取事件名，广播
```

**关键理解**：`dispatch` 是 **loop/runner 内部预留的插槽**（运行到关键节点就广播），`on` 是**外部订阅注册**（挂 handler 监听）。这对应 pi 的机制。

### 4. 决策：Block 与替换

handler 的返回值就是「决策」：

| 返回 | 含义 |
| --- | --- |
| `Block(reason, replacement=None)` | 拦截（短路，后续 handler 不再执行），可带替代结果 |
| 非 None 值 | 替换（末位获胜） |
| `None` | 放行 |

### 5. HookContext：handler 的运行时上下文

handler 签名 `handler(event, ctx)`，`ctx` 是最小必要注入：

```python
@dataclass(frozen=True, slots=True)
class HookContext:
    session: Any = None     # 会话（后续审批/查询用）
    progress: Any = None    # 进度上报
    cancel: Any = None      # 取消信号
    trace_id: str | None = None  # 一次 run 的唯一标识（tracing 关联 span）
    # 后续扩展：ui、executeTool（对齐 pi 的 ExtensionContext）
```

`trace_id` 由 EventBus 构造时自动生成，贯穿一次 run 的所有事件——将来 tracing 靠它把多次 turn、多次工具调用串成一个 trace，不用改事件结构。

## 关键决策

### 决策 1：统一事件系统，而非观察/干预分离

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. 观察/干预分离 | 事件流 + Hooks 对象两套 | 各司其职 | 两套机制，概念重复 | 中 |
| B. 统一事件系统 | 一个总线，事件自声明能力 | 一套机制 | 事件需声明能力 | 高 |

**选择 B**。观察和干预是「同一个事件，能力不同」，不是两套东西。

### 决策 2：事件对象 + 门面，而非分散的常量和数据

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. 名和数据分散 | 字符串常量 + dataclass 分开 | 简单 | 名和数据错配风险 | 低 |
| B. 事件对象 + 门面 | 对象自带 type + Event 工厂 | 统一管理，类似 Message | 多一个门面 | 高 |

**选择 B**。`type` 用 `Literal` 固定，门面保证「构造即正确」。

### 决策 3：handler 签名 (event, ctx)

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. handler(data) | 只收数据 | 简单 | 后续需 ctx 时破坏性变更 | 低 |
| B. handler(event, ctx) | 收事件对象 + 上下文 | 可扩展 | 多一个参数 | 高 |

**选择 B**。现在定下签名，后续加 `ui`/`executeTool` 不改接口。

## 参考分析（开源框架）

| 框架 | hook 机制 | 借鉴点 |
| --- | --- | --- |
| **pi**（开源，github.com/earendil-works/pi） | 统一 `pi.on(event, handler)`，41 个事件自声明能力（notify / transform / block / decision） | 事件自声明能力、字符串事件名、`(event, ctx)` 签名 |
| **LangChain** | Callback 体系（`on_llm_start` / `on_tool_start`） | 观察型 hook 的成熟范例 |
| **OpenAI Agents SDK** | Agent hooks（`before_model` / `after_tool` 等） | 干预型 hook 的钩子点命名 |

本设计以 **pi** 为主要参考：事件自声明能力、`(event, ctx)`、字符串事件名一一对齐。

## 事件时序全景（pi 41 事件 + 检索 2 事件，标本 SDK 是否采用）

> 列说明：**Pi** = pi 的事件能力标记（✏️ 可干预 / 空 通知 / — pi 无此事件）；**Sec** = 本 SDK 采用状态（✓ 已采用 / — 未采用/后置）。

### 阶段 1：加载与信任

| # | 事件 | 类型 | 功能 | Pi | Sec |
| --- | --- | --- | --- | --- | --- |
| 1 | `project_trust` | 加载/信任 | 项目信任决策 | ✏️ | — |
| 2 | `resources_discover` | 加载/资源 | 资源发现 | ✏️ | — |

### 阶段 2：会话生命周期

| # | 事件 | 类型 | 功能 | Pi | Sec |
| --- | --- | --- | --- | --- | --- |
| 3 | `session_start` | 会话 | 会话启动 | | — |
| 4 | `session_info_changed` | 会话 | 会话信息变化 | | — |
| 5 | `session_before_switch` | 会话 | 切换会话前 | ✏️ | — |
| 6 | `session_before_fork` | 会话 | fork 前 | ✏️ | — |
| 7 | `session_before_tree` | 会话 | 树导航前 | ✏️ | — |
| 8 | `session_tree` | 会话 | 树导航完成 | | — |
| 9 | `session_before_compact` | 会话 | 压缩前 | ✏️ | ✓ |
| 10 | `session_compact` | 会话 | 压缩完成 | | ✓（命名 `session_after_compact`） |
| 11 | `session_compact_failed` | 会话 | 压缩失败 | | ✓ |
| 12 | `mcp_servers_change` | 会话 | MCP server 增减 | | — |
| 13 | `session_shutdown` | 会话 | 会话关闭 | | — |

### 阶段 3：run 输入与启动

| # | 事件 | 类型 | 功能 | Pi | Sec |
| --- | --- | --- | --- | --- | --- |
| 14 | `input` | 输入 | 用户输入（可改） | ✏️ | ✓ |
| 15 | `before_agent_start` | agent | 运行前（可改 prompt/tools） | ✏️ | ✓ |
| 16 | `agent_start` | agent | 运行开始 | | ✓ |

### 阶段 4：turn 循环（模型调用 + 检索）

| # | 事件 | 类型 | 功能 | Pi | Sec |
| --- | --- | --- | --- | --- | --- |
| 17 | `turn_start` | turn | turn 开始 | | ✓ |
| 18 | `context` | 上下文 | 转换消息 | ✏️ | ✓ |
| 19 | `context_with_system` | 上下文 | 完整 transcript | ✏️ | — |
| 20 | `model_select` | 模型 | 模型选择 | | — |
| 21 | `thinking_level_select` | 模型 | 思考级别选择 | | — |
| 22 | `before_provider_request` | provider | 请求前（可改） | ✏️ | ✓ |
| 23 | `before_provider_headers` | provider | 请求 headers（只读） | | — |
| 24 | `provider_stream_event` | provider | 流式事件（只读） | | ✓ |
| 25 | `after_provider_response` | provider | 响应后 | | — |
| 26 | `message_start` | message | 消息开始 | | ✓ |
| 27 | `message_update` | message | 消息更新 | | — |
| 28 | `message_end` | message | 消息结束（可替换） | ✏️ | ✓ |
| 29 | `retrieve_started` | 检索 | 检索开始（source / query_hash / filters / corpus_version） | — | ✓ P3-2 |
| 30 | `retrieve_completed` | 检索 | 检索完成（result_ids / scores / latency / result_count） | — | ✓ P3-2 |

> **检索事件链（每 turn 前，memory 传入时）**：一次检索 = `started → completed`。`source` 区分记忆/知识（默认 memory）；记 ID / 哈希 / 摘要，不复制全文；query 只存 `query_hash`（脱敏）。
>
> 后置：`evidence.selected`（证据选择）+ `answer.completed`（引用追踪）。
>
> **写入事件（P4 后置，与事件持久化一起落地）**：`memory.candidate_extracted` / `memory.write_succeeded` / `memory.superseded` / `memory.deleted`（见 [[consolidation]] 可观测性）。

### 阶段 5：工具执行

| # | 事件 | 类型 | 功能 | Pi | Sec |
| --- | --- | --- | --- | --- | --- |
| 31 | `tool_call` | 工具 | 工具调用（可 block/改） | ✏️ | ✓ |
| 32 | `tool_execution_start` | 工具 | 执行开始 | | ✓ |
| 33 | `tool_execution_update` | 工具 | 执行更新 | | — |
| 34 | `tool_execution_end` | 工具 | 执行结束 | | ✓ |
| 35 | `tool_result` | 工具 | 工具结果（可改） | ✏️ | ✓ |

### 阶段 6：turn 收尾

| # | 事件 | 类型 | 功能 | Pi | Sec |
| --- | --- | --- | --- | --- | --- |
| 36 | `turn_end` | turn | turn 结束（可 continue） | ✏️ | ✓ |

### 阶段 7：run 收尾

| # | 事件 | 类型 | 功能 | Pi | Sec |
| --- | --- | --- | --- | --- | --- |
| 37 | `agent_before_settle` | agent | 收尾前（可 continue） | ✏️ | ✓ |
| 38 | `agent_settled` | agent | 已收尾 | | — |
| 39 | `agent_end` | agent | 运行结束 | | ✓ |

### 阶段 8：辅助

| # | 事件 | 类型 | 功能 | Pi | Sec |
| --- | --- | --- | --- | --- | --- |
| 40 | `ui_prompt_start` | UI | UI 提示开始 | | — |
| 41 | `ui_prompt_end` | UI | UI 提示结束 | | — |
| 42 | `user_bash` | 输入 | 用户 bash（可拦截） | ✏️ | — |
| 43 | `cache_warming_decision` | 缓存 | 缓存预热决策 | ✏️ | — |

## 相关

- [[loop]]（派发 turn/model/tool 级事件）
- [[runner]]（派发 run 级事件）
- [[tool]]（annotations 供审批判断）
- [[tracing]]（观察型 hook 消费事件）
- [[policy]]（guardrails 通过 tool_call 接入）
- [[运行总览]]
