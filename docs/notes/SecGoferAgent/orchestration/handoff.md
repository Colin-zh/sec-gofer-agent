---
tags: [orchestration, design, handoff]
所属模块: src/sec/orchestration/handoff.py
---

# 交接（Handoff）

> 对应源码：`src/sec/orchestration/handoff.py`（🔨 P4 待实现）。

## 职责（先看这个）

**控制权转移**：当前 agent 把后续处理交给另一个 agent，**同一 session、对话延续**。

```python
refund = Agent(name="refund", instructions="你是退款专员……")
reception = Agent(
    name="reception",
    instructions="接待用户；涉及退款时移交给退款专员",
    handoffs=(refund,),
)
```

模型调用 `transfer_to_refund` → `reception` 不再继续，`refund` 接手（看到完整对话历史）。

## 与 Subagent 的区别（核心）

| | Subagent | **Handoff** |
| --- | --- | --- |
| 控制权 | 主 agent 保留 | **转移给目标 agent** |
| 工具结果 | 返回内容给主 agent | **不返回**（换 agent 继续） |
| session | 独立 | **同一个** |
| 模型视角 | 「我调了个工具」 | 「我现在是另一个 agent 了」 |
| 实现 | 包装成 Tool | **改 loop 的 instructions/tools** |

> **反模式**：把 handoff 实现成「返回一段文本的普通工具」——模型仍以为自己是 reception，交接等于没发生。

## 核心机制

### 1. handoffs 暴露为工具

```python
# Agent.handoffs=(refund,)  →  模型可见工具：
ToolSpec(
    name="transfer_to_refund",
    description="移交给退款专员：处理退款申请、退款进度查询",
    parameters={"type": "object", "properties": {...}}
)
```

### 2. loop 检测交接调用

```python
# loop.py 内（改动约 60 行）
if tool_use.name.startswith("transfer_to_"):
    target = handoff_map[tool_use.name]
    current_prompt = target.instructions
    current_registry = registry_of(target.tools)
    current_agent = target.name
    await bus.dispatch(Event.handoff(from_agent=..., to_agent=...))
    continue          # 不追加 tool_result
```

### 3. 事件

| 事件 | 字段 |
| --- | --- |
| `handoff` | `from_agent` / `to_agent` / `reason`（可选） |

供 [[progress]] / [[tracing]] / [[logging]] 消费。

## 关键决策（含方案对比）

### 决策 1：不返回工具结果，而是换 agent 继续

| 方案 | 结果 |
| --- | --- |
| 返回文本（当普通工具） | ❌ 模型仍以为自己是原 agent，交接形同虚设 |
| **换 instructions/tools 后 `continue`** | ✅ 新 agent 用完整历史继续推理 |

### 决策 2：同一 session，不新建

交接是「同一对话换人」，历史必须连续（客服转接场景）。新建 session 会丢上下文。

### 决策 3：允许多次交接，但记录链路

A → B → C 可以；每次都 dispatch `handoff` 事件，形成审计链。

**防循环**：需要 `max_handoffs` 上限（默认 5），超限则返回错误给模型。

### 决策 4：交接后原 agent 的 tools 被替换

不是「叠加」——新 agent 用它自己的能力集。否则会出现「退款专员能调用接待 agent 的工具」这种越权。

## loop 需要的改动

| 改动 | 说明 |
| --- | --- |
| `system_prompt` / `registry` 变为可变 | 交接时替换 |
| 检测 `transfer_to_*` 工具 | 不进正常工具执行路径 |
| `HookContext.agent` 记录当前 agent | 进度 / 日志 / trace 能标注「谁在跑」 |
| `max_handoffs` 计数 | 防无限交接 |

## 参考分析（只引开源框架）

| 框架 | 借鉴点 |
| --- | --- |
| **OpenAI Agents SDK** | `handoffs=[agent]` → 自动暴露 `transfer_to_<name>`；交接后新 agent 接管 |
| **LangGraph** | 条件边（conditional edge）实现路由；本质是节点切换 |
| **Microsoft Agent Framework** | Agent 间移交（handoff）与 Workflow 路由区分 |

## 相关

- [[agent]]（`handoffs` 字段）
- [[subagent]]（语义对照）
- [[loop]]（需要改动的执行循环）
- [[progress]]（交接后进度里的 agent 名）
- [[编排总览]]（四种模式对照）
